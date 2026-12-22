"""运营后台 Stage 1 集成测试：挂载真实 erp.main:app，覆盖审计完整性、并发乐观锁、
停用账号全路径拦截、全量 /api/vendor/* 鉴权、只追加权限、0007 回填、服务端筛选与必填原因。"""
import asyncio
import datetime as dt
import io
import json
import subprocess
import sys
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
        self.assertEqual(set(detail), {"account", "companies", "session_count", "devices", "locked_until", "today"})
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
        sql = (Path(__file__).resolve().parents[1] / "erp" / "migrations" / "platform" / "0007_ops_sub_kind_backfill.sql").read_text().split(";")[0]      # 只重放回填这一句，后面的约束已被新迁移替换
        self.assertIn("UPDATE company SET sub_kind", sql)

        async def _apply():
            conn = await asyncpg.connect(config.DB_OWNER_URLS["platform"])
            try:
                await conn.execute(sql)
            finally:
                await conn.close()

        asyncio.run(_apply())
        sub_kind = rows("SELECT sub_kind FROM company WHERE id = $1", cid, db_name="platform")[0]["sub_kind"]
        self.assertEqual(sub_kind, "trial")

    def test_company_status_filter_matches_overview(self):
        """概览写着几家，点进列表就是几家；边界日期、暂停和卡住都按同一口径。"""
        vendor = _make_vendor()
        tag, owner = uuid.uuid4().hex[:6], Shop("状态筛选").account
        today = dt.date.fromisoformat(vendor.get("/vendor/overview")["today"])
        for label, days, state, frozen, age, purpose in (
            ("正常", 8, "active", False, 0, "customer"),
            ("七天", 7, "active", False, 0, "customer"),
            ("今天", 0, "active", False, 0, "customer"),
            ("昨天", -1, "active", False, 0, "customer"),
            ("暂停", 3, "active", True, 0, "customer"),
            ("卡住", 90, "opening", False, 11, "customer"),
            ("刚开", 90, "opening", False, 1, "customer"),
            ("测试", 3, "active", False, 0, "test"),
        ):
            rows("""INSERT INTO company(name, db, owner, state, seats, expires, frozen, purpose, created_at)
                    VALUES ($1, 'biz0', $2, $3, 3, $4, $5, $6, now() - make_interval(mins => $7))""",
                 f"{tag}-{label}", owner, state, today + dt.timedelta(days=days), frozen, purpose, age, db_name="platform")

        want = {
            "active": {"正常", "七天", "今天", "测试"},
            "expiring": {"七天", "今天", "测试"},
            "expired": {"昨天"},
            "frozen": {"暂停"},
            "stuck": {"卡住"},
        }
        overview = vendor.get("/vendor/overview")
        keys = {"active": "active_companies", "expiring": "expiring_7d", "expired": "expired_companies", "frozen": "frozen_companies", "stuck": "opening_stuck"}
        for status, labels in want.items():
            with self.subTest(status=status):
                got = vendor.get("/vendor/companies", q=tag, status=status)
                self.assertEqual({r["name"].split("-")[1] for r in got["rows"]}, labels)
                self.assertEqual(got["count"], len(labels))
                self.assertEqual(vendor.get("/vendor/companies", purpose="customer", status=status)["count"], overview[keys[status]])
        soon = vendor.get("/vendor/companies", q=tag, status="expiring", purpose="customer")["rows"]
        self.assertEqual([r["name"].split("-")[1] for r in soon], ["今天", "七天"])              # 先到期的在前
        self.assertEqual({r["name"].split("-")[1] for r in vendor.get("/vendor/companies", q=tag)["rows"] if r["opening_stuck"]}, {"卡住"})
        with self.assertRaises(Fail) as bad:
            vendor.get("/vendor/companies", status="unknown")
        self.assertEqual(bad.exception.status, 422)

    def _ledger_company(self, vendor, name, **extra):
        return vendor.post("/vendor/companies", {"phone": _unique_phone(), "password": "secretPassword1", "owner": "台账老板", "name": name, "seats": 3, "expires": "2099-01-01"} | extra)["id"]

    def test_ledger_across_companies_filters_and_totals(self):
        vendor = _make_vendor()
        mark = uuid.uuid4().hex[:10]
        paid = self._ledger_company(vendor, f"付费{mark}", amount="1980.50", ref_no=f"HT-{mark}")
        demo = self._ledger_company(vendor, f"演示{mark}", purpose="demo", amount="7.00")
        vendor.post(f"/vendor/companies/{paid}/action", {"action": "seats", "version": 1, "seats": 5, "amount": "200", "reason": "增购"})
        vendor.post(f"/vendor/companies/{paid}/action", {"action": "sub_kind", "version": 2, "sub_kind": "gift", "reason": "补偿"})

        def ask(**f):
            return vendor.get("/vendor/ledger", **({"q": mark} | f))

        every = ask()
        self.assertEqual([(r["company"], r["kind"], r["amount"]) for r in every["rows"]],
                         [(paid, "sub_kind", None), (paid, "seats", "200"), (demo, "create", "7"), (paid, "create", "1980.5")])
        self.assertEqual(every["rows"][0]["note"], "付费订阅 → 赠送 (补偿)")
        self.assertEqual(every["rows"][0]["company_name"], f"付费{mark}")
        self.assertEqual((every["count"], every["summary"]["amount"], every["summary"]["paid_count"]), (4, "2187.5", 3))
        self.assertEqual({k["kind"]: k["amount"] for k in every["summary"]["kinds"]}, {"create": "1987.5", "seats": "200", "sub_kind": "0"})

        # 合计跟着筛选走，不随分页变
        self.assertEqual(ask(purpose="customer")["summary"]["amount"], "2180.5")
        self.assertEqual((ask(kind="create")["count"], ask(paid=True)["count"]), (2, 3))
        page = ask(size=1, page=2)
        self.assertEqual((len(page["rows"]), page["count"], page["summary"]["amount"]), (1, 4, "2187.5"))
        self.assertEqual(ask(q=f"HT-{mark}")["count"], 1)
        self.assertEqual({r["company"] for r in ask(q=str(paid))["rows"]}, {paid})
        self.assertEqual(ask(q="没有" + mark)["summary"], {"amount": "0", "paid_count": 0, "kinds": []})

        # 企业详情里的台账也带单号、金额和中文说明，并且能翻页
        one = vendor.get(f"/vendor/companies/{paid}/ledger", size=1, page=3)
        self.assertEqual((one["count"], one["rows"][0]["kind"], one["rows"][0]["ref_no"], one["rows"][0]["amount"]), (3, "create", f"HT-{mark}", "1980.5"))
        self.assertEqual(vendor.get(f"/vendor/companies/{paid}/ledger")["rows"][0]["note"], "付费订阅 → 赠送 (补偿)")
        created = vendor.get("/vendor/audit", action="company.create", company=paid)["rows"][0]
        self.assertEqual((created["after_data"]["amount"], created["ref_no"]), ("1980.50", f"HT-{mark}"))

        # 金额多出的小数位和负数直接拒绝，不悄悄四舍五入
        for bad in ("1.005", "-1", "1234567890123"):
            r = vendor.http.post(f"/vendor/companies/{paid}/action", json={"action": "renew", "version": 3, "expires": "2099-02-01", "amount": bad, "reason": "x"})
            self.assertEqual(r.status_code, 422, r.text)
            self.assertIn("金额", r.json()["error"])

        # 客服和发布看不到跨企业的金额
        for role in ("support", "release"):
            other = make_ops_staff(role=role)
            for path in ("/vendor/ledger", "/vendor/ledger/export"):
                self.assertEqual(other.http.get(path).status_code, 403)
        self.assertEqual(make_ops_staff(role="finance").get("/vendor/ledger", q=mark)["count"], 4)

    def test_ledger_export_matches_list_and_is_audited(self):
        from openpyxl import load_workbook

        from erp import ops_ledger
        vendor = _make_vendor()
        mark = uuid.uuid4().hex[:10]
        cid = self._ledger_company(vendor, f"=1+1{mark}", amount="88.80", ref_no="=cmd()")
        r = vendor.http.get("/vendor/ledger/export", params={"q": mark, "paid": True})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.headers["content-type"], ops_ledger.XLSX)
        self.assertIn("filename*=UTF-8''", r.headers["content-disposition"])
        lines = list(load_workbook(io.BytesIO(r.content)).active.iter_rows())
        self.assertIn("登记金额合计 88.80 元", lines[0][0].value)
        self.assertEqual([c.value for c in lines[1]], ops_ledger.HEAD)
        got = dict(zip(ops_ledger.HEAD, lines[2]))
        self.assertEqual((got["企业编号"].value, got["类型"].value, got["登记金额"].value), (cid, "开通", 88.8))
        self.assertEqual((got["企业"].data_type, got["参考单号"].data_type), ("s", "s"))       # 等号开头的内容不能变成公式
        # Excel 里是本地时间，和页面上看到的一致
        shown = vendor.get("/vendor/ledger", q=mark)["rows"][0]["at"][:19]
        self.assertEqual(got["时间"].value.isoformat(timespec="seconds"), shown)
        log = vendor.get("/vendor/audit", action="ledger.export")["rows"][0]
        self.assertEqual((log["actor"], log["after_data"]), (vendor.account, {"rows": 1, "q": mark, "paid": True}))

        # 日期颠倒被拒绝，也不记导出
        before = _audit_count("ledger.export")
        self.assertEqual(vendor.http.get("/vendor/ledger/export", params={"since": "2026-12-31", "until": "2026-01-01"}).status_code, 422)
        self.assertEqual(_audit_count("ledger.export"), before)

    def test_ledger_export_refuses_more_than_limit(self):
        """超过上限不给半份文件，也不记导出；正好到上限的能完整导出。"""
        from openpyxl import load_workbook

        from erp import ops_ledger
        vendor = _make_vendor()
        mark = uuid.uuid4().hex
        cid = self._ledger_company(vendor, "导出上限")
        rows("INSERT INTO company_ledger(company, kind, amount, note) SELECT $1, 'adjust', 1, $2 FROM generate_series(1, $3::int)", cid, mark, ops_ledger.MAX_ROWS, db_name="platform")
        full = vendor.http.get("/vendor/ledger/export", params={"q": mark})
        self.assertEqual(full.status_code, 200, full.text[:200])
        self.assertEqual(sum(1 for _ in load_workbook(io.BytesIO(full.content), read_only=True).active.iter_rows()), ops_ledger.MAX_ROWS + 2)
        rows("INSERT INTO company_ledger(company, kind, amount, note) VALUES ($1, 'adjust', 1, $2)", cid, mark, db_name="platform")
        before = _audit_count("ledger.export", actor=vendor.account)
        over = vendor.http.get("/vendor/ledger/export", params={"q": mark})
        self.assertEqual(over.status_code, 422)
        self.assertIn(f"超过 {ops_ledger.MAX_ROWS} 条", over.json()["error"])
        self.assertEqual(_audit_count("ledger.export", actor=vendor.account), before)

    def _refused(self, status, tip, call, *args):
        with self.assertRaises(Fail) as e:
            call(*args)
        self.assertEqual(e.exception.status, status, e.exception.body)
        self.assertIn(tip, e.exception.body["error"])
        return e.exception.body

    def test_unchanged_action_is_refused_and_records_no_money(self):
        vendor = _make_vendor()
        cid = self._ledger_company(vendor, "没改内容")
        url = f"/vendor/companies/{cid}/action"
        base = {"version": 1, "amount": "1980", "reason": "收款"}
        for body in ({"action": "renew", "expires": "2099-01-01"}, {"action": "seats", "seats": 3}, {"action": "plan", "plan": " 标准版 "},
                     {"action": "sub_kind", "sub_kind": "paid"}, {"action": "purpose", "purpose": "customer"}, {"action": "unfreeze"}):
            with self.subTest(body["action"]), self.assertRaises(Fail) as e:
                vendor.post(url, base | body)
            self.assertEqual(e.exception.status, 422)
        self.assertEqual(vendor.get(f"/vendor/companies/{cid}/ledger")["count"], 1)       # 只有开通那条
        # 备注没有金额，已经是这个内容就算保存好了：重试时不会误报“被别人改过”
        note = {"action": "note", "version": 1, "note": "老客户", "reason": "x"}
        self.assertEqual(vendor.post(url, note)["version"], 2)
        again = vendor.post(url, note)
        self.assertEqual((again["repeated"], again["version"], _audit_count("company.note", target_company=cid)), (True, 2, 1))
        base["version"] = 2
        # 版本旧了先说被别人改过，不说“没有变化”
        vendor.post(url, {"action": "seats", "version": 2, "seats": 4, "reason": "x"})
        self._refused(409, "已被其他人修改", vendor.post, url, {"action": "seats", "version": 2, "seats": 4, "reason": "x"})

    def test_adjust_corrects_total_without_touching_company(self):
        vendor = make_ops_staff(role="finance")
        cid = self._ledger_company(_make_vendor(), mark := "更正" + uuid.uuid4().hex[:8], amount="19800")
        url = f"/vendor/companies/{cid}/action"
        for bad in ({}, {"amount": "0"}, {"amount": "-1.005"}):
            self._refused(422, "金额", vendor.post, url, {"action": "adjust", "version": 1, "reason": "填错"} | bad)
        self._refused(422, "原因", vendor.post, url, {"action": "adjust", "version": 1, "amount": "-1"})
        self._refused(422, "不能是负数", vendor.post, url, {"action": "seats", "version": 1, "seats": 9, "amount": "-1", "reason": "x"})
        was = vendor.get("/vendor/companies", q=mark)["rows"][0]
        vendor.post(url, {"action": "adjust", "version": 1, "amount": "-17820.00", "reason": "多填一个零", "ref_no": "TK-1"})
        now = vendor.get("/vendor/companies", q=mark)["rows"][0]
        self.assertEqual(now, was | {"version": 2})
        led = vendor.get("/vendor/ledger", q=mark, paid=True)
        self.assertEqual((led["count"], led["summary"]["amount"], led["summary"]["paid_count"]), (2, "1980", 2))
        self.assertEqual((led["rows"][0]["kind"], led["rows"][0]["amount"], led["rows"][0]["note"]), ("adjust", "-17820", "多填一个零"))

    def test_same_request_is_recorded_once(self):
        """回复在路上丢了，再点一次：用同一个提交编号，不会重复登记金额，也不会开出两家。"""
        vendor, other = _make_vendor(), _make_vendor()
        mark, key = "重试" + uuid.uuid4().hex[:8], uuid.uuid4().hex
        body = {"phone": _unique_phone(), "password": "secretPassword1", "owner": "老板", "name": mark, "seats": 3, "expires": "2099-01-01", "amount": "100", "request": key}
        first, again = vendor.post("/vendor/companies", body), vendor.post("/vendor/companies", body)
        self.assertEqual((again["id"], again["repeated"], first["opening"]), (first["id"], True, False))
        self._refused(409, "提交编号重复", other.post, "/vendor/companies", body | {"phone": _unique_phone()})
        # 改过内容再点，不能说“已经成功”：手机号、密码改了都没有存
        for changed in ({"phone": _unique_phone()}, {"password": "anotherPassword1"}, {"amount": "200"}):
            self._refused(409, f"编号 {first['id']}", vendor.post, "/vendor/companies", body | changed)
        self.assertNotIn("secretPassword1", str(rows("SELECT * FROM company_ledger WHERE company = $1", first["id"], db_name="platform")))

        url, key = f"/vendor/companies/{first['id']}/action", uuid.uuid4().hex
        renew = {"action": "renew", "version": 1, "expires": "2099-06-01", "amount": "3000", "reason": "续费", "request": key}
        self.assertNotIn("repeated", vendor.post(url, renew))
        for version in (1, 2):      # 页面自动刷新过版本号也一样认得出
            r = vendor.post(url, renew | {"version": version})
            self.assertEqual((r["repeated"], r["version"], r["company"]["expires"]), (True, 2, "2099-06-01"))
        for changed in ({"expires": "2100-06-01"}, {"amount": "3200"}):
            self.assertEqual(self._refused(409, "这次改的没有保存", vendor.post, url, renew | changed)["code"], "request_changed")
        self._refused(409, "提交编号重复", vendor.post, url, {"action": "seats", "version": 2, "seats": 8, "reason": "x", "request": key})
        self.assertEqual(vendor.get("/vendor/ledger", q=mark)["summary"]["amount"], "3100")
        self.assertEqual(vendor.get("/vendor/companies", q=mark)["count"], 1)

        # 两次同时到，也只记一条
        key = uuid.uuid4().hex
        with ThreadPoolExecutor(4) as pool:
            codes = list(pool.map(lambda _: vendor.http.post(url, json={"action": "adjust", "version": 2, "amount": "5", "reason": "并发", "request": key}).status_code, range(4)))
        self.assertEqual(set(codes), {200})
        self.assertEqual(vendor.get("/vendor/ledger", q=mark, kind="adjust")["count"], 1)

        # 开通也一样：不管手机号是不是老客户，两次叠在一起都只开一家，也不会误报手机号被占用
        for extra in ({"phone": _unique_phone()}, {"phone": Shop("老客户").phone, "existing": "keep"}):
            name = "叠着点" + uuid.uuid4().hex[:8]
            both = body | extra | {"name": name, "request": uuid.uuid4().hex}
            with ThreadPoolExecutor(3) as pool:
                got = [r.json() for r in pool.map(lambda _: vendor.http.post("/vendor/companies", json=both), range(3))]
            self.assertEqual(len({g.get("id") for g in got}), 1, got)
            self.assertEqual(vendor.get("/vendor/companies", q=name)["count"], 1)

    def test_opening_failure_is_reported_and_can_be_finished(self):
        """业务库出错时企业已经登记：照实告诉运营人员，之后能在后台补完，老板切换企业时也会补。"""
        vendor = make_ops_staff(role="support")
        mark = "开账失败" + uuid.uuid4().hex[:8]
        rows(f"""CREATE FUNCTION test_block() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN IF NEW.name LIKE '{mark}%' THEN RAISE EXCEPTION 'blocked'; END IF; RETURN NEW; END $$""")
        rows("CREATE TRIGGER test_block BEFORE INSERT ON tenant FOR EACH ROW EXECUTE FUNCTION test_block()")
        s = Shop("老店")
        try:
            made = [vendor.post("/vendor/companies", {"phone": s.phone, "password": "secretPassword1", "owner": "老板", "name": mark + str(i), "seats": 3,
                                                      "expires": "2099-01-01", "existing": "keep"}) for i in range(2)]
            self.assertEqual([m["opening"] for m in made], [True, True])
            self.assertEqual({r["state"] for r in vendor.get("/vendor/companies", q=mark)["rows"]}, {"opening"})
            self.assertGreaterEqual(vendor.http.post(f"/vendor/companies/{made[0]['id']}/open").status_code, 500)
            self.assertEqual(_audit_count("company.open", target_company=made[0]["id"]), 0)
            # 新的那家开不了账，不能连累他原来那家：照样能登录、能用
            back = Client().login(s.phone)
            back.post("/choose", {"company": s.id})
            self.assertEqual(back.get("/me")["company"]["id"], s.id)
        finally:
            rows("DROP TRIGGER test_block ON tenant")
            rows("DROP FUNCTION test_block()")
        vendor.post(f"/vendor/companies/{made[0]['id']}/open")
        vendor.post(f"/vendor/companies/{made[0]['id']}/open")        # 已经开好的再点一次没有影响
        self.assertEqual(_audit_count("company.open", target_company=made[0]["id"], actor=vendor.account), 1)
        for m in made:      # 第二家没在后台补，老板切过去时自动补上
            s.post("/choose", {"company": m["id"]})
            me = s.get("/me")
            self.assertNotIn("blocked", me)
            self.assertEqual(me["company"]["id"], m["id"])
        self.assertEqual({r["state"] for r in vendor.get("/vendor/companies", q=mark)["rows"]}, {"active"})

    def test_disabled_and_locked_accounts_when_creating_or_resetting(self):
        vendor = _make_vendor()
        s = Shop("锁定客户")
        body = {"phone": s.phone, "password": "brandNew123", "owner": "老板", "name": "再开一家", "seats": 3, "expires": "2099-01-01"}
        guest = Client()
        for _ in range(5):
            guest.http.post("/login", json={"phone": s.phone, "password": "wrong-one"})
        self._refused(429, "错误次数太多", guest.login, s.phone)
        vendor.post("/vendor/password", {"phone": s.phone, "password": "brandNew123", "reason": "电话核实"})
        Client().login(s.phone, "brandNew123")      # 新密码马上能用，不用再等 10 分钟

        vendor.post(f"/vendor/accounts/{s.account}/disable", {"disabled": True, "reason": "欠费"})
        for extra in ({"existing": "keep"}, {"existing": "reset", "reason": "x"}):
            self._refused(403, "封禁", vendor.post, "/vendor/companies", body | extra)
        self._refused(403, "封禁", vendor.post, "/vendor/password", {"phone": s.phone, "password": "another123", "reason": "x"})
        self.assertEqual(vendor.get(f"/vendor/accounts/{s.account}")["companies"][0]["id"], s.id)
        self.assertEqual(len(vendor.get(f"/vendor/accounts/{s.account}")["companies"]), 1)
        self._refused(422, "到期日不能早于今天", vendor.post, "/vendor/companies", body | {"phone": _unique_phone(), "expires": "2025-01-01"})

    def test_change_login_phone(self):
        vendor = _make_vendor()
        s, taken = Shop("换号企业"), Shop("占用号码")
        new = _unique_phone()
        url = f"/vendor/accounts/{s.account}/phone"
        self._refused(409, "已经有账号", vendor.post, url, {"phone": taken.phone, "reason": "x"})
        self._refused(422, "一样", vendor.post, url, {"phone": s.phone, "reason": "x"})
        self._refused(403, "自己人", vendor.post, f"/vendor/accounts/{make_ops_staff(role='support').account}/phone", {"phone": new, "reason": "x"})
        early = Client()
        for _ in range(5):      # 老板先拿真号码试了几次
            early.http.post("/login", json={"phone": new, "password": "test1234"})
        self._refused(429, "错误次数太多", early.login, new)
        vendor.post(url, {"phone": new, "reason": "开通时输错"})
        self._refused(401, "", s.get, "/me")
        guest = Client()
        self._refused(401, "手机号或密码不对", guest.login, s.phone)
        self.assertEqual(guest.login(new).get("/me")["account"]["id"], s.account)
        self.assertEqual(rows("SELECT phone FROM member WHERE company = $1 AND account = $2", s.id, s.account)[0]["phone"], new)
        # 企业里正好锁着这名员工时马上说明，不两边干等 10 秒；整体不改
        import asyncpg

        async def busy():
            conn = await asyncpg.connect(config.DB_OWNER_URLS["biz0"])
            try:
                async with conn.transaction():
                    await conn.execute("SELECT 1 FROM member WHERE company = $1 AND account = $2 FOR NO KEY UPDATE", s.id, s.account)
                    return await asyncio.to_thread(vendor.http.post, url, json={"phone": _unique_phone(), "reason": "x"})
            finally:
                await conn.close()

        r = asyncio.run(busy())
        self.assertEqual((r.status_code, r.json()["error"]), (409, "这名员工的资料正在被修改，请稍后再试"))
        self.assertEqual(rows("SELECT phone FROM account WHERE id = $1", s.account, db_name="platform")[0]["phone"], new)
        log = vendor.get("/vendor/audit", action="account.phone", account=s.account)["rows"][0]
        self.assertEqual((log["before_data"], log["after_data"]), ({"phone": f"{s.phone[:3]}****{s.phone[-4:]}"}, {"phone": f"{new[:3]}****{new[-4:]}"}))
        self.assertNotIn(new, json.dumps(log))

    def test_renamed_company_is_found_by_new_name_and_id(self):
        vendor = _make_vendor()
        s = Shop("旧名字" + uuid.uuid4().hex[:8])
        name = "新名字" + uuid.uuid4().hex[:8]
        s.put("/settings", {"name": name})
        for q in (name, str(s.id)):
            self.assertIn(s.id, [r["id"] for r in vendor.get("/vendor/companies", q=q)["rows"]])
        self.assertIn(name, [c["name"] for c in s.get("/me")["companies"]])
        vendor.post(f"/vendor/companies/{s.id}/action", {"action": "note", "version": 1, "note": "改名客户"})
        self.assertEqual({r["target_company"] for r in vendor.get("/vendor/audit", q=name)["rows"]}, {s.id})

        # 早先没同步过来的，升级命令一起对齐
        rows("UPDATE company SET name = '没同步' WHERE id = $1", s.id, db_name="platform")
        r = subprocess.run([sys.executable, "-B", "-m", "erp", "migrate"], cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr[-600:])
        self.assertIn("对齐了", r.stdout)
        self.assertEqual(rows("SELECT name FROM company WHERE id = $1", s.id, db_name="platform")[0]["name"], name)

    def test_search_treats_underscore_and_percent_literally(self):
        """单号里的 _ 和 % 不是通配符，不然按单号对账合计会偏大。"""
        vendor = _make_vendor()
        cid = self._ledger_company(vendor, "通配符")
        mark = uuid.uuid4().hex[:8]
        for i, no in enumerate((f"{mark}_1", f"{mark}-1", f"{mark}A1", f"{mark}%", f"{mark}\\1")):
            vendor.post(f"/vendor/companies/{cid}/action", {"action": "adjust", "version": i + 1, "amount": "10", "reason": "x", "ref_no": no})
        for q in (f"{mark}_1", f"{mark}%", f"{mark}\\1"):
            with self.subTest(q):
                got = vendor.get("/vendor/ledger", q=q)
                self.assertEqual(([r["ref_no"] for r in got["rows"]], got["summary"]["amount"]), ([q], "10"))
                self.assertEqual(vendor.get("/vendor/audit", q=q)["count"], 1)
        self.assertEqual(vendor.get("/vendor/companies", q="_")["count"], 0)

    def test_ledger_search_matches_chinese_labels(self):
        vendor = _make_vendor()
        cid = self._ledger_company(vendor, "中文搜索")
        vendor.post(f"/vendor/companies/{cid}/action", {"action": "sub_kind", "version": 1, "sub_kind": "gift", "reason": "补偿"})
        vendor.post(f"/vendor/companies/{cid}/action", {"action": "purpose", "version": 2, "purpose": "demo", "reason": "演练"})
        for q, kind in (("赠送", "sub_kind"), ("付费订阅", "sub_kind"), ("演示企业", "purpose")):
            with self.subTest(q):
                self.assertIn((cid, kind), [(r["company"], r["kind"]) for r in vendor.get("/vendor/ledger", q=q, size=200)["rows"]])

    def test_date_range_uses_local_days_and_includes_both_ends(self):
        vendor = _make_vendor()
        cid = self._ledger_company(vendor, "日期边界")
        mark = uuid.uuid4().hex
        # 本地时间：3 月 1 日 00:00、3 月 2 日 23:59:59.9、3 月 3 日 00:00
        for at in ("2026-02-28T16:00:00+00:00", "2026-03-02T15:59:59.9+00:00", "2026-03-02T16:00:00+00:00"):
            moment = dt.datetime.fromisoformat(at)
            rows("INSERT INTO vendor_audit(actor, action, reason, at) VALUES ($1, 'company.note', $2, $3)", vendor.account, mark, moment, db_name="platform")
            rows("INSERT INTO company_ledger(company, actor, kind, note, at) VALUES ($1, $2, 'renew', $3, $4)", cid, vendor.account, mark, moment, db_name="platform")
        for path in ("/vendor/audit", "/vendor/ledger"):
            def count(**f):
                return vendor.get(path, q=mark, **f)["count"]
            with self.subTest(path):
                self.assertEqual(count(), 3)
                self.assertEqual(count(since="2026-03-01", until="2026-03-02"), 2)
                self.assertEqual(count(since="2026-03-02"), 2)
                self.assertEqual(count(until="2026-03-01"), 1)
                self.assertEqual(count(since="2026-03-03", until="2026-03-03"), 1)
                for bad in ({"since": "2026-03-02", "until": "2026-03-01"}, {"since": "0002-01-01"}, {"until": "9999-12-31"}, {"since": "abc"}):
                    self.assertEqual(vendor.http.get(path, params=bad).status_code, 422, bad)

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
