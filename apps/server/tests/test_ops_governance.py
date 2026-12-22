"""运营后台 P0 平台治理后端测试：使用独立 FastAPI 应用挂载 ops_governance.router。"""
import asyncio
import datetime as dt
import hashlib
import os
import sys
import tempfile
import threading
import time
import unittest
from contextlib import asynccontextmanager
from decimal import Decimal
from pathlib import Path

import asyncpg
import httpx
import uvicorn
from fastapi import FastAPI
from fastapi.responses import JSONResponse

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from local import Database, free_port  # noqa: E402

_box = tempfile.TemporaryDirectory(prefix="erp-ops-gov-")
_DB = Database(Path(_box.name), free_port(), fast=True, books=("biz0",))
_DB.start()
asyncio.run(_DB.prepare())
os.environ |= _DB.env() | {
    "ERP_OPEN_SIGNUP": "1",
    "ERP_FILES_DIR": _box.name + "/files",
    "DB_POOL_MAX": "10",
    "ERP_OPS_KEY": "test-ops-master-key-at-least-32-bytes!!",
}

from erp import auth, config, db, ops_auth, ops_governance  # noqa: E402
from erp.rules import Stop  # noqa: E402


async def _migrate():
    for name, url in config.DB_OWNER_URLS.items():
        conn = await asyncpg.connect(url)
        await db.migrate(conn, name)
        await conn.close()


asyncio.run(_migrate())


@asynccontextmanager
async def _lifespan(_: FastAPI):
    await db.connect()
    try:
        yield
    finally:
        await db.disconnect()


_app = FastAPI(lifespan=_lifespan)


@_app.exception_handler(Stop)
async def _stop(_, e: Stop):
    return JSONResponse({"error": e.message, **e.extra}, e.status)


_app.include_router(auth.router)
_app.include_router(ops_auth.router)
_app.include_router(ops_governance.router)

_PORT = free_port()
_server = uvicorn.Server(uvicorn.Config(_app, host="127.0.0.1", port=_PORT, log_level="error"))
_thread = threading.Thread(target=_server.run, daemon=True)
_thread.start()
while not _server.started:
    time.sleep(0.02)


def tearDownModule():
    _server.should_exit = True
    _thread.join(timeout=10)
    _DB.stop()
    _box.cleanup()


async def _platform_exec(sql: str, *args, owner: bool = False):
    url = config.DB_OWNER_URLS["platform"] if owner else config.DB_URLS["platform"]
    conn = await asyncpg.connect(url)
    try:
        return await conn.execute(sql, *args)
    finally:
        await conn.close()


async def _platform_fetch(sql: str, *args, owner: bool = False):
    url = config.DB_OWNER_URLS["platform"] if owner else config.DB_URLS["platform"]
    conn = await asyncpg.connect(url)
    try:
        return await conn.fetch(sql, *args)
    finally:
        await conn.close()


async def _platform_fetchval(sql: str, *args, owner: bool = False):
    url = config.DB_OWNER_URLS["platform"] if owner else config.DB_URLS["platform"]
    conn = await asyncpg.connect(url)
    try:
        return await conn.fetchval(sql, *args)
    finally:
        await conn.close()


def _client():
    return httpx.Client(base_url=f"http://127.0.0.1:{_PORT}/api", headers={"X-ERP": "1"}, timeout=20)


