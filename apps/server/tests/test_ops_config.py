"""运行时软件配置表与平台运营概览测试：独立临时平台库，验证白名单、历史、乐观锁与纯平台库概览。"""
import asyncio
import atexit
import datetime as dt
import os
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from pathlib import Path

import asyncpg
import httpx
import uvicorn
from fastapi import FastAPI
from fastapi.responses import JSONResponse

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from local import Database, free_port  # noqa: E402

_box = tempfile.TemporaryDirectory(prefix="erp-ops-config-test-")
DB = Database(Path(_box.name), free_port(), fast=True, books=("biz0",))
DB.start()
asyncio.run(DB.prepare())
os.environ |= DB.env() | {
    "ERP_OPEN_SIGNUP": "1",
    "ERP_FILES_DIR": _box.name + "/files",
    "ERP_WEB_DIR": _box.name + "/web",
    "DB_POOL_MAX": "10",
    "ERP_OPS_KEY": "test-ops-master-key-at-least-32-bytes!!",
}

from erp import auth, config, db, ops_auth, ops_config  # noqa: E402
from erp.rules import Stop  # noqa: E402

async def _migrate_platform():
    conn = await asyncpg.connect(config.DB_OWNER_URLS["platform"])
    try:
        # 平台库按顺序执行 0001..0006 全部迁移
        await conn.execute("CREATE TABLE IF NOT EXISTS schema_version(name text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())")
        done = {r["name"] for r in await conn.fetch("SELECT name FROM schema_version")}
        mig_dir = Path(__file__).resolve().parents[1] / "erp" / "migrations" / "platform"
        for f in sorted(mig_dir.glob("*.sql")):
            if f.name in done:
                continue
            async with conn.transaction():
                await conn.execute(f.read_text())
                await conn.execute("INSERT INTO schema_version(name) VALUES ($1)", f.name)
    finally:
        await conn.close()


asyncio.run(_migrate_platform())


@asynccontextmanager
async def _life(_app):
    # 仅连接平台库，验证 /vendor/overview 绝不会访问业务库
    db.pools["platform"] = await asyncpg.create_pool(
        config.DB_URLS["platform"],
        min_size=1,
        max_size=10,
        timeout=3,
        command_timeout=10,
        init=db._prepare,
        server_settings={"timezone": config.TIMEZONE},
    )
    yield
    await db.disconnect()


test_app = FastAPI(lifespan=_life)
test_app.include_router(auth.router)
test_app.include_router(ops_auth.router)
test_app.include_router(ops_config.public_router)
test_app.include_router(ops_config.router)


@test_app.exception_handler(Stop)
async def _stop(_, e: Stop):
    return JSONResponse({"error": e.message, **e.extra}, e.status)


PORT = free_port()
_server = uvicorn.Server(uvicorn.Config(test_app, host="127.0.0.1", port=PORT, log_level="error"))
_thread = threading.Thread(target=_server.run, daemon=True)
_thread.start()
while not _server.started:
    time.sleep(0.02)

BASE = f"http://127.0.0.1:{PORT}/api"


@atexit.register
def _stop_all():
    _server.should_exit = True
    _thread.join(timeout=10)
    DB.stop()
    _box.cleanup()


