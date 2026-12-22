"""搬家、从备份找回，和附件放对象存储。"""
import asyncio
import os
import subprocess
import sys
import threading
import time
import unittest
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

import asyncpg

from .support import CHECKS, DB, Client, Fail, Shop, check, rows

from erp import config, storage  # noqa: E402
from erp.move import copy, move, restore  # noqa: E402

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 100


class Move(unittest.TestCase):
    def filled(self):
        s = Shop()
        s.p = s.product(opening=[{"warehouse": s.wh, "qty": "50", "price": "3"}])
        s.doc("sale", [(s.p, 2, 9)], party=s.walkin)
        s.file = s.call("POST", "/files", content=PNG)["id"]
        return s

    def docs(self, s, name):
        return rows("SELECT count(*) AS n FROM doc WHERE company = $1", s.id, db_name=name)[0]["n"]

    def test_reads_and_writes_follow_to_the_new_database(self):
        """搬完不用重启程序：读写都去新库，旧库那份不再变，别家不受影响。"""
        s, other = self.filled(), self.filled()
        before, old = s.get(f"/products/{s.p}"), self.docs(s, "biz0")
        asyncio.run(move(s.id, "biz1"))
        self.assertEqual(s.get(f"/products/{s.p}"), before)
        self.assertEqual(s.get(f"/files/{s.file}"), PNG)
        new = s.doc("sale", [(s.p, 1, 9)], party=s.walkin)
        self.assertGreater(new, 10 ** 12)
        self.assertEqual((self.docs(s, "biz0"), self.docs(s, "biz1")), (old, old + 1))
        self.assertTrue(rows("SELECT frozen FROM tenant WHERE id = $1", s.id)[0]["frozen"])
        Client().login(s.phone).get("/products")
        for name, sql in CHECKS.items():
            self.assertFalse(rows(sql, s.id, db_name="biz1"), name)
        other.doc("sale", [(other.p, 1, 9)], party=other.walkin)
        self.assertEqual(self.docs(other, "biz1"), 0)
        asyncio.run(move(s.id, "biz0"))         # 再搬回来，盖掉旧库里那份
        self.assertEqual(s.get(f"/docs/{new}")["id"], new)
        self.assertEqual(self.docs(s, "biz0"), old + 1)
        check(self, s.id)

    def test_roundtrip_keeps_accounting_and_notice_order(self):
        s = self.filled()
        c = s.party()
        s.put("/settings", dict(wallet_enabled=True))
        old = None
        for db in ("biz1", "biz0", "biz1"):
            asyncio.run(move(s.id, db))
            notice = s.post("/content", dict(kind="notice", title=db, body="月末盘点"))["id"]
            messages = s.get("/content")
            self.assertEqual((messages["unread"], messages["rows"][0]["id"]), (1, notice))
            s.post("/content/read")
            plan = s.post("/books/preview", dict(mode="keep"))
            s.put("/settings", dict(print_title=db))
            with self.assertRaisesRegex(Fail, "预览后"):
                s.post("/books/apply", dict(name=plan["name"], challenge=plan["challenge"]))
            s.post("/wallet", dict(party=c, key=uuid.uuid4().hex, amount=13, fund=s.funds["现金"]))
            if old:
                self.assertGreater(notice, old)
            old = notice
        self.assertEqual(float(s.get(f"/wallet/{c}")["balance"]), 39)
        for name, sql in CHECKS.items():
            self.assertFalse(rows(sql, s.id, db_name="biz1"), name)

    def test_selling_while_moving(self):
        """一边开单一边搬：报成功的单一张不少，一张不重。"""
        s, done, stop, wrong = self.filled(), [], threading.Event(), []

        def sell():
            c = Client().login(s.phone)
            while not stop.is_set():
                body = {"key": uuid.uuid4().hex, "type": "sale", "warehouse": s.wh, "party": s.walkin, "approve": True, "lines": [{"product": s.p, "qty": "0.01", "price": "1"}]}
                while True:
                    try:
                        done.append(c.post("/docs", body)["id"])
                        break
                    except Fail as e:
                        if e.status != 503:
                            wrong.append(str(e))
                            return
        crew = [threading.Thread(target=sell) for _ in range(4)]
        for t in crew:
            t.start()
        try:
            for to in ("biz1", "biz0", "biz1", "biz0", "biz1"):
                want, until = len(done) + 20, time.monotonic() + 20      # 每次都在单子开得正忙的时候搬
                while len(done) < want and not wrong and time.monotonic() < until:
                    time.sleep(0.01)
                asyncio.run(asyncio.wait_for(move(s.id, to), 30))
        finally:
            stop.set()
            for t in crew:
                t.join()
        self.assertFalse(wrong)
        self.assertGreaterEqual(len(done), 100)
        saved = [r["id"] for r in rows("SELECT id FROM doc WHERE company = $1 AND type = 'sale'", s.id, db_name="biz1")]
        self.assertEqual(len(saved), len(done) + 1)
        self.assertLessEqual(set(done), set(saved))

    def test_failed_move_changes_nothing(self):
        s = self.filled()
        with mock.patch("erp.move.copy", side_effect=RuntimeError("断了")), self.assertRaisesRegex(RuntimeError, "断了"):
            asyncio.run(move(s.id, "biz1"))
        s.doc("sale", [(s.p, 1, 9)], party=s.walkin)
        self.assertEqual(self.docs(s, "biz1"), 0)
        for to, why in (("biz0", "已经在"), ("biz9", "没有配置"), ("platform", "没有配置")):
            with self.assertRaisesRegex(RuntimeError, why):
                asyncio.run(move(s.id, to))

    def backup(self, s):
        async def backup():
            a, b = [await asyncpg.connect(DB.url("erp_owner", n)) for n in ("biz0", "biz1")]
            try:
                await copy(a, b, s.id)
            finally:
                await a.close()
                await b.close()
        asyncio.run(backup())

    def test_restore_one_company(self):
        """用 biz1 充当备份恢复出来的临时库：拷回来以后只有这一家回到从前。"""
        s, other = self.filled(), self.filled()

        self.backup(s)
        before, n = s.get(f"/products/{s.p}"), self.docs(s, "biz0")
        s.doc("sale", [(s.p, 5, 9)], party=s.walkin)
        s.put("/settings", {"name": "改坏了"})
        other.doc("sale", [(other.p, 1, 9)], party=other.walkin)
        kept = self.docs(other, "biz0")
        url, seen = DB.url("erp_owner", "biz1"), []
        self.assertIsNone(asyncio.run(restore(s.id, url, lambda x: seen.extend(x))))
        self.assertIn(("doc", n + 1, n), seen)
        self.assertIn(("tenant", 1, 1), seen)
        self.assertIn(("file", 1, 1), seen)
        self.assertEqual(self.docs(s, "biz0"), n + 1)
        self.assertGreater(asyncio.run(restore(s.id, url, lambda _: True)), 0)
        self.assertEqual((s.get(f"/products/{s.p}"), self.docs(s, "biz0")), (before, n))
        self.assertEqual(s.get("/me")["company"]["name"], "测试企业")       # tenant 表也要跟着回来
        self.assertEqual(self.docs(other, "biz0"), kept)
        self.assertEqual(s.get(f"/files/{s.file}"), PNG)
        check(self, other.id)
        with self.assertRaisesRegex(Fail, "账套已切换"):
            s.doc("sale", [(s.p, 1, 9)], party=s.walkin)
        s.http.headers["X-ERP-Book"] = str(s.get("/me")["company"]["generation"])
        s.doc("sale", [(s.p, 1, 9)], party=s.walkin)
        check(self, s.id)

    def test_restore_cli_can_rebuild_missing_tenant(self):
        # 用 biz0 模拟隔离备份，平台目录当前指向尚无该企业的 biz1。
        empty = self.filled()
        employee = empty.staff()
        rows("UPDATE company SET db = 'biz1', frozen = true WHERE id = $1", empty.id, db_name="platform")

        def run(answer):
            return subprocess.run([sys.executable, "-B", "-m", "erp", "restore", str(empty.id)],
                                  input=f"{answer}\n", text=True, capture_output=True, check=True, timeout=20,
                                  env=os.environ | {"ERP_RESTORE_URL": DB.url("erp_owner", "biz0")}).stdout

        self.assertIn("没有动任何数据", run(empty.id + 1))
        self.assertFalse(rows("SELECT id FROM tenant WHERE id = $1", empty.id, db_name="biz1"))
        self.assertIn("已恢复", run(empty.id))
        self.assertTrue(rows("SELECT frozen FROM company WHERE id = $1", empty.id, db_name="platform")[0]["frozen"])
        rows("UPDATE company SET frozen = false WHERE id = $1", empty.id, db_name="platform")
        self.assertEqual(empty.get("/me")["company"]["id"], empty.id)
        with self.assertRaises(Fail) as denied:
            employee.get("/products")
        self.assertEqual(denied.exception.status, 403)
        self.assertEqual(empty.get("/warehouses")["rows"][0]["id"], empty.wh)
        self.assertEqual(empty.get(f"/files/{empty.file}"), PNG)
        self.assertEqual(self.docs(empty, "biz1"), self.docs(empty, "biz0"))
        for name, sql in CHECKS.items():
            self.assertFalse(rows(sql, empty.id, db_name="biz1"), name)

    def test_restore_allows_disabling_staff_with_missing_store(self):
        s = self.filled()
        self.backup(s)
        store = s.post("/stores", dict(name="短期分店"))["id"]
        wh = s.post("/warehouses", dict(name="短期仓", store=store))["id"]
        staff = s.staff(store=store, scopes={"stores": [store], "customers": [s.party()]}, warehouses=[wh])
        asyncio.run(restore(s.id, DB.url("erp_owner", "biz1"), lambda _: True))
        s.http.headers["X-ERP-Book"] = str(s.get("/me")["company"]["generation"])
        data = next(r for r in s.get("/members")["rows"] if r["account"] == staff.account)
        self.assertEqual((data["store"], data["scopes"]["stores"], data["warehouses"]), (None, [store], [wh]))
        self.assertEqual(staff.get("/parties", kind="customer")["count"], 0)
        s.put(f"/members/{staff.account}", dict(data, active=False))
        with self.assertRaises(Fail):
            staff.get("/products")

    def test_restore_keeps_revocations_and_issued_numbers(self):
        s = self.filled()
        staff = s.staff()
        self.backup(s)
        s.put(f"/members/{staff.account}", {"name": "离职", "role": "sales", "active": False})
        added = s.staff()
        last = s.doc("sale", [(s.p, 1, 9)], party=s.walkin)
        issued = s.get(f"/docs/{last}")["no"]
        rows("UPDATE member SET phone = '13700000001' WHERE company = $1 AND account = $2", s.id, staff.account)      # 备份以后在运营后台换过号
        asyncio.run(restore(s.id, DB.url("erp_owner", "biz1"), lambda _: True))
        with self.assertRaises(Fail) as denied:
            staff.get("/products")
        self.assertEqual(denied.exception.status, 403)
        added.get("/products")
        self.assertEqual(rows("SELECT phone FROM member WHERE company = $1 AND account = $2", s.id, staff.account)[0]["phone"], "13700000001")
        s.http.headers["X-ERP-Book"] = str(s.get("/me")["company"]["generation"])
        new = s.doc("sale", [(s.p, 1, 9)], party=s.walkin)
        self.assertNotEqual(s.get(f"/docs/{new}")["no"], issued)
        check(self, s.id)

    def test_restore_rejects_wrong_sources_before_confirmation(self):
        s = self.filled()
        agree = mock.Mock(return_value=True)
        url = DB.url("erp_owner", "biz1")
        for source, reason in [(DB.url("erp_owner", "biz0"), "同一个库"), (url, "没有企业")]:
            with self.assertRaisesRegex(RuntimeError, reason):
                asyncio.run(restore(s.id, source, agree))
        self.backup(s)
        rows("INSERT INTO schema_version(name) VALUES ('test_future.sql')", db_name="biz1")
        try:
            with self.assertRaisesRegex(RuntimeError, "版本不同"):
                asyncio.run(restore(s.id, url, agree))
        finally:
            rows("DELETE FROM schema_version WHERE name = 'test_future.sql'", db_name="biz1")
        rows("UPDATE member SET account = -1 WHERE company = $1 AND role = 'owner'", s.id, db_name="biz1")
        with self.assertRaisesRegex(RuntimeError, "老板与平台不符"):
            asyncio.run(restore(s.id, url, agree))
        rows("UPDATE tenant SET frozen = true WHERE id = $1", s.id, db_name="biz1")
        with self.assertRaisesRegex(RuntimeError, "停用"):
            asyncio.run(restore(s.id, url, agree))
        agree.assert_not_called()
        check(self, s.id)

    def test_restore_locks_only_selected_company_during_preview(self):
        s, other = self.filled(), self.filled()
        self.backup(s)

        def cancel(_):
            # 另一个连接模拟正在进来的请求和搬库命令。
            self.assertFalse(rows("SELECT pg_try_advisory_xact_lock_shared($1) AS ok", s.id)[0]["ok"])
            self.assertFalse(rows("SELECT id FROM company WHERE id = $1 FOR UPDATE SKIP LOCKED", s.id, db_name="platform"))
            other.doc("sale", [(other.p, 1, 9)], party=other.walkin)
            return False

        self.assertIsNone(asyncio.run(restore(s.id, DB.url("erp_owner", "biz1"), cancel)))
        s.doc("sale", [(s.p, 1, 9)], party=s.walkin)
        check(self, other.id)

    def test_restore_rolls_back_on_copy_error(self):
        s = self.filled()
        self.backup(s)
        s.put("/settings", {"name": "保留现状"})
        rows("UPDATE stock SET qty = -1 WHERE company = $1", s.id, db_name="biz1")
        rows("ALTER TABLE stock ADD CONSTRAINT test_positive CHECK (company <> %d OR qty >= 0)" % s.id)
        try:
            with self.assertRaises(asyncpg.CheckViolationError):
                asyncio.run(restore(s.id, DB.url("erp_owner", "biz1"), lambda _: True))
        finally:
            rows("ALTER TABLE stock DROP CONSTRAINT test_positive")
        self.assertEqual(s.get("/me")["company"]["name"], "保留现状")
        check(self, s.id)

    def test_app_cannot_change_its_own_plan(self):
        """程序账号改不了停用标记；席位和到期日根本不在业务库里。"""
        s = self.filled()

        async def go():
            conn = await asyncpg.connect(DB.url("erp_app", "biz0"))
            try:
                with self.assertRaises(asyncpg.InsufficientPrivilegeError):
                    async with conn.transaction():
                        await conn.execute("SELECT set_config('app.company', $1, true)", str(s.id))
                        await conn.execute("UPDATE tenant SET frozen = false")
            finally:
                await conn.close()
        asyncio.run(go())
        self.assertFalse(rows("SELECT 1 FROM information_schema.columns WHERE table_name = 'tenant' AND column_name IN ('seats', 'expires')"))