async def _seed():
    pw = await auth.make_password("test123456")
    conn = await asyncpg.connect(config.DB_OWNER_URLS["platform"])
    try:
        vendor_id = await conn.fetchval(
            "INSERT INTO account(phone, name, password, vendor) VALUES ($1, $2, $3, true) RETURNING id",
            "13900000001", "平台运营", pw,
        )
        await conn.execute(
            "INSERT INTO staff(account, role, active, totp_nonce, totp_step) VALUES ($1, 'admin', true, 'ops-gov-nonce', 0)",
            vendor_id,
        )
        cust_id = await conn.fetchval(
            "INSERT INTO account(phone, name, password, vendor) VALUES ($1, $2, $3, false) RETURNING id",
            "13812340000", "张老板", pw,
        )
        other_vendor_id = await conn.fetchval(
            "INSERT INTO account(phone, name, password, vendor) VALUES ($1, $2, $3, true) RETURNING id",
            "13900000002", "另一位运营", pw,
        )
        comp_id = await conn.fetchval(
            """INSERT INTO company(name, db, owner, state, seats, expires, frozen, note, purpose, sub_kind, version)
               VALUES ($1, 'biz0', $2, 'active', 5, $3, false, '初始备注', 'customer', 'paid', 1)
               RETURNING id""",
            "测试商贸有限公司", cust_id, dt.date(2027, 1, 1),
        )
        await conn.execute("INSERT INTO membership(account, company) VALUES ($1, $2)", cust_id, comp_id)
        dev_id = await conn.fetchval(
            "INSERT INTO device(account, name, secret) VALUES ($1, $2, $3) RETURNING id",
            cust_id, "iPhone 16", hashlib.sha256(b"super-secret-device-key").digest(),
        )
        # 制造一条密码锁定记录
        await conn.execute(
            "INSERT INTO login_guard(who, fails, until) VALUES ($1, 6, now() + interval '10 minutes')",
            f"p:13812340000",
        )
        # 额外插入一条有效 session 方便验证封禁/撤销
        await conn.execute(
            "INSERT INTO session(token, account, company, agent, expires_at) VALUES ($1, $2, $3, 'test', now() + interval '1 day')",
            hashlib.sha256(b"cust-extra-token").digest(), cust_id, comp_id,
        )
        # 额外为另一账号准备用于 revoke 测试的设备与会话
        revoke_id = await conn.fetchval(
            "INSERT INTO account(phone, name, password, vendor) VALUES ($1, $2, $3, false) RETURNING id",
            "13755556666", "待踢出用户", pw,
        )
        revoke_dev_id = await conn.fetchval(
            "INSERT INTO device(account, name, secret) VALUES ($1, $2, $3) RETURNING id",
            revoke_id, "Pixel 9", hashlib.sha256(b"another-secret").digest(),
        )
        await conn.execute(
            "INSERT INTO session(token, account, company, agent, expires_at) VALUES ($1, $2, $3, 'test', now() + interval '1 day')",
            hashlib.sha256(b"revoke-token-1").digest(), revoke_id, comp_id,
        )
        return {
            "vendor_id": vendor_id,
            "other_vendor_id": other_vendor_id,
            "cust_id": cust_id,
            "comp_id": comp_id,
            "dev_id": dev_id,
            "revoke_id": revoke_id,
            "revoke_dev_id": revoke_dev_id,
        }
    finally:
        await conn.close()


_DATA = asyncio.run(_seed())


def _login(phone: str, password: str = "test123456") -> httpx.Client:
    c = _client()
    if phone == "13900000001":
        secret = ops_auth.totp_secret(config.ops_key_bytes(), _DATA["vendor_id"], "ops-gov-nonce")
        r = c.post("/ops/login", json={"phone": phone, "password": password, "code": ops_auth.totp_code(secret)})
    else:
        r = c.post("/login", json={"phone": phone, "password": password})
    assert r.status_code == 200, r.text
    return c


class OpsGovernanceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.vendor = _login("13900000001")
        cls.customer = _login("13755556666")

    @classmethod
    def tearDownClass(cls):
        cls.vendor.close()
        cls.customer.close()

    def test_01_mask_phone(self):
        self.assertEqual(ops_governance.mask_phone("13812340000"), "138****0000")
        self.assertEqual(ops_governance.mask_phone("13900000001"), "139****0001")
        self.assertEqual(ops_governance.mask_phone(""), "")
        self.assertEqual(ops_governance.mask_phone(None), "")
        self.assertEqual(ops_governance.mask_phone("12345"), "1***5")

    def test_02_non_vendor_forbidden(self):
        cid = _DATA["comp_id"]
        aid = _DATA["cust_id"]
        checks = [
            ("GET", "/vendor/audit", None),
            ("GET", "/vendor/accounts", None),
            ("GET", f"/vendor/accounts/{aid}", None),
            ("POST", f"/vendor/accounts/{aid}/name", {"name": "越权改名", "reason": "test"}),
            ("POST", f"/vendor/accounts/{aid}/disable", {"disabled": True, "reason": "test"}),
            ("POST", f"/vendor/accounts/{aid}/revoke", {"reason": "test"}),
            ("POST", f"/vendor/accounts/{aid}/unlock", {"reason": "test"}),
            ("POST", f"/vendor/companies/{cid}/action", {"action": "note", "version": 1, "note": "x"}),
            ("GET", f"/vendor/companies/{cid}/ledger", None),
        ]
        for method, path, body in checks:
            r = self.customer.request(method, path, json=body)
            self.assertEqual(r.status_code, 401, f"{method} {path} -> {r.status_code} {r.text}")

    def test_03_accounts_list_and_detail_masked(self):
        r = self.vendor.get("/vendor/accounts", params={"q": "张老板"})
        self.assertEqual(r.status_code, 200, r.text)
        data = r.json()
        self.assertEqual(data["count"], 1)
        row = data["rows"][0]
        self.assertEqual(row["phone"], "138****0000")
        self.assertEqual(row["company_count"], 1)
        self.assertGreaterEqual(row["session_count"], 1)
        self.assertIsNotNone(row["locked_until"])

        r2 = self.vendor.get(f"/vendor/accounts/{_DATA['cust_id']}")
        self.assertEqual(r2.status_code, 200, r2.text)
        detail = r2.json()
        self.assertEqual(detail["account"]["phone"], "138****0000")
        self.assertEqual(len(detail["companies"]), 1)
        self.assertEqual(len(detail["devices"]), 1)
        self.assertNotIn("secret", detail["devices"][0])
        self.assertIsNotNone(detail["locked_until"])

    def test_04_account_rename_and_unlock(self):
        aid = _DATA["cust_id"]
        r = self.vendor.post(f"/vendor/accounts/{aid}/name", json={"name": "张三老板", "reason": "核验实名"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["name"], "张三老板")

        r2 = self.vendor.post(f"/vendor/accounts/{aid}/unlock", json={"reason": "人工核验解锁"})
        self.assertEqual(r2.status_code, 200, r2.text)
        self.assertGreaterEqual(r2.json()["cleared"], 1)

        r3 = self.vendor.get(f"/vendor/accounts/{aid}")
        self.assertEqual(r3.status_code, 200)
        self.assertIsNone(r3.json()["locked_until"])

    def test_05_cannot_disable_self(self):
        for disabled in (True, False):
            r = self.vendor.post(f"/vendor/accounts/{_DATA['vendor_id']}/disable", json={"disabled": disabled, "reason": "误操作"})
            self.assertEqual(r.status_code, 403, r.text)
        self.assertEqual(self.vendor.get("/vendor/audit").status_code, 200)

    def test_06_disable_customer_revokes_sessions_and_devices(self):
        aid = _DATA["cust_id"]
        r = self.vendor.post(f"/vendor/accounts/{aid}/disable", json={"disabled": True, "reason": "风控封禁"})
        self.assertEqual(r.status_code, 200, r.text)
        res = r.json()
        self.assertTrue(res["disabled"])
        self.assertGreaterEqual(res["sessions_deleted"], 1)
        self.assertEqual(res["devices_revoked"], 1)

        detail = self.vendor.get(f"/vendor/accounts/{aid}").json()
        self.assertTrue(detail["account"]["disabled"])
        self.assertEqual(detail["account"]["disabled_reason"], "风控封禁")
        self.assertEqual(detail["session_count"], 0)
        self.assertIsNotNone(detail["devices"][0]["revoked_at"])

    def test_07_revoke_account(self):
        rid = _DATA["revoke_id"]
        r = self.vendor.post(f"/vendor/accounts/{rid}/revoke", json={"reason": "丢失手机"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertGreaterEqual(r.json()["sessions_deleted"], 1)
        self.assertEqual(r.json()["devices_revoked"], 1)

        # 原先的客户 cookie 已失效
        self.assertEqual(self.customer.get("/vendor/audit").status_code, 401)

    def test_08_company_action_optimistic_lock_and_note_isolation(self):
        cid = _DATA["comp_id"]
        # 1) 续期到 2028-01-01 (version 1 -> 2)
        r = self.vendor.post(f"/vendor/companies/{cid}/action", json={
            "action": "renew",
            "version": 1,
            "expires": "2028-01-01",
            "amount": "1980.00",
            "ref_no": "HT-2026-001",
            "reason": "年费续费",
        })
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["version"], 2)
        self.assertEqual(r.json()["company"]["expires"], "2028-01-01")

        # 2) 用旧版本 version=1 改备注 -> 必须 409
        r_conflict = self.vendor.post(f"/vendor/companies/{cid}/action", json={
            "action": "note",
            "version": 1,
            "note": "过期版本写入",
        })
        self.assertEqual(r_conflict.status_code, 409, r_conflict.text)
        self.assertEqual(r_conflict.json().get("code"), "version_conflict")

        # 3) 用新版本 version=2 改备注（即使请求里夹带旧 expires，也不能覆盖已续期日期）
        r_note = self.vendor.post(f"/vendor/companies/{cid}/action", json={
            "action": "note",
            "version": 2,
            "note": "VIP客户",
            "expires": "2020-01-01",
        })
        self.assertEqual(r_note.status_code, 200, r_note.text)
        self.assertEqual(r_note.json()["version"], 3)
        self.assertEqual(r_note.json()["company"]["expires"], "2028-01-01")
        self.assertEqual(r_note.json()["company"]["note"], "VIP客户")

        # 4) 调整席位 5 -> 12
        r_seats = self.vendor.post(f"/vendor/companies/{cid}/action", json={
            "action": "seats",
            "version": 3,
            "seats": 12,
            "amount": "700.00",
            "ref_no": "HT-2026-002",
            "reason": "增购7个席位",
        })
        self.assertEqual(r_seats.status_code, 200, r_seats.text)
        self.assertEqual(r_seats.json()["version"], 4)

        # 5) 冻结 -> 解冻 -> purpose -> sub_kind
        r_freeze = self.vendor.post(f"/vendor/companies/{cid}/action", json={"action": "freeze", "version": 4, "reason": "欠费"})
        self.assertEqual(r_freeze.status_code, 200, r_freeze.text)
        self.assertTrue(r_freeze.json()["company"]["frozen"])

        r_unfreeze = self.vendor.post(f"/vendor/companies/{cid}/action", json={"action": "unfreeze", "version": 5, "reason": "已补款"})
        self.assertEqual(r_unfreeze.status_code, 200, r_unfreeze.text)
        self.assertFalse(r_unfreeze.json()["company"]["frozen"])

        r_purpose = self.vendor.post(f"/vendor/companies/{cid}/action", json={"action": "purpose", "version": 6, "purpose": "demo"})
        self.assertEqual(r_purpose.status_code, 200, r_purpose.text)
        self.assertEqual(r_purpose.json()["company"]["purpose"], "demo")

        r_sub = self.vendor.post(f"/vendor/companies/{cid}/action", json={"action": "sub_kind", "version": 7, "sub_kind": "trial"})
        self.assertEqual(r_sub.status_code, 200, r_sub.text)
        self.assertEqual(r_sub.json()["company"]["sub_kind"], "trial")
        self.assertTrue(r_sub.json()["company"]["trial"])

        # 6) 查台账（note 不进 company_ledger）
        ledger = self.vendor.get(f"/vendor/companies/{cid}/ledger")
        self.assertEqual(ledger.status_code, 200, ledger.text)
        kinds = [row["kind"] for row in ledger.json()["rows"]]
        self.assertEqual(kinds, ["sub_kind", "purpose", "unfreeze", "freeze", "seats", "renew"])
        seats_row = next(row for row in ledger.json()["rows"] if row["kind"] == "seats")
        self.assertEqual(seats_row["delta_seats"], 7)
        renew_row = next(row for row in ledger.json()["rows"] if row["kind"] == "renew")
        self.assertEqual(renew_row["old_expires"], "2027-01-01")
        self.assertEqual(renew_row["new_expires"], "2028-01-01")
        self.assertEqual(renew_row["ref_no"], "HT-2026-001")

    def test_09_audit_query_and_sensitive_scrub(self):
        async def _write_sensitive():
            conn = await asyncpg.connect(config.DB_URLS["platform"])
            try:
                await conn.set_type_codec("jsonb", schema="pg_catalog", encoder=lambda x: __import__("json").dumps(x), decoder=__import__("json").loads)
                return await ops_governance.log_audit(
                    conn,
                    _DATA["vendor_id"],
                    "test.scrub",
                    target_company=_DATA["comp_id"],
                    before_data={
                        "name": "ok",
                        "password": "secret-password",
                        "nested": {"token": "abc", "secret": "xyz", "proof": "p1", "keep": 1},
                        "items": [{"api_key": "k", "label": "a"}],
                    },
                    after_data={"amount": Decimal("12.50"), "date": dt.date(2026, 12, 22), "user_token": "t"},
                    reason="敏感字段过滤检查",
                    ref_no="REF-SCRUB",
                )
            finally:
                await conn.close()

        audit_id = asyncio.run(_write_sensitive())
        r = self.vendor.get("/vendor/audit", params={"action": "test.scrub", "company": _DATA["comp_id"], "q": "REF-SCRUB"})
        self.assertEqual(r.status_code, 200, r.text)
        rows = r.json()["rows"]
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["id"], audit_id)
        self.assertEqual(row["before_data"], {"name": "ok", "nested": {"keep": 1}, "items": [{"label": "a"}]})
        self.assertEqual(row["after_data"], {"amount": "12.50", "date": "2026-12-22"})

    def test_10_append_only_permissions(self):
        async def _check():
            conn = await asyncpg.connect(config.DB_URLS["platform"])
            try:
                for sql in (
                    "UPDATE vendor_audit SET reason = 'tampered'",
                    "DELETE FROM vendor_audit",
                    "UPDATE company_ledger SET note = 'tampered'",
                    "DELETE FROM company_ledger",
                ):
                    with self.assertRaises(asyncpg.InsufficientPrivilegeError):
                        await conn.execute(sql)
            finally:
                await conn.close()

        asyncio.run(_check())


if __name__ == "__main__":
    unittest.main()