async def _seed():
    pw = await auth.make_password("Passw0rd123")
    today = dt.datetime.now(db.ZONE).date()
    conn = await asyncpg.connect(config.DB_OWNER_URLS["platform"])
    try:
        vendor_id = await conn.fetchval(
            "INSERT INTO account(phone, name, password, vendor) VALUES ($1, $2, $3, true) RETURNING id",
            "13900000001", "平台管理员", pw,
        )
        await conn.execute(
            "INSERT INTO staff(account, role, active, totp_nonce, totp_step) VALUES ($1, 'admin', true, 'ops-config-nonce', 0)",
            vendor_id,
        )
        normal_id = await conn.fetchval(
            "INSERT INTO account(phone, name, password, vendor) VALUES ($1, $2, $3, false) RETURNING id",
            "13900000002", "普通客户", pw,
        )
        await conn.execute(
            "INSERT INTO account(phone, name, password, vendor, disabled) VALUES ($1, $2, $3, false, true)",
            "13900000003", "停用账号", pw,
        )

        # 企业分布：客户 5 家（正常正式、正常试用+7天内到期、已过期、已冻结、开通卡住），测试 1 家，演示 1 家
        # 1) 正常正式，30 天后到期
        await conn.execute(
            "INSERT INTO company(name, owner, state, seats, expires, trial, frozen, purpose) VALUES ($1, $2, 'active', 5, $3, false, false, 'customer')",
            "客户-正式", normal_id, today + dt.timedelta(days=30),
        )
        # 2) 正常试用，3 天后到期（应同时计入 active, trial, expiring_7d）
        await conn.execute(
            "INSERT INTO company(name, owner, state, seats, expires, trial, frozen, purpose) VALUES ($1, $2, 'active', 5, $3, true, false, 'customer')",
            "客户-试用将到期", normal_id, today + dt.timedelta(days=3),
        )
        # 3) 已过期（未冻结）
        await conn.execute(
            "INSERT INTO company(name, owner, state, seats, expires, trial, frozen, purpose) VALUES ($1, $2, 'active', 5, $3, false, false, 'customer')",
            "客户-已过期", normal_id, today - dt.timedelta(days=2),
        )
        # 4) 已冻结（即使未过期，也不应计入 active/trial/expiring_7d/expired）
        await conn.execute(
            "INSERT INTO company(name, owner, state, seats, expires, trial, frozen, purpose) VALUES ($1, $2, 'active', 5, $3, true, true, 'customer')",
            "客户-已冻结", normal_id, today + dt.timedelta(days=2),
        )
        # 5) 开通卡住（超过 10 分钟仍在 opening）
        await conn.execute(
            "INSERT INTO company(name, owner, state, seats, expires, trial, frozen, purpose, created_at) VALUES ($1, $2, 'opening', 5, $3, false, false, 'customer', now() - interval '20 minutes')",
            "客户-开通卡住", normal_id, today + dt.timedelta(days=30),
        )
        # 6) 测试企业（不应计入客户健康指标）
        await conn.execute(
            "INSERT INTO company(name, owner, state, seats, expires, trial, frozen, purpose, created_at) VALUES ($1, $2, 'opening', 5, $3, true, false, 'test', now() - interval '20 minutes')",
            "测试企业", vendor_id, today + dt.timedelta(days=1),
        )
        # 7) 演示企业（不应计入客户健康指标）
        await conn.execute(
            "INSERT INTO company(name, owner, state, seats, expires, trial, frozen, purpose) VALUES ($1, $2, 'active', 5, $3, true, true, 'demo')",
            "演示企业", vendor_id, today - dt.timedelta(days=5),
        )

        # 1 条已过期 session（不应计入 active_sessions）
        await conn.execute(
            "INSERT INTO session(token, account, expires_at) VALUES ($1, $2, now() - interval '1 hour')",
            b"expired-session-token-0000000000", normal_id,
        )
        return vendor_id, normal_id
    finally:
        await conn.close()


VENDOR_ID, NORMAL_ID = asyncio.run(_seed())


def _client(phone: str | None = None) -> httpx.Client:
    c = httpx.Client(base_url=BASE, headers={"X-ERP": "1"}, timeout=10)
    if phone == "13900000001":
        async def _reset_step():
            conn = await asyncpg.connect(config.DB_OWNER_URLS["platform"])
            try:
                await conn.execute("UPDATE staff SET totp_step = 0 WHERE account = $1", VENDOR_ID)
            finally:
                await conn.close()
        asyncio.run(_reset_step())
        secret = ops_auth.totp_secret(config.ops_key_bytes(), VENDOR_ID, "ops-config-nonce")
        r = c.post("/ops/login", json={"phone": phone, "password": "Passw0rd123", "code": ops_auth.totp_code(secret)})
        assert r.status_code == 200, r.text
    elif phone is not None:
        r = c.post("/login", json={"phone": phone, "password": "Passw0rd123"})
        assert r.status_code == 200, r.text
    return c


