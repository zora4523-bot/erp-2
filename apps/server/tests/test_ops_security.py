"""运营后台 Stage 2 安全测试：TOTP、独立会话、四角色权限矩阵、进程隔离、防重放与防爆破隔离。"""
import asyncio
import base64
import hashlib
import os
import re
import secrets
import subprocess
import sys
import time
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import asyncpg
import httpx
from fastapi.routing import APIRoute

from .support import Client, Fail, OPS_APP, OPS_PORT, OpsClient, PORT, Shop, make_ops_staff, rows

from erp import config, ops_auth
from erp.main import app as customer_app
from erp.main import create_app
from erp.ops_governance import ACTION_PERMS


def _unique_phone() -> str:
    return f"137{uuid.uuid4().int % 100000000:08d}"


def _iter_api_routes(routes):
    for r in routes:
        if isinstance(r, APIRoute):
            yield r
        elif hasattr(r, "original_router") and hasattr(r.original_router, "routes"):
            yield from _iter_api_routes(r.original_router.routes)
        elif hasattr(r, "router") and hasattr(r.router, "routes"):
            yield from _iter_api_routes(r.router.routes)
        elif hasattr(r, "routes"):
            yield from _iter_api_routes(r.routes)


def _route_ops_perm(route: APIRoute) -> str | None:
    for dep in route.dependant.dependencies:
        if hasattr(dep.call, "_ops_perm"):
            return dep.call._ops_perm
    return None