class Bucket(BaseHTTPRequestHandler):
    """只会存和取的假对象存储，用来看程序有没有走对路。真的 OSS 要上线前另试。"""
    kept: dict[str, bytes] = {}

    def do_PUT(self):
        assert "Signature=" in self.headers["Authorization"]
        self.kept[self.path] = self.rfile.read(int(self.headers["Content-Length"]))
        self.reply(200)

    def do_GET(self):
        body = self.kept.get(self.path)
        self.reply(404 if body is None else 200, body or b"<Error><Code>NoSuchKey</Code></Error>")

    def reply(self, status, body=b""):
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass


class Storage(unittest.TestCase):
    def test_object_storage(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), Bucket)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        where = {"S3_BUCKET": "erp", "S3_ENDPOINT": f"http://127.0.0.1:{server.server_port}", "S3_REGION": "test", "S3_KEY": "k", "S3_SECRET": "s", "S3_STYLE": "path"}
        storage._s3.cache_clear()
        try:
            with mock.patch.multiple(config, **where):
                s, other = Shop(), Shop()
                ref = s.call("POST", "/files", content=PNG)["id"]
                self.assertEqual(s.get(f"/files/{ref}"), PNG)
                self.assertEqual(list(Bucket.kept.values()), [PNG])
                self.assertFalse((config.FILES_DIR / str(s.id)).exists())
                with self.assertRaises(Fail) as e:
                    other.get(f"/files/{ref}")
                self.assertEqual(e.exception.status, 404)
                Bucket.kept.clear()
                with self.assertRaises(Fail) as e:
                    s.get(f"/files/{ref}")
                self.assertEqual(e.exception.status, 404)
                server.shutdown()
                server.server_close()
                with self.assertRaises(Fail) as e:
                    s.call("POST", "/files", content=PNG)
                self.assertEqual(e.exception.status, 503)
                self.assertEqual(rows("SELECT count(*) AS n FROM file WHERE company = $1", s.id)[0]["n"], 1)
        finally:
            storage._s3.cache_clear()

    def test_never_overwrites(self):
        """数据库退回以前，发号器会重新发同一个编号；新图片不能盖掉旧的。"""
        s = Shop()
        names = {rows("SELECT name FROM file WHERE company = $1 AND id = $2", s.id, s.call("POST", "/files", content=PNG)["id"])[0]["name"] for _ in range(3)}
        self.assertEqual(len(names), 3)
        self.assertEqual({p.name for p in (config.FILES_DIR / str(s.id)).iterdir()}, names)


if __name__ == "__main__":
    unittest.main()