class OpsConfigTest(unittest.TestCase):
    def test_public_info_no_auth_and_no_leak(self):
        c = _client()
        try:
            r = c.get("/public/info")
            self.assertEqual(r.status_code, 200)
            self.assertEqual(r.headers.get("cache-control"), "no-store")
            body = r.json()
            self.assertEqual(set(body.keys()), {"app_name", "support_phone", "support_note", "notice", "help_url", "terms_url", "privacy_url"})
            self.assertTrue(all(isinstance(v, str) for v in body.values()))
        finally:
            c.close()

    def test_vendor_authz(self):
        anon = _client()
        user = _client("13900000002")
        try:
            self.assertEqual(anon.get("/vendor/config").status_code, 401)
            self.assertEqual(anon.put("/vendor/config/app_name", json={"value": "X", "version": 1}).status_code, 401)
            self.assertEqual(anon.get("/vendor/config/app_name/history").status_code, 401)
            self.assertEqual(anon.get("/vendor/overview").status_code, 401)

            # 客户会话凭证在运营接口上无效，一律返回 401
            self.assertEqual(user.get("/vendor/config").status_code, 401)
            self.assertEqual(user.put("/vendor/config/app_name", json={"value": "X", "version": 1}).status_code, 401)
            self.assertEqual(user.get("/vendor/config/app_name/history").status_code, 401)
            self.assertEqual(user.get("/vendor/overview").status_code, 401)
        finally:
            anon.close()
            user.close()

    def test_reject_non_whitelist_keys(self):
        vendor = _client("13900000001")
        try:
            for bad in ("unknown", "db_url", "secret", "app_name;DROP"):
                r = vendor.put(f"/vendor/config/{bad}", json={"value": "abc", "version": 1})
                self.assertIn(r.status_code, (404, 422), (bad, r.status_code, r.text))
                self.assertIn(vendor.get(f"/vendor/config/{bad}/history").status_code, (404, 422))
        finally:
            vendor.close()

    def test_link_validation_rejects_bad_values(self):
        vendor = _client("13900000001")
        bad_urls = (
            "javascript:alert(1)",
            "http://example.com/help",
            "data:text/html,hi",
            "https://",
            "https:///path",
            "https://example.com\nfoo",
            "https://example.com\rfoo",
            "https://example.com\x00foo",
            "https://example.com/has space",
            "https://example.com\\evil",
            "https://example.com/" + "a" * 500,
            # 客户站认不出这几种，存进去也不显示
            "https://user:pw@example.com/a",
            "https://user@example.com/a",
            "https://example.com:99999/x",
            "https://example.com:abc/x",
            "https://%zz",
            "https://[abc",
            "https://999.999.999.999/terms",
            "https://1.2.3.4.5/terms",
            "https://example.123/terms",
            "https://xn--a/terms",
        )
        try:
            for key, label in (("help_url", "帮助链接"), ("terms_url", "用户协议链接"), ("privacy_url", "隐私政策链接")):
                for bad_url in bad_urls:
                    r = vendor.put(f"/vendor/config/{key}", json={"value": bad_url, "version": 1, "reason": "bad url"})
                    self.assertEqual((r.status_code, r.json().get("error", "").startswith(label)), (422, True), (key, bad_url, r.text))
                current = next(x for x in vendor.get("/vendor/config").json()["rows"] if x["key"] == key)["version"]
                good = f"https://example.com/{key}?v=1"
                self.assertEqual(vendor.put(f"/vendor/config/{key}", json={"value": good, "version": current, "reason": "上线"}).status_code, 200)
                self.assertEqual(vendor.get("/public/info").json()[key], good)
                self.assertEqual(vendor.put(f"/vendor/config/{key}", json={"value": "", "version": current + 1, "reason": "清空"}).status_code, 200)
        finally:
            vendor.close()

    def test_update_length_limit_and_history_and_public_reflect(self):
        vendor = _client("13900000001")
        anon = _client()
        try:
            self.assertEqual(vendor.put("/vendor/config/app_name", json={"value": "x" * 61, "version": 1}).status_code, 422)
            self.assertEqual(vendor.put("/vendor/config/support_phone", json={"value": "1" * 41, "version": 1}).status_code, 422)
            self.assertEqual(vendor.put("/vendor/config/support_note", json={"value": "n" * 201, "version": 1}).status_code, 422)
            self.assertEqual(vendor.put("/vendor/config/notice", json={"value": "g" * 501, "version": 1}).status_code, 422)

            rows = {r["key"]: r for r in vendor.get("/vendor/config").json()["rows"]}
            self.assertEqual(set(rows.keys()), {"app_name", "support_phone", "support_note", "notice", "help_url", "terms_url", "privacy_url"})

            v0 = rows["app_name"]["version"]
            r1 = vendor.put("/vendor/config/app_name", json={"value": "星云商贸 ERP", "version": v0, "reason": "初始化名称"})
            self.assertEqual(r1.status_code, 200, r1.text)
            self.assertEqual(r1.json()["version"], v0 + 1)

            # /public/info 立即反映且无内部字段
            pub = anon.get("/public/info").json()
            self.assertEqual(pub["app_name"], "星云商贸 ERP")
            self.assertEqual(set(pub.keys()), {"app_name", "support_phone", "support_note", "notice", "help_url", "terms_url", "privacy_url"})

            # 有效 https://help_url 允许写入与清空
            vh = rows["help_url"]["version"]
            rh = vendor.put("/vendor/config/help_url", json={"value": "https://help.example.com/guide", "version": vh, "reason": "上线帮助页"})
            self.assertEqual(rh.status_code, 200, rh.text)
            self.assertEqual(anon.get("/public/info").json()["help_url"], "https://help.example.com/guide")
            self.assertEqual(vendor.put("/vendor/config/help_url", json={"value": "", "version": vh + 1, "reason": "清空"}).status_code, 200)

            # 历史分页倒序
            hist = vendor.get("/vendor/config/app_name/history", params={"page": 1, "size": 10})
            self.assertEqual(hist.status_code, 200)
            hbody = hist.json()
            self.assertEqual(hbody["count"], 1)
            self.assertEqual(hbody["rows"][0]["old_value"], "")
            self.assertEqual(hbody["rows"][0]["new_value"], "星云商贸 ERP")
            self.assertEqual(hbody["rows"][0]["version"], v0 + 1)
            self.assertEqual(hbody["rows"][0]["actor_name"], "平台管理员")
            self.assertEqual(hbody["rows"][0]["reason"], "初始化名称")
        finally:
            vendor.close()
            anon.close()

    def test_optimistic_lock_and_concurrency(self):
        vendor = _client("13900000001")
        try:
            rows = {r["key"]: r for r in vendor.get("/vendor/config").json()["rows"]}
            v0 = rows["notice"]["version"]

            # 过期版本返回 409
            self.assertEqual(vendor.put("/vendor/config/notice", json={"value": "旧版本", "version": v0 + 99}).status_code, 409)

            # 两个请求并发修改同一版本：恰好一个 200，一个 409
            def _send(label: str) -> int:
                c = _client()
                c.cookies.update(vendor.cookies)
                try:
                    return c.put("/vendor/config/notice", json={"value": label, "version": v0, "reason": "并发测试"}).status_code
                finally:
                    c.close()

            with ThreadPoolExecutor(max_workers=2) as pool:
                codes = sorted(pool.map(_send, ["公告A", "公告B"]))
            self.assertEqual(codes, [200, 409], codes)

            hist = vendor.get("/vendor/config/notice/history").json()
            self.assertEqual(hist["count"], 1)
        finally:
            vendor.close()

    def test_history_is_append_only_for_erp_app(self):
        async def _check():
            conn = await asyncpg.connect(config.DB_URLS["platform"])
            try:
                with self.assertRaises(asyncpg.InsufficientPrivilegeError):
                    await conn.execute("UPDATE ops_config_history SET reason = 'tamper'")
                with self.assertRaises(asyncpg.InsufficientPrivilegeError):
                    await conn.execute("DELETE FROM ops_config_history")
                with self.assertRaises(asyncpg.InsufficientPrivilegeError):
                    await conn.execute("DELETE FROM ops_config WHERE key = 'app_name'")
            finally:
                await conn.close()

        asyncio.run(_check())

    def test_overview_counts_exclude_test_and_demo(self):
        vendor = _client("13900000001")
        try:
            r = vendor.get("/vendor/overview")
            self.assertEqual(r.status_code, 200, r.text)
            data = r.json()
            expected_keys = {
                "today",
                "total_accounts",
                "vendor_accounts",
                "disabled_accounts",
                "total_companies",
                "customer_companies",
                "test_companies",
                "demo_companies",
                "active_companies",
                "trial_companies",
                "expiring_7d",
                "expired_companies",
                "frozen_companies",
                "opening_stuck",
                "active_sessions",
            }
            self.assertEqual(set(data.keys()), expected_keys)
            self.assertEqual(data["total_accounts"], 3)
            self.assertEqual(data["vendor_accounts"], 1)
            self.assertEqual(data["disabled_accounts"], 1)
            self.assertEqual(data["total_companies"], 7)
            self.assertEqual(data["customer_companies"], 5)
            self.assertEqual(data["test_companies"], 1)
            self.assertEqual(data["demo_companies"], 1)
            # 客户健康指标均排除测试/演示/冻结：
            self.assertEqual(data["active_companies"], 2)      # 客户-正式, 客户-试用将到期
            self.assertEqual(data["trial_companies"], 1)       # 客户-试用将到期
            self.assertEqual(data["expiring_7d"], 1)           # 客户-试用将到期
            self.assertEqual(data["expired_companies"], 1)     # 客户-已过期
            self.assertEqual(data["frozen_companies"], 1)      # 客户-已冻结
            self.assertEqual(data["opening_stuck"], 1)         # 客户-开通卡住（排除测试企业）
            # 运营会话在 staff_session 表中，不计入客户活跃 session，且已过滤过期 session
            self.assertEqual(data["active_sessions"], 0)
        finally:
            vendor.close()


if __name__ == "__main__":
    unittest.main()