class OpsSecurityTest(unittest.TestCase):
    def test_01_rfc6238_totp_sha1_vectors(self):
        # RFC 6238 Appendix B: SHA-1 secret "12345678901234567890" (20 bytes)
        secret = b"12345678901234567890"
        vectors = [
            (59, "94287082"),
            (1111111109, "07081804"),
            (1111111111, "14050471"),
            (1234567890, "89005924"),
            (2000000000, "69279037"),
            (20000000000, "65353130"),
        ]
        for ts, want in vectors:
            got8 = ops_auth.totp_code(secret, timestamp=ts, digits=8)
            self.assertEqual(got8, want, f"ts={ts}")
            got6 = ops_auth.totp_code(secret, timestamp=ts, digits=6)
            self.assertEqual(got6, want[-6:], f"ts={ts} 6-digit")
            self.assertEqual(ops_auth.verify_totp_step(secret, got6, timestamp=ts), ts // 30)

        # Window ±1 accepted, ±2 rejected
        base_ts = 1700000010
        self.assertIsNotNone(ops_auth.verify_totp_step(secret, ops_auth.totp_code(secret, base_ts - 30), timestamp=base_ts))
        self.assertIsNotNone(ops_auth.verify_totp_step(secret, ops_auth.totp_code(secret, base_ts + 30), timestamp=base_ts))
        self.assertIsNone(ops_auth.verify_totp_step(secret, ops_auth.totp_code(secret, base_ts - 90), timestamp=base_ts))
        self.assertIsNone(ops_auth.verify_totp_step(secret, ops_auth.totp_code(secret, base_ts + 90), timestamp=base_ts))

        # otpauth URI format
        uri = ops_auth.otpauth_uri(secret, "13900000001")
        self.assertTrue(uri.startswith("otpauth://totp/"))
        self.assertIn("secret=", uri)
        self.assertIn("algorithm=SHA1", uri)

    def test_02_ops_key_validation_and_process_isolation(self):
        saved = config.OPS_KEY
        try:
            config.OPS_KEY = ""
            with self.assertRaises(ValueError):
                create_app("ops")
            config.OPS_KEY = "too-short"
            with self.assertRaises(ValueError):
                create_app("ops")
            config.OPS_KEY = "00" * 16  # 16 bytes hex
            with self.assertRaises(ValueError):
                create_app("ops")
            config.OPS_KEY = "00" * 32  # 32 bytes hex
            self.assertIsNotNone(create_app("ops"))
        finally:
            config.OPS_KEY = saved

        # app 进程绝不暴露 /api/vendor/* 或 /api/ops/*
        for path in ("/vendor/companies", "/vendor/audit", "/vendor/config", "/ops/login", "/ops/me", "/ops/logout"):
            r = httpx.get(f"http://127.0.0.1:{PORT}/api{path}")
            self.assertEqual(r.status_code, 404, f"app exposed {path}: {r.status_code}")

        # ops 进程绝不暴露客户业务接口
        for path in ("/login", "/signup", "/me", "/products", "/docs", "/app/check", "/public/info"):
            r = httpx.get(f"http://127.0.0.1:{OPS_PORT}/api{path}")
            self.assertEqual(r.status_code, 404, f"ops exposed {path}: {r.status_code}")

        # Route snapshots: confirm zero overlap except /api/health
        app_paths = {p for p in customer_app.openapi()["paths"].keys()}
        ops_paths = {p for p in OPS_APP.openapi()["paths"].keys()}
        self.assertEqual(app_paths & ops_paths, {"/api/health"})
        self.assertFalse(any(p.startswith("/api/vendor/") or p.startswith("/api/ops/") for p in app_paths))
        self.assertTrue(all(p.startswith("/api/vendor/") or p.startswith("/api/ops/") or p == "/api/health" for p in ops_paths))

    def test_03_every_vendor_route_declares_permission(self):
        vendor_routes = [
            r for r in _iter_api_routes(OPS_APP.routes)
            if r.path.startswith("/api/vendor/")
        ]
        self.assertGreaterEqual(len(vendor_routes), 15)
        for r in vendor_routes:
            perm = _route_ops_perm(r)
            if r.path == "/api/vendor/companies/{ref}/action":
                # Dynamic per-action check verified separately via ACTION_PERMS
                self.assertEqual(set(ACTION_PERMS.keys()), {"note", "renew", "seats", "plan", "sub_kind", "purpose", "freeze", "unfreeze", "adjust"})
                continue
            self.assertIsNotNone(perm, f"Missing permission declaration on {sorted(r.methods)} {r.path}")
            self.assertIn(perm, ops_auth.PERMISSIONS, f"Unknown permission {perm} on {r.path}")

    def test_04_session_and_bearer_isolation(self):
        cust = Shop("客户隔离")
        admin = make_ops_staff(role="admin")

        # 客户 cookie 打运营接口 -> 401
        c1 = OpsClient()
        c1.http.cookies.update(cust.http.cookies)
        self.assertEqual(c1.http.get("/ops/me").status_code, 401)
        self.assertEqual(c1.http.get("/vendor/companies").status_code, 401)
        c1.http.close()

        # 运营 cookie 打客户接口 -> 401
        c2 = Client()
        c2.http.cookies.update(admin.http.cookies)
        self.assertEqual(c2.http.get("/me").status_code, 401)
        self.assertEqual(c2.http.get("/products").status_code, 401)
        c2.http.close()

        # Authorization: Bearer 打运营接口 -> 401（即使传入合法运营 token）
        token = admin.http.cookies.get(ops_auth.cookie_name())
        self.assertTrue(token)
        r = httpx.get(f"http://127.0.0.1:{OPS_PORT}/api/ops/me", headers={"Authorization": f"Bearer {token}"})
        self.assertEqual(r.status_code, 401)

        # 登录响应体绝不含 token
        nonce = secrets.token_urlsafe(24)
        phone = _unique_phone()
        from erp.auth import make_password

        async def _seed():
            pw = await make_password("StrongPass1!")
            conn = await asyncpg.connect(config.DB_OWNER_URLS["platform"])
            try:
                aid = await conn.fetchval(
                    "INSERT INTO account(phone, name, password, vendor) VALUES ($1, '检查员', $2, true) RETURNING id",
                    phone, pw,
                )
                await conn.execute(
                    "INSERT INTO staff(account, role, active, totp_nonce, totp_step) VALUES ($1, 'support', true, $2, 0)",
                    aid, nonce,
                )
                return aid
            finally:
                await conn.close()

        aid = asyncio.run(_seed())
        c3 = OpsClient()
        secret = ops_auth.totp_secret(config.ops_key_bytes(), aid, nonce)
        resp = c3.http.post("/ops/login", json={"phone": phone, "password": "StrongPass1!", "code": ops_auth.totp_code(secret)})
        self.assertEqual(resp.status_code, 200, resp.text)
        body = resp.json()
        self.assertNotIn("token", body)
        self.assertEqual(body["role"], "support")
        self.assertEqual(body["permissions"], ops_auth.permissions_for("support"))
        c3.http.close()

    def test_05_all_four_roles_matrix_across_all_vendor_routes(self):
        target_shop = Shop("权限矩阵目标企业")
        staff = {role: make_ops_staff(role=role, name=f"角色-{role}") for role in ops_auth.STAFF_ROLES}

        # (method, path, body, required_perm)
        cases = [
            ("GET", "/vendor/companies", None, "company.read"),
            ("GET", f"/vendor/companies/{target_shop.id}", None, "company.read"),
            ("GET", f"/vendor/companies/{target_shop.id}/ledger", None, "company.read"),
            ("GET", "/vendor/overview", None, "company.read"),
            ("POST", "/vendor/companies", {"phone": "invalid", "password": "x", "owner": "", "name": "", "seats": 0, "expires": "2099-01-01"}, "company.create"),
            ("GET", "/vendor/accounts", None, "account.manage"),
            ("GET", f"/vendor/accounts/{target_shop.account}", None, "account.manage"),
            ("POST", f"/vendor/accounts/{target_shop.account}/name", {"name": ""}, "account.manage"),
            ("POST", f"/vendor/accounts/{target_shop.account}/unlock", {"reason": "test"}, "account.manage"),
            ("POST", f"/vendor/accounts/{target_shop.account}/revoke", {"reason": ""}, "account.manage"),
            ("POST", "/vendor/password", {"phone": "invalid", "password": "x", "reason": ""}, "account.manage"),
            ("POST", f"/vendor/accounts/{target_shop.account}/disable", {"disabled": True, "reason": ""}, "account.disable"),
            ("POST", f"/vendor/accounts/{target_shop.account}/phone", {"phone": "x", "reason": ""}, "account.disable"),
            ("POST", f"/vendor/companies/{target_shop.id}/open", None, "company.create"),
            ("GET", "/vendor/bundles", None, "bundle.manage"),
            ("POST", "/vendor/bundles", b"not-a-zip", "bundle.manage"),
            ("PUT", "/vendor/bundles/9.9.9", {"state": "draft"}, "bundle.manage"),
            ("GET", "/vendor/config", None, "config.manage"),
            ("PUT", "/vendor/config/app_name", {"value": "x", "version": 999}, "config.manage"),
            ("GET", "/vendor/config/app_name/history", None, "config.manage"),
            ("GET", "/vendor/audit", None, "audit.read"),
            ("GET", "/vendor/ledger", None, "company.billing"),
            ("GET", "/vendor/ledger/export", None, "company.billing"),
        ]
        for action, perm in ACTION_PERMS.items():
            cases.append(("POST", f"/vendor/companies/{target_shop.id}/action", {"action": action, "version": 999}, perm))

        for role, client in staff.items():
            for method, path, body, req_perm in cases:
                if path == "/vendor/bundles" and method == "POST":
                    r = client.http.request(method, path, content=body, headers={"Content-Type": "application/zip"})
                elif body is None:
                    r = client.http.request(method, path)
                else:
                    r = client.http.request(method, path, json=body)
                allowed = ops_auth.has_permission(role, req_perm)
                if allowed:
                    self.assertNotEqual(r.status_code, 403, f"role={role} should be allowed {method} {path} ({req_perm}), got 403")
                else:
                    self.assertEqual(r.status_code, 403, f"role={role} should be forbidden {method} {path} ({req_perm}), got {r.status_code} {r.text}")

    def test_06_totp_replay_and_concurrent_login(self):
        phone = _unique_phone()
        nonce = secrets.token_urlsafe(24)
        from erp.auth import make_password

        async def _seed():
            pw = await make_password("ReplayPass1!")
            conn = await asyncpg.connect(config.DB_OWNER_URLS["platform"])
            try:
                aid = await conn.fetchval(
                    "INSERT INTO account(phone, name, password, vendor) VALUES ($1, '防重放', $2, true) RETURNING id",
                    phone, pw,
                )
                await conn.execute(
                    "INSERT INTO staff(account, role, active, totp_nonce, totp_step) VALUES ($1, 'admin', true, $2, 0)",
                    aid, nonce,
                )
                return aid
            finally:
                await conn.close()

        aid = asyncio.run(_seed())
        secret = ops_auth.totp_secret(config.ops_key_bytes(), aid, nonce)
        now_code = ops_auth.totp_code(secret)

        # 并发提交同一个动态码：只能成功 1 次
        def _attempt(_):
            c = OpsClient()
            try:
                return c.http.post("/ops/login", json={"phone": phone, "password": "ReplayPass1!", "code": now_code}).status_code
            finally:
                c.http.close()

        with ThreadPoolExecutor(max_workers=4) as pool:
            statuses = sorted(pool.map(_attempt, range(4)))
        self.assertEqual(statuses, [200, 401, 401, 401], statuses)

        # 过期动态码（2 分钟前）-> 401
        old_code = ops_auth.totp_code(secret, timestamp=int(time.time()) - 120)
        c = OpsClient()
        self.assertEqual(c.http.post("/ops/login", json={"phone": phone, "password": "ReplayPass1!", "code": old_code}).status_code, 401)
        c.http.close()

    def test_07_generic_error_and_lockout_prefix_isolation(self):
        # 正确密码 + 错误动态码 -> 统一错误提示，且累计 5 次只锁 ops: 前缀，不影响客户主站登录
        shop = Shop("锁定隔离")
        nonce = secrets.token_urlsafe(24)
        rows(
            "INSERT INTO staff(account, role, active, totp_nonce, totp_step) VALUES ($1, 'support', true, $2, 0)",
            shop.account, nonce, db_name="platform",
        )
        c = OpsClient()
        for _ in range(5):
            r = c.http.post("/ops/login", json={"phone": shop.phone, "password": "test1234", "code": "000000"})
            self.assertEqual(r.status_code, 401)
            self.assertEqual(r.json()["error"], ops_auth.GENERIC_LOGIN_ERROR)
        # 第 6 次触发 429
        self.assertEqual(c.http.post("/ops/login", json={"phone": shop.phone, "password": "test1234", "code": "000000"}).status_code, 429)
        c.http.close()

        # 客户主站仍可正常登录！
        cust = Client().login(shop.phone, "test1234")
        self.assertEqual(cust.get("/me")["account"]["id"], shop.account)

    def test_08_staff_disable_immediately_invalidates_session(self):
        s = make_ops_staff(role="admin")
        self.assertEqual(s.get("/ops/me")["role"], "admin")
        rows("UPDATE staff SET active = false WHERE account = $1", s.account, db_name="platform")
        with self.assertRaises(Fail) as e:
            s.get("/ops/me")
        self.assertEqual(e.exception.status, 401)

    def test_09_erp_app_cannot_escalate_staff_table(self):
        async def _check():
            conn = await asyncpg.connect(config.DB_URLS["platform"])
            try:
                for sql in (
                    "INSERT INTO staff(account, role, active, totp_nonce) VALUES (1, 'admin', true, 'x')",
                    "UPDATE staff SET role = 'admin'",
                    "UPDATE staff SET active = true",
                    "UPDATE staff SET totp_nonce = 'evil'",
                    "DELETE FROM staff",
                ):
                    with self.assertRaises(asyncpg.InsufficientPrivilegeError, msg=sql):
                        await conn.execute(sql)
            finally:
                await conn.close()

        asyncio.run(_check())

    def test_10_cannot_modify_staff_or_vendor_accounts_via_ops_api(self):
        admin = make_ops_staff(role="admin")
        victim = make_ops_staff(role="support")
        for method, path, body in (
            ("POST", f"/vendor/accounts/{victim.account}/name", {"name": "改名", "reason": "test"}),
            ("POST", f"/vendor/accounts/{victim.account}/revoke", {"reason": "test"}),
            ("POST", f"/vendor/accounts/{victim.account}/unlock", {"reason": "test"}),
            ("POST", "/vendor/password", {"phone": victim.phone, "password": "newPassword1", "reason": "test"}),
        ):
            r = admin.http.request(method, path, json=body)
            self.assertEqual(r.status_code, 403, f"{method} {path} -> {r.status_code} {r.text}")

    def test_11_replay_burst_does_not_exhaust_pool(self):
        """并发数超过连接池上限时，重放同一动态码也不能把后台卡死。"""
        s = make_ops_staff(role="support")
        rows("UPDATE staff SET totp_step = 0 WHERE account = $1", s.account, db_name="platform")
        code = ops_auth.totp_code(ops_auth.totp_secret(config.ops_key_bytes(), s.account, s.totp_nonce))

        def _attempt(_):
            return httpx.post(
                f"http://127.0.0.1:{OPS_PORT}/api/ops/login", headers={"X-ERP": "1"}, timeout=15,
                json={"phone": s.phone, "password": s.password, "code": code},
            ).status_code

        burst = int(os.environ["DB_POOL_MAX"]) * 2
        with ThreadPoolExecutor(max_workers=burst) as pool:
            statuses = list(pool.map(_attempt, range(burst)))
        self.assertEqual(statuses.count(200), 1, statuses)
        self.assertLessEqual(set(statuses), {200, 401, 429}, statuses)
        self.assertEqual(httpx.get(f"http://127.0.0.1:{OPS_PORT}/api/health", timeout=5).status_code, 200)

    def test_12_staff_commands_run_for_real(self):
        """按部署手册走真实命令：开通、登录、重置动态码、停用，每一步都要落库并留审计。"""
        phone, password = _unique_phone(), secrets.token_urlsafe(12)

        # 号码填错时当场拒绝，不建出永远登不进去的账号
        for bad in (["1390", "坏号"], ["139 0000 0002", "坏号"], [phone, "  "]):
            r = subprocess.run([sys.executable, "-B", "-m", "erp", "vendor", *bad, "admin"], cwd=Path(__file__).resolve().parents[1],
                               env=os.environ | {"ERP_NEW_PASSWORD": password}, capture_output=True, text=True, timeout=30)
            self.assertEqual((r.returncode, r.stdout), (1, ""), bad)
            self.assertEqual(rows("SELECT count(*) AS n FROM account WHERE phone = $1", bad[0], db_name="platform")[0]["n"], 0)

        def _run(*args):
            r = subprocess.run(
                [sys.executable, "-B", "-m", "erp", *args], cwd=Path(__file__).resolve().parents[1],
                env=os.environ | {"ERP_NEW_PASSWORD": password}, capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(r.returncode, 0, r.stderr[-600:])
            self.assertNotIn(password, r.stdout)
            return r.stdout

        def _secret(out):
            b32 = re.search(r"[?&]secret=([A-Z2-7]+)", out)[1]
            return base64.b32decode(b32 + "=" * (-len(b32) % 8))

        def _login(secret):
            c = OpsClient()
            return c, c.http.post("/ops/login", json={"phone": phone, "password": password, "code": ops_auth.totp_code(secret)}).status_code

        first = _secret(_run("vendor", phone, "首个管理员", "admin"))
        c, status = _login(first)
        self.assertEqual(status, 200)
        self.assertEqual(c.get("/ops/me")["role"], "admin")

        # 重复执行会改密码和角色，不更换动态码密钥；用旧密码登录的会话立刻退出
        password = secrets.token_urlsafe(12)
        self.assertNotIn("otpauth://", _run("vendor", phone, "首个管理员", "support"))
        self.assertEqual(c.http.get("/ops/me").status_code, 401)
        rows("UPDATE staff SET totp_step = 0 WHERE totp_nonce <> '' AND account = (SELECT id FROM account WHERE phone = $1)", phone, db_name="platform")
        c, status = _login(first)
        self.assertEqual(status, 200)
        self.assertEqual(c.get("/ops/me")["role"], "support")

        second = _secret(_run("vendor-reset-totp", phone, "换手机"))
        self.assertNotEqual(first, second)
        self.assertEqual(c.http.get("/ops/me").status_code, 401)
        self.assertEqual(_login(first)[1], 401)
        c, status = _login(second)
        self.assertEqual(status, 200)

        _run("vendor-disable", phone, "离职")
        self.assertEqual(c.http.get("/ops/me").status_code, 401)

        logs = rows(
            "SELECT v.action, v.reason, jsonb_typeof(v.after_data) AS kind FROM vendor_audit v JOIN account a ON a.id = v.target_account WHERE a.phone = $1 ORDER BY v.id",
            phone, db_name="platform",
        )
        self.assertEqual([r["action"] for r in logs], [
            "staff.upsert", "staff.login", "staff.upsert", "staff.login",
            "staff.reset_totp", "staff.login_failed", "staff.login", "staff.disable",
        ])
        self.assertEqual({r["kind"] for r in logs}, {"object"})
        self.assertEqual(logs[-1]["reason"], "离职")

    def test_13_every_login_outcome_is_audited(self):
        """成功和每一种失败都查得到，对外还是同一句话；审计里没有密码、动态码和完整手机号。"""
        s, off = make_ops_staff(role="support"), make_ops_staff(role="support")
        rows("UPDATE staff SET totp_step = 0 WHERE account = $1", s.account, db_name="platform")
        rows("UPDATE staff SET active = false WHERE account = $1", off.account, db_name="platform")
        rows("DELETE FROM login_guard WHERE who LIKE 'ops:i:%'", db_name="platform")      # 前面的用例会把本机 IP 的失败次数用满
        code = ops_auth.totp_code(ops_auth.totp_secret(config.ops_key_bytes(), s.account, s.totp_nonce))
        ghost, start = _unique_phone(), rows("SELECT coalesce(max(id), 0) AS n FROM vendor_audit", db_name="platform")[0]["n"]

        def _login(phone, password, code):
            r = httpx.post(
                f"http://127.0.0.1:{OPS_PORT}/api/ops/login", headers={"X-ERP": "1"}, timeout=15,
                json={"phone": phone, "password": password, "code": code},
            )
            return r.status_code, r.text

        failed = [
            _login(ghost, "wrong-password", code),
            _login(s.phone, "wrong-password", code),
            _login(off.phone, off.password, code),
            _login(s.phone, s.password, "abcdef"),
        ]
        self.assertEqual(_login(s.phone, s.password, code)[0], 200)
        failed.append(_login(s.phone, s.password, code))
        self.assertEqual({f[0] for f in failed}, {401})
        self.assertEqual(len(set(failed)), 1, failed)

        logs = rows("SELECT actor, action, target_account, reason, after_data::text AS data FROM vendor_audit WHERE id > $1 AND action LIKE 'staff.login%' ORDER BY id", start, db_name="platform")
        self.assertEqual([(r["action"], r["actor"], r["target_account"], r["reason"]) for r in logs], [
            ("staff.login_failed", None, None, "手机号或密码不对"),
            ("staff.login_failed", None, s.account, "手机号或密码不对"),
            ("staff.login_failed", None, off.account, "不是运营账号或已停用"),
            ("staff.login_failed", None, s.account, "动态码不对"),
            ("staff.login", s.account, s.account, ""),
            ("staff.login_failed", None, s.account, "动态码已用过，或账号刚被修改"),
        ])
        text = "".join(r["data"] for r in logs)
        self.assertIn("127.0.0.1", logs[0]["data"])
        for secret in (ghost, s.phone, off.phone, s.password, off.password, "wrong-password", code):
            self.assertNotIn(secret, text)

    def test_14_offboard_staff_from_console(self):
        """员工离职：管理员在后台停用后，后台和客户主站都进不去。后台不能解封员工账号，要用命令重新开通。"""
        admin, gone, support = make_ops_staff(role="admin"), make_ops_staff(role="support"), make_ops_staff(role="support")
        main = Client().login(gone.phone, gone.password)
        path = f"/vendor/accounts/{gone.account}/disable"
        self.assertEqual(support.http.post(path, json={"disabled": True, "reason": "越权"}).status_code, 403)
        self.assertEqual(gone.http.get("/ops/me").status_code, 200)

        self.assertEqual(admin.http.post(path, json={"disabled": True, "reason": "离职"}).status_code, 200)
        self.assertEqual(gone.http.get("/ops/me").status_code, 401)
        with self.assertRaises(Fail) as out:
            main.get("/me")
        self.assertEqual(out.exception.status, 401)

        def _logins():
            rows("UPDATE staff SET totp_step = 0 WHERE account = $1", gone.account, db_name="platform")
            rows("DELETE FROM login_guard", db_name="platform")
            code = ops_auth.totp_code(ops_auth.totp_secret(config.ops_key_bytes(), gone.account, gone.totp_nonce))
            c = OpsClient()
            ops = c.http.post("/ops/login", json={"phone": gone.phone, "password": gone.password, "code": code}).status_code
            try:
                Client().login(gone.phone, gone.password)
                return ops, 200
            except Fail as e:
                return ops, e.status

        ops, shop = _logins()
        self.assertEqual(ops, 401)
        self.assertNotEqual(shop, 200)
        self.assertEqual(admin.http.post(path, json={"disabled": False, "reason": "停错了"}).status_code, 403)
        self.assertEqual(_logins()[0], 401)

        r = subprocess.run(
            [sys.executable, "-B", "-m", "erp", "vendor", gone.phone, "返聘", "finance"], cwd=Path(__file__).resolve().parents[1],
            env=os.environ | {"ERP_NEW_PASSWORD": gone.password}, capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(r.returncode, 0, r.stderr[-600:])
        self.assertEqual(_logins(), (200, 200))

        logs = rows(
            """SELECT action, actor, reason, (before_data->>'disabled')::bool AS was, (after_data->>'disabled')::bool AS now
               FROM vendor_audit WHERE target_account = $1 AND action IN ('account.disable', 'account.enable', 'staff.upsert') ORDER BY id""",
            gone.account, db_name="platform",
        )
        self.assertEqual([tuple(r) for r in logs], [
            ("account.disable", admin.account, "离职", False, True),
            ("staff.upsert", None, "cli vendor", True, False),
        ])


if __name__ == "__main__":
    unittest.main()
