"""运营后台 Stage 1 集成测试：挂载真实 erp.main:app，覆盖审计完整性、并发乐观锁、
停用账号全路径拦截、全量 /api/vendor/* 鉴权、只追加权限、0007 回填、服务端筛选与必填原因。"""
import asyncio
import datetime as dt
import io
import json
import unittest
import uuid
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import asyncpg
from fastapi.routing import APIRoute

from .support import Client, Fail, OPS_APP, OPS_PORT, OpsClient, Shop, make_ops_staff, rows

from erp import API, config
from erp.main import app


def _make_vendor():
    return make_ops_staff(role="admin", name="厂商运营")


def _make_bundle_zip(version: str = "9.9.1") -> bytes:
    """制作一个最小合法的页面包 zip。"""
    index_html = b"<!doctype html><html><body>ok</body></html>"
    import hashlib
    files = [{
        "path": "index.html",
        "size": len(index_html),
        "sha256": hashlib.sha256(index_html).hexdigest(),
    }]
    manifest = {
        "version": version,
        "minNative": 1,
        "api": API,
        "server": "",
        "files": files,
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("bundle.json", json.dumps(manifest, separators=(",", ":")))
        z.writestr("index.html", index_html)
    return buf.getvalue()


def _audit_count(action: str, **conds) -> int:
    where = ["action = $1"]
    args = [action]
    for k, v in conds.items():
        args.append(v)
        where.append(f"{k} = ${len(args)}")
    return rows(f"SELECT count(*) AS n FROM vendor_audit WHERE {' AND '.join(where)}", *args, db_name="platform")[0]["n"]


def _unique_phone() -> str:
    return f"138{uuid.uuid4().int % 100000000:08d}"


class OpsIntegrationTest(unittest.TestCase):
    def test_non_vendor_gets_403_on_every_vendor_route(self):
        # 客户进程：所有 /api/vendor/* 一律返回 404（进程隔离）
        # 运营进程：客户会话凭证一律返回 401
        user = Shop("普通客户")
        ops_user = OpsClient()
        ops_user.http.cookies.update(user.http.cookies)
        vendor_routes = [
            (path, sorted(m.upper() for m in ops.keys() if m.lower() in ("get", "post", "put", "delete", "patch")))
            for path, ops in OPS_APP.openapi()["paths"].items()
            if path.startswith("/api/vendor/")
        ]
        self.assertGreaterEqual(len(vendor_routes), 15)
        for path, methods in vendor_routes:
            url = path.removeprefix("/api").replace("{ref}", "1").replace("{key}", "app_name").replace("{version}", "1.0.0")
            for method in methods:
                if method in ("GET", "DELETE"):
                    r_app = user.http.request(method, url)
                    r_ops = ops_user.http.request(method, url)
                elif path == "/api/vendor/bundles" and method == "POST":
                    r_app = user.http.request(method, url, content=b"not-a-zip", headers={"Content-Type": "application/zip"})
                    r_ops = ops_user.http.request(method, url, content=b"not-a-zip", headers={"Content-Type": "application/zip"})
                else:
                    r_app = user.http.request(method, url, json={})
                    r_ops = ops_user.http.request(method, url, json={})
                self.assertEqual(r_app.status_code, 404, f"app {method} {path} -> {r_app.status_code} {r_app.text}")
                self.assertEqual(r_ops.status_code, 401, f"ops {method} {path} -> {r_ops.status_code} {r_ops.text}")
        ops_user.http.close()

    def test_removed_put_company_returns_405(self):
        vendor = _make_vendor()
        s = Shop("旧接口测试")
        resp = vendor.http.put(f"/vendor/companies/{s.id}", json={"seats": 5, "expires": "2099-01-01"})
        self.assertEqual(resp.status_code, 405, resp.text)

    def test_every_vendor_write_audits_success_and_skips_failure(self):
        vendor = _make_vendor()
        phone = _unique_phone()
        expires = "2028-12-31"

        # 1) POST /vendor/companies 失败不留审计，成功留审计 + ledger
        before_create = _audit_count("company.create", actor=vendor.account)
        with self.assertRaises(Fail) as bad:
            vendor.post("/vendor/companies", {
                "phone": phone, "password": "secretPassword1", "owner": "  ",
                "name": "测试店", "seats": 3, "expires": expires,
            })
        self.assertEqual(bad.exception.status, 422)
        self.assertEqual(_audit_count("company.create", actor=vendor.account), before_create)

        cid = vendor.post("/vendor/companies", {
            "phone": phone, "password": "secretPassword1", "owner": "王老板",
            "name": "审计测试企业", "seats": 3, "expires": expires, "note": "合同A1",
            "purpose": "demo", "sub_kind": "gift",
        })["id"]
        self.assertEqual(_audit_count("company.create", actor=vendor.account, target_company=cid), 1)
        audit_row = rows("SELECT after_data FROM vendor_audit WHERE action = 'company.create' AND target_company = $1", cid, db_name="platform")[0]
        after = json.loads(audit_row["after_data"]) if isinstance(audit_row["after_data"], str) else audit_row["after_data"]
        self.assertNotIn("secretPassword1", json.dumps(after))
        self.assertEqual(after["purpose"], "demo")
        self.assertEqual(after["sub_kind"], "gift")
        self.assertFalse(after["trial"])
        ledger = vendor.get(f"/vendor/companies/{cid}/ledger")["rows"]
        self.assertEqual(len(ledger), 1)
        self.assertEqual(ledger[0]["kind"], "create")
        self.assertEqual(ledger[0]["delta_seats"], 3)
        self.assertEqual(ledger[0]["new_expires"], expires)

        aid = rows("SELECT owner FROM company WHERE id = $1", cid, db_name="platform")[0]["owner"]

        # 2) POST /vendor/password 失败不留审计，成功留审计且无密码
        before_pw = _audit_count("account.password_reset", actor=vendor.account)
        with self.assertRaises(Fail) as bad_pw:
            vendor.post("/vendor/password", {"phone": "13700009999", "password": "newPassword123", "reason": "核实"})
        self.assertEqual(bad_pw.exception.status, 404)
        self.assertEqual(_audit_count("account.password_reset", actor=vendor.account), before_pw)

        vendor.post("/vendor/password", {"phone": phone, "password": "newPassword123", "reason": "客户忘记密码"})
        self.assertEqual(_audit_count("account.password_reset", actor=vendor.account, target_account=aid), 1)
        pw_audit = rows("SELECT after_data FROM vendor_audit WHERE action = 'account.password_reset' AND target_account = $1", aid, db_name="platform")[0]
        self.assertNotIn("newPassword123", json.dumps(pw_audit["after_data"]))

        # 3) POST /vendor/bundles 与 PUT /vendor/bundles/{version}
        ver = f"9.{uuid.uuid4().int % 900 + 100}.1"
        bundle_zip = _make_bundle_zip(ver)
        before_up = _audit_count("bundle.upload", actor=vendor.account)
        vendor.call("POST", "/vendor/bundles", content=bundle_zip, params={"note": "首次上传"}, headers={"Content-Type": "application/zip"})
        self.assertEqual(_audit_count("bundle.upload", actor=vendor.account), before_up + 1)

        # 重复上传 409 不增加审计
        with self.assertRaises(Fail) as dup:
            vendor.call("POST", "/vendor/bundles", content=bundle_zip, params={"note": "重复"}, headers={"Content-Type": "application/zip"})
        self.assertEqual(dup.exception.status, 409)
        self.assertEqual(_audit_count("bundle.upload", actor=vendor.account), before_up + 1)

        before_state = _audit_count("bundle.state", actor=vendor.account)
        # 全部发布缺少 reason -> 422 且不增加审计
        with self.assertRaises(Fail) as no_reason:
            vendor.put(f"/vendor/bundles/{ver}", {"state": "live"})
        self.assertEqual(no_reason.exception.status, 422)
        self.assertEqual(_audit_count("bundle.state", actor=vendor.account), before_state)

        # 全部发布带 reason -> 200 且记录审计
        vendor.put(f"/vendor/bundles/{ver}", {"state": "live", "reason": "全量上线"})
        self.assertEqual(_audit_count("bundle.state", actor=vendor.account), before_state + 1)

        # 撤回允许空 reason -> 200 且记录审计
        vendor.put(f"/vendor/bundles/{ver}", {"state": "withdrawn", "reason": ""})
        self.assertEqual(_audit_count("bundle.state", actor=vendor.account), before_state + 2)

        # 4) PUT /vendor/config/{key} 失败不留审计，成功留审计
        before_cfg = _audit_count("config.update", actor=vendor.account)
        cur = {r["key"]: r for r in vendor.get("/vendor/config")["rows"]}["support_note"]
        with self.assertRaises(Fail) as cfg_bad:
            vendor.put("/vendor/config/support_note", {"value": "新内容", "version": cur["version"] + 99, "reason": "过期"})
        self.assertEqual(cfg_bad.exception.status, 409)
        self.assertEqual(_audit_count("config.update", actor=vendor.account), before_cfg)

        vendor.put("/vendor/config/support_note", {"value": "工作日 9:00-18:00", "version": cur["version"], "reason": "更新客服时间"})
        self.assertEqual(_audit_count("config.update", actor=vendor.account), before_cfg + 1)

        # 5) POST /vendor/companies/{ref}/action (plan + version conflict)
        before_plan = _audit_count("company.plan", actor=vendor.account, target_company=cid)
        with self.assertRaises(Fail) as bad_plan:
            vendor.post(f"/vendor/companies/{cid}/action", {"action": "plan", "version": 1, "plan": "  "})
        self.assertEqual(bad_plan.exception.status, 422)
        self.assertEqual(_audit_count("company.plan", actor=vendor.account, target_company=cid), before_plan)

        res = vendor.post(f"/vendor/companies/{cid}/action", {"action": "plan", "version": 1, "plan": "旗舰版", "reason": "升级"})
        self.assertEqual(res["version"], 2)
        self.assertEqual(res["company"]["plan"], "旗舰版")
        self.assertEqual(_audit_count("company.plan", actor=vendor.account, target_company=cid), before_plan + 1)

        # 6) 账号操作必填 reason -> 422
        for path, body in (
            (f"/vendor/accounts/{aid}/disable", {"disabled": True, "reason": "   "}),
            (f"/vendor/accounts/{aid}/disable", {"disabled": False, "reason": ""}),
            (f"/vendor/accounts/{aid}/revoke", {"reason": "   "}),
            (f"/vendor/companies/{cid}/action", {"action": "freeze", "version": 2, "reason": " "}),
            (f"/vendor/companies/{cid}/action", {"action": "unfreeze", "version": 2, "reason": ""}),
        ):
            with self.subTest(path=path, body=body), self.assertRaises(Fail) as e:
                vendor.post(path, body)
            self.assertEqual(e.exception.status, 422)

    def test_concurrent_company_action_version_conflict(self):
        vendor = _make_vendor()
        s = Shop("并发锁测试")
        target = next(r for r in vendor.get("/vendor/companies")["rows"] if r["id"] == s.id)
        ver = target["version"]

        def _hit(note: str) -> int:
            c = OpsClient()
            c.http.cookies.update(vendor.http.cookies)
            try:
                r = c.http.post(f"/vendor/companies/{s.id}/action", json={"action": "note", "version": ver, "note": note})
                return r.status_code
            finally:
                c.http.close()

        with ThreadPoolExecutor(max_workers=2) as pool:
            codes = sorted(pool.map(_hit, ["并发A", "并发B"]))
        self.assertEqual(codes, [200, 409], codes)

    def test_disabled_account_rejected_on_all_four_paths(self):
        vendor = _make_vendor()
        s = Shop("停用测试")
        other = Shop("邀请方")
        # 1) 绑定快捷设备
        dev = s.post("/devices", {"name": "TestPhone"})
        # 2) 创建邀请以便测试加入企业
        invite_code = other.post("/members", {"phone": s.phone, "name": "被邀", "role": "sales"})["code"]
        # 3) 创建电脑端扫码请求并在封禁前批准
        pc = Client()
        qr = pc.post("/qr/start")
        s.post("/qr/decide", {"ticket": qr["ticket"], "code": qr["code"], "approve": True})

        # 在 DB 直接保留一个有效 session 用于测 decide/join（不走 API 删会话）
        rows("UPDATE account SET disabled = true, disabled_reason = '测试封禁' WHERE id = $1", s.account, db_name="platform")

        # 路径1：密码登录
        with self.assertRaises(Fail) as e1:
            Client().login(s.phone)
        self.assertEqual(e1.exception.status, 403)

        # 路径2：设备快捷登录
        with self.assertRaises(Fail) as e2:
            Client().post("/login/device", {"id": dev["id"], "secret": dev["secret"]})
        self.assertEqual(e2.exception.status, 403)

        # 路径3：扫码登录（poll 与 decide 均拒绝）
        self.assertEqual(pc.post("/qr/poll", {"ticket": qr["ticket"]})["state"], "expired")
        qr2 = pc.post("/qr/start")
        with self.assertRaises(Fail) as e3:
            s.post("/qr/decide", {"ticket": qr2["ticket"], "code": qr2["code"], "approve": True})
        self.assertEqual(e3.exception.status, 403)

        # 路径4：加入企业
        with self.assertRaises(Fail) as e4:
            s.post("/join", {"company": other.id, "code": invite_code})
        self.assertEqual(e4.exception.status, 403)

    def test_append_only_role_restrictions(self):
        async def _check():
            conn = await asyncpg.connect(config.DB_URLS["platform"])
            try:
                for sql in (
                    "UPDATE vendor_audit SET reason = 'x'",
                    "DELETE FROM vendor_audit",
                    "UPDATE company_ledger SET note = 'x'",
                    "DELETE FROM company_ledger",
                ):
                    with self.assertRaises(asyncpg.InsufficientPrivilegeError):
                        await conn.execute(sql)
            finally:
                await conn.close()

        asyncio.run(_check())

    def test_account_detail_and_audit_shapes_used_by_pages(self):
        """页面直接渲染这些字段，形状变了会白屏或显示不出改动，要和 apps/ops/src/types.ts 一起改。"""
        vendor = _make_vendor()
        s = Shop("字段形状")
        s.post("/devices", {"name": "测试手机"})
        detail = vendor.get(f"/vendor/accounts/{s.account}")
        self.assertEqual(set(detail), {"account", "companies", "session_count", "devices", "locked_until"})
        self.assertEqual([set(d) for d in detail["devices"]], [{"id", "name", "created_at", "used_at", "revoked_at"}])
        self.assertEqual(
            set(detail["companies"][0]),
            {"id", "name", "state", "frozen", "expires", "seats", "purpose", "sub_kind", "joined", "is_owner"},
        )
        self.assertIs(detail["companies"][0]["is_owner"], True)

        vendor.post(f"/vendor/companies/{s.id}/action", {"action": "seats", "version": 1, "seats": 9, "reason": "加人"})
        log = vendor.get("/vendor/audit", company=s.id, action="company.seats")["rows"][0]
        self.assertIsInstance(log["before_data"], dict)
        self.assertEqual(log["after_data"]["seats"], 9)

    def test_create_for_existing_account_needs_explicit_choice(self):
        """老客户再开一家不能悄悄换掉密码；真要重设，单独记一条审计。"""
        vendor = make_ops_staff(role="support")
        s = Shop("老客户")
        body = {"phone": s.phone, "password": "brandNew123", "owner": "老客户", "name": "第二家店", "seats": 3, "expires": "2099-01-01"}
        with self.assertRaises(Fail) as bad:
            vendor.post("/vendor/companies", body)
        self.assertEqual(bad.exception.status, 409)

        kept = vendor.post("/vendor/companies", body | {"existing": "keep"})["id"]
        self.assertIn("第二家店", [c["name"] for c in s.get("/me")["companies"]])           # 没被踢下线
        Client().login(s.phone)                                                         # 原密码照旧
        self.assertEqual(_audit_count("account.password_reset", actor=vendor.account), 0)

        reset = vendor.post("/vendor/companies", body | {"name": "第三家店", "existing": "reset", "reason": "电话核实是本人"})["id"]
        with self.assertRaises(Fail) as out:
            s.get("/me")
        self.assertEqual(out.exception.status, 401)
        Client().login(s.phone, "brandNew123")
        log = rows("SELECT reason, target_account, target_company FROM vendor_audit WHERE action = 'account.password_reset' AND actor = $1", vendor.account, db_name="platform")
        self.assertEqual([tuple(r) for r in log], [("电话核实是本人", s.account, reset)])
        created = rows("SELECT target_company, after_data->>'existing' AS existing FROM vendor_audit WHERE action = 'company.create' AND actor = $1 ORDER BY id", vendor.account, db_name="platform")
        self.assertEqual([(r["target_company"], r["existing"]) for r in created], [(kept, "keep"), (reset, "reset")])

        # 我们自己人的账号不能借开通企业重设
        other = make_ops_staff(role="release")
        with self.assertRaises(Fail) as own:
            vendor.post("/vendor/companies", body | {"phone": other.phone, "existing": "reset", "reason": "x"})
        self.assertEqual(own.exception.status, 403)

    def test_migration_0007_backfill(self):
        owner = rows("SELECT id FROM account LIMIT 1", db_name="platform")[0]["id"]
        cid = rows(
            "INSERT INTO company(name, db, owner, seats, expires, trial, sub_kind) VALUES ('历史试用', 'biz0', $1, 5, '2028-01-01', true, 'paid') RETURNING id",
            owner,
            db_name="platform",
        )[0]["id"]
        sql = (Path(__file__).resolve().parents[1] / "erp" / "migrations" / "platform" / "0007_ops_sub_kind_backfill.sql").read_text()

        async def _apply():
            conn = await asyncpg.connect(config.DB_OWNER_URLS["platform"])
            try:
                await conn.execute(sql)
            finally:
                await conn.close()

        asyncio.run(_apply())
        sub_kind = rows("SELECT sub_kind FROM company WHERE id = $1", cid, db_name="platform")[0]["sub_kind"]
        self.assertEqual(sub_kind, "trial")

    def test_company_list_masks_phone_for_every_role(self):
        s = Shop("脱敏企业")
        for role in ("admin", "support", "finance", "release"):
            with self.subTest(role=role):
                found = make_ops_staff(role=role).get("/vendor/companies", q=s.phone)      # 仍能按完整手机号搜到
                self.assertEqual([r["phone"] for r in found["rows"]], [f"{s.phone[:3]}****{s.phone[-4:]}"])
                self.assertNotIn(s.phone, json.dumps(found))

    def test_companies_server_side_filter_purpose_and_sub_kind(self):
        vendor = _make_vendor()
        tag = uuid.uuid4().hex[:6]
        for label, purpose, sub_kind in (
            ("客户正式", "customer", "paid"),
            ("演示赠送", "demo", "gift"),
            ("内部测试", "test", "trial"),
        ):
            vendor.post("/vendor/companies", {
                "phone": _unique_phone(), "password": "testPassword1", "owner": "负责人",
                "name": f"筛选-{tag}-{label}", "seats": 2, "expires": "2028-01-01",
                "purpose": purpose, "sub_kind": sub_kind,
            })

        res_demo = vendor.get("/vendor/companies", q=f"筛选-{tag}", purpose="demo")
        self.assertEqual(res_demo["count"], 1)
        self.assertEqual(res_demo["rows"][0]["purpose"], "demo")
        self.assertEqual(res_demo["rows"][0]["sub_kind"], "gift")

        res_trial = vendor.get("/vendor/companies", q=f"筛选-{tag}", sub_kind="trial")
        self.assertEqual(res_trial["count"], 1)
        self.assertEqual(res_trial["rows"][0]["purpose"], "test")
        self.assertTrue(res_trial["rows"][0]["trial"])

        with self.assertRaises(Fail) as bad:
            vendor.get("/vendor/companies", purpose="invalid")
        self.assertEqual(bad.exception.status, 422)


if __name__ == "__main__":
    unittest.main()
