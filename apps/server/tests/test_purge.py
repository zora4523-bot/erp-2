"""注销企业和个人账号：该清的一行不剩，别家一点不动，断在中间能接着做。"""
import asyncio
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, unquote, urlsplit
from xml.sax.saxutils import escape

import asyncpg

from .support import DB, Client, Fail, Shop, check, make_ops_staff, rows

from erp import config, db, storage  # noqa: E402
from erp import purge as close  # noqa: E402
from erp.move import count, move, tables_of  # noqa: E402
from erp.rules import Stop  # noqa: E402

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 100
YES = lambda _: True  # noqa: E731


def command(*args, say=None, **env):
    """真的开一个命令行进程，看到提示再输入，和人操作时一样。"""
    p = subprocess.Popen([sys.executable, "-B", "-m", "erp", *map(str, args)], cwd=Path(__file__).parents[1], env=os.environ | env,
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    out, err = p.communicate(None if say is None else say + "\n", timeout=60)
    return p.returncode, out, err


async def platform():
    conn = await asyncpg.connect(DB.url("erp_owner", "platform"))
    await db._prepare(conn)
    return conn


def run(fn, *args):
    async def go():
        plat = await platform()
        try:
            return await fn(plat, *args)
        finally:
            await plat.close()
    return asyncio.run(go())


def left(company: int, name="biz0") -> int:
    async def go():
        conn = await asyncpg.connect(DB.url("erp_owner", name))
        try:
            return sum((await count(conn, company, await tables_of(conn))).values())
        finally:
            await conn.close()
    return asyncio.run(go())


def audit(company: int) -> list:
    return rows("SELECT action, after_data, reason FROM vendor_audit WHERE target_company = $1 AND actor IS NULL ORDER BY id", company, db_name="platform")


class Purge(unittest.TestCase):
    def filled(self, name="要走的企业"):
        s = Shop(name)
        s.customer = s.party(name="甲客户", phone="0571-88886666")
        s.goods = s.product(opening=[{"warehouse": s.wh, "qty": "50", "price": "3"}])
        s.bill = s.doc("sale", [(s.goods, 2, 9)], party=s.customer, paid=5)
        s.picture = s.call("POST", "/files", content=PNG)["id"]
        return s

    def freeze(self, s):
        rows("UPDATE company SET frozen = true WHERE id = $1", s.id, db_name="platform")

    def test_nothing_of_the_company_remains(self):
        """两家共用一个库、一名员工。一家注销后数据、图片、登录账号都没了，另一家照常做生意。"""
        gone, stay = self.filled("走的那家"), self.filled("留下那家")
        own = gone.staff("sales")
        shared = gone.staff("keeper")
        code = stay.post("/members", {"phone": shared.phone, "name": "两边上班", "role": "keeper"})["code"]
        shared.post("/join", {"company": stay.id, "code": code, "password": "changed1234"})
        device = gone.post("/devices", {"name": "老板的手机"})
        before = left(stay.id)
        rows("UPDATE company SET note = '联系人王女士 13900001111' WHERE id = $1", gone.id, db_name="platform")
        self.freeze(gone)

        code, out, err = command("purge", gone.id, "客户 12 月 20 日书面申请", say="走的那")
        self.assertEqual((code, left(gone.id) > 0), (0, True), err)
        self.assertIn("没有动任何数据", out)
        self.assertIn("从来没有导出过", out)

        code, out, err = command("purge", gone.id, "客户 12 月 20 日书面申请", say="走的那家")
        self.assertEqual(code, 0, out + err)
        self.assertEqual(left(gone.id), 0)
        self.assertFalse((config.FILES_DIR / str(gone.id)).exists())
        at = rows("SELECT name, state, frozen, note FROM company WHERE id = $1", gone.id, db_name="platform")[0]
        self.assertEqual(tuple(at), ("走的那家", "closed", True, ""))
        for table in ("membership", "session", "qr_login"):
            self.assertEqual(rows(f"SELECT count(*) AS n FROM {table} WHERE company = $1", gone.id, db_name="platform")[0]["n"], 0, table)

        # 只属于这家的人：手机号、姓名都不在了，旧密码和快捷登录都进不来，手机号可以重新注册
        for who in (gone, own):
            a = rows("SELECT phone, name, disabled FROM account WHERE id = $1", who.account, db_name="platform")[0]
            self.assertEqual(tuple(a), (f"已注销-{who.account}", "已注销", True))
            with self.assertRaises(Fail) as e:
                Client().login(who.phone)
            self.assertEqual((e.exception.status, "不对" in e.exception.body["error"]), (401, True))
            with self.assertRaises(Fail) as e:
                who.get("/me")
            self.assertEqual(e.exception.status, 401)
        with self.assertRaises(Fail) as e:
            Client().post("/login/device", device)
        self.assertEqual(e.exception.status, 401)
        self.assertEqual(rows("SELECT count(*) AS n FROM device WHERE account = $1", gone.account, db_name="platform")[0]["n"], 0)
        again = Client()
        again.post("/signup", {"phone": gone.phone, "password": "test1234", "name": "老板", "company": "重新来过"})
        self.assertNotEqual(again.get("/me")["account"]["id"], gone.account)

        # 两边上班的人还能进另一家，另一家的数据、图片和账目都没动
        both = Client().login(shared.phone, "changed1234")
        self.assertEqual([c["id"] for c in both.get("/me")["companies"]], [stay.id])
        self.assertEqual(left(stay.id), before)
        self.assertEqual(stay.get(f"/files/{stay.picture}"), PNG)
        stay.doc("sale", [(stay.goods, 1, 9)], party=stay.customer)
        check(self, stay.id)

        # 平台库留下台账和审计：谁在什么时候按什么原因清掉了多少
        first, last = audit(gone.id)
        self.assertEqual((first["action"], last["action"], first["reason"]), ("company.close", "company.purge", "客户 12 月 20 日书面申请"))
        self.assertEqual(json.loads(first["after_data"])["accounts"], 2)
        done = json.loads(last["after_data"])
        self.assertEqual((done["files"], done["rows"] > 20), (1, True))

    def test_refuses_what_is_not_ready(self):
        """没暂停的、编号不对的、没写原因的都不动。"""
        s = self.filled()
        for args, want in (((s.id, "原因"), "先在运营后台暂停"), ((1, "原因"), "没有编号是 1 的企业"), ((s.id, " "), "请写明原因")):
            code, _, err = command("purge", *args, say="要走的企业")
            self.assertEqual((code, want in err), (1, True), err)
        s.get("/me")
        self.assertGreater(left(s.id), 0)
        self.assertEqual(audit(s.id), [])

    def test_a_copy_left_by_moving_is_cleared_too(self):
        s = self.filled()
        asyncio.run(move(s.id, "biz1"))
        self.assertTrue(left(s.id) and left(s.id, "biz1"))
        self.freeze(s)
        run(close.purge, s.id, "注销", YES)
        self.assertEqual((left(s.id), left(s.id, "biz1")), (0, 0))

    def test_an_unreachable_database_stops_it_early(self):
        """连不全业务库就清不干净，要在动手以前发现。"""
        s = self.filled()
        asyncio.run(move(s.id, "biz1"))
        self.freeze(s)
        urls = {k: v for k, v in config.DB_OWNER_URLS.items() if k != "biz1"}
        with mock.patch.object(config, "DB_OWNER_URLS", urls), self.assertRaisesRegex(RuntimeError, "没有配置业务库 biz1"):
            run(close.purge, s.id, "注销", YES)
        self.assertGreater(left(s.id, "biz1"), 0)
        self.assertEqual(rows("SELECT state FROM company WHERE id = $1", s.id, db_name="platform")[0]["state"], "active")

    def test_interrupted_then_finished(self):
        """删图片时断了：企业已经关掉，不能恢复使用；再跑一次接着清，跑第三次没有东西可清。"""
        s, vendor = self.filled(), make_ops_staff("admin")
        self.freeze(s)
        with mock.patch.object(storage, "wipe", side_effect=OSError("网络断了")), self.assertRaisesRegex(OSError, "网络断了"):
            run(close.purge, s.id, "注销", YES)
        self.assertTrue((config.FILES_DIR / str(s.id)).exists())
        with self.assertRaises(Fail) as e:
            vendor.post(f"/vendor/companies/{s.id}/action", {"action": "unfreeze", "version": 2, "reason": "客户反悔"})
        self.assertEqual((e.exception.status, "已经注销" in e.exception.body["error"]), (409, True))
        self.assertEqual([a["action"] for a in audit(s.id)], ["company.close"])
        code, out, err = command("purge", s.id, "注销", say="要走的企业")
        self.assertEqual(code, 0, err)
        self.assertFalse((config.FILES_DIR / str(s.id)).exists())
        code, out, err = command("purge", s.id, "注销")
        self.assertEqual((code, "已经注销过" in out), (0, True), out + err)
        self.assertEqual([a["action"] for a in audit(s.id)], ["company.close", "company.purge"])

    def test_waits_for_requests_in_flight(self):
        """正在保存的单据做完才删，不会删完又冒出一行。"""
        s = self.filled()
        self.freeze(s)

        async def go():
            busy = await asyncpg.connect(DB.url("erp_app", "biz0"))
            tx = busy.transaction()
            await tx.start()
            await busy.fetchrow("SELECT * FROM enter($1, $2)", s.id, s.account)
            plat = await platform()
            job = asyncio.create_task(close.purge(plat, s.id, "注销", YES))
            try:
                for _ in range(50):
                    await asyncio.sleep(0.05)
                    if await plat_state(s.id) == "closed":
                        break
                await asyncio.sleep(0.3)
                self.assertFalse(job.done())
                await busy.execute("INSERT INTO log(company, account, name, action) VALUES ($1, $2, '老板', '最后一笔')", s.id, s.account)
                await tx.commit()
                await asyncio.wait_for(job, 20)
            finally:
                await busy.close()
                await plat.close()
        asyncio.run(go())
        self.assertEqual(left(s.id), 0)

    def test_two_operators_at_once(self):
        """两个人同时注销同一家：后来的马上知道有人在处理。"""
        s = self.filled()
        self.freeze(s)

        async def go():
            a, b = await platform(), await platform()
            seen = asyncio.Event()
            loop = asyncio.get_running_loop()

            def slow(_):
                loop.call_soon_threadsafe(seen.set)
                time.sleep(0.5)
                return True
            try:
                job = asyncio.create_task(close.purge(a, s.id, "注销", slow))
                await seen.wait()
                with self.assertRaisesRegex(RuntimeError, "正在处理这家企业"):
                    await close.purge(b, s.id, "注销", YES)
                await job
            finally:
                await a.close()
                await b.close()
        asyncio.run(go())
        self.assertEqual(left(s.id), 0)

    def test_hired_elsewhere_while_confirming(self):
        """运维核对的工夫里，员工被别家加进去了：他的账号要留着。"""
        gone, stay = self.filled("走的那家"), self.filled("新东家")
        own = gone.staff("sales")
        self.freeze(gone)

        def slow(it):
            self.assertEqual((it["accounts"], it["kept"]), (2, 0))
            stay.post("/members", {"phone": own.phone, "name": "换了工作", "role": "sales"})
            return True
        self.assertEqual(run(close.purge, gone.id, "注销", slow)["accounts"], 1)
        self.assertEqual([c["name"] for c in Client().login(own.phone).get("/me")["invites"]], ["新东家"])

    def test_reopening_at_the_same_moment(self):
        """开通卡住的企业，后台点“补开”和注销撞在一起：不会在清完以后又开出一套账，留下老板的姓名和手机号。"""
        s, vendor = Shop("卡住的企业"), make_ops_staff("admin")
        ref = rows("INSERT INTO company(name, owner, seats, expires, frozen) VALUES ('开到一半', $1, 1, '2099-01-01', true) RETURNING id", s.account, db_name="platform")[0]["id"]

        async def go():
            conn = await asyncpg.connect(DB.url("erp_owner", "biz0"))
            try:
                async with conn.transaction():      # 和注销一样：先关门，再等这把锁
                    await conn.execute("SELECT pg_advisory_xact_lock($1)", ref)
                    job = asyncio.create_task(asyncio.to_thread(vendor.post, f"/vendor/companies/{ref}/open"))
                    for _ in range(100):
                        await asyncio.sleep(0.02)
                        if job.done() or await conn.fetchval("SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND NOT granted"):
                            break
                    await asyncio.to_thread(rows, "UPDATE company SET state = 'closed' WHERE id = $1", ref, db_name="platform")
                return (await asyncio.gather(job, return_exceptions=True))[0]
            finally:
                await conn.close()
        got = asyncio.run(go())
        self.assertEqual(left(ref), 0)
        self.assertEqual((type(got), getattr(got, "status", None)), (Fail, 409))
        self.assertEqual(rows("SELECT state FROM company WHERE id = $1", ref, db_name="platform")[0]["state"], "closed")

    def test_the_console_after_closing(self):
        """运营后台：默认列表和概览不再算它和它的登录账号，按“已注销”能找到；除了补登退款，什么都不能改。"""
        s, vendor = self.filled("后台里看"), make_ops_staff("admin")
        was = vendor.get("/vendor/overview")
        self.freeze(s)
        run(close.purge, s.id, "注销", YES)
        now = vendor.get("/vendor/overview")
        self.assertEqual({k: now[k] - was[k] for k in ("total_companies", "customer_companies", "active_companies", "frozen_companies")},
                         {"total_companies": -1, "customer_companies": -1, "active_companies": -1, "frozen_companies": 0})
        self.assertEqual((now["total_accounts"] - was["total_accounts"], now["disabled_accounts"] - was["disabled_accounts"]), (-1, 0))
        self.assertNotIn(s.account, [r["id"] for r in vendor.get("/vendor/accounts", size=200)["rows"]])
        self.assertNotIn(s.id, [r["id"] for r in vendor.get("/vendor/companies", q=str(s.id))["rows"]])
        found = vendor.get("/vendor/companies", q=str(s.id), status="closed")["rows"][0]
        self.assertEqual((found["state"], found["owner_name"], found["phone"][:3]), ("closed", "已注销", "已注销"))
        self.assertEqual(vendor.get(f"/vendor/companies/{s.id}")["docs"], 0)
        for body in ({"action": "renew", "expires": "2099-01-01", "reason": "x"}, {"action": "note", "note": "x"}, {"action": "unfreeze", "reason": "x"}):
            with self.subTest(body["action"]), self.assertRaises(Fail) as e:
                vendor.post(f"/vendor/companies/{s.id}/action", body | {"version": found["version"]})
            self.assertEqual(e.exception.status, 409)
        with self.assertRaises(Fail) as e:
            vendor.post(f"/vendor/companies/{s.id}/open")
        self.assertEqual(e.exception.status, 409)
        vendor.post(f"/vendor/companies/{s.id}/action", {"action": "adjust", "version": found["version"], "amount": "-200", "reason": "退剩余三个月"})
        self.assertEqual(vendor.get(f"/vendor/companies/{s.id}/ledger")["rows"][0]["amount"], "-200")
        for code, args in ((1, ("move", s.id, "biz1")), (1, ("restore", s.id))):
            got, _, err = command(*args, ERP_RESTORE_URL=DB.url("erp_owner", "biz1"))
            self.assertEqual((got, "已经注销" in err), (code, True), err)

    def test_one_person_leaves(self):
        """员工要求注销个人账号：登录信息抹掉，企业里停用；他做过的单仍写着名字，老板要先注销企业。"""
        s = self.filled()
        m = s.staff("sales")
        bill = s.doc("sale", [(s.goods, 1, 9)], who=m, party=s.customer)
        code, out, err = command("forget", m.phone, "本人来电", say="13000000000")
        self.assertEqual((code, "没有动任何数据" in out), (0, True), err)
        m.get("/me")
        code, out, err = command("forget", m.phone, "本人来电", say=m.phone)
        self.assertEqual(code, 0, out + err)
        with self.assertRaises(Fail) as e:
            Client().login(m.phone)
        self.assertEqual(e.exception.status, 401)
        mine = next(r for r in s.get("/members")["rows"] if r["account"] == m.account)
        self.assertEqual((mine["active"], mine["phone"], mine["name"]), (False, "", "sales"))
        self.assertEqual(s.get(f"/docs/{bill}")["id"], bill)
        self.assertEqual(s.get("/logs")["rows"][0]["action"], "员工注销账号")
        back = s.post("/members", {"phone": m.phone, "name": "又回来了", "password": "test1234", "role": "sales"})
        self.assertNotEqual(back["account"], m.account)
        for phone, want in ((s.phone, "先注销企业"), ("19999999999", "没有这个手机号")):
            code, _, err = command("forget", phone, "本人来电", say=phone)
            self.assertEqual((code, want in err), (1, True), err)
        ours = make_ops_staff("support")
        code, _, err = command("forget", ours.phone, "离职", say=ours.phone)
        self.assertEqual((code, "自己人" in err), (1, True), err)

    def test_leaving_while_the_company_moves(self):
        """核对的工夫里企业搬了家，要改的是新库那份；正在搬的时候不动手，免得手机号留在新库里。"""
        s = self.filled()
        first, second = s.staff("sales"), s.staff("keeper")

        def moved(*_):
            asyncio.run(move(s.id, "biz1"))
            return True
        self.assertEqual(run(close.forget, first.phone, "本人来电", moved), 1)
        now = rows("SELECT active, phone FROM member WHERE company = $1 AND account = $2", s.id, first.account, db_name="biz1")[0]
        self.assertEqual(tuple(now), (False, ""))

        async def busy(plat):
            other = await platform()
            try:
                async with other.transaction():
                    await other.execute("SELECT 1 FROM company WHERE id = $1 FOR NO KEY UPDATE", s.id)
                    await close.forget(plat, second.phone, "本人来电", lambda *_: True)
            finally:
                await other.close()
        with self.assertRaisesRegex(RuntimeError, "正在处理"):
            run(busy)
        second.get("/me")


async def plat_state(company):
    conn = await asyncpg.connect(DB.url("postgres", "platform"))
    try:
        return await conn.fetchval("SELECT state FROM company WHERE id = $1", company)
    finally:
        await conn.close()


class Bucket(BaseHTTPRequestHandler):
    """会列、会删的假对象存储，每页只给两个，看程序有没有翻到底。真的 OSS 要上线前另试。"""
    kept: dict[str, bytes] = {}
    locked = False

    def do_PUT(self):
        self.kept[unquote(self.path)] = self.rfile.read(int(self.headers["Content-Length"]))
        self.reply(200)

    def do_GET(self):
        q = parse_qs(urlsplit(self.path).query)
        root = urlsplit(self.path).path.rstrip("/") + "/"
        names = sorted(k.removeprefix(root) for k in self.kept if k.removeprefix(root).startswith(q["prefix"][0]))
        names = [n for n in names if n > q.get("continuation-token", [""])[0]]
        page, more = names[:2], len(names) > 2
        self.reply(200, ("<ListBucketResult>" + "".join(f"<Contents><Key>{escape(n)}</Key></Contents>" for n in page)
                         + f"<IsTruncated>{str(more).lower()}</IsTruncated>" + (f"<NextContinuationToken>{page[-1]}</NextContinuationToken>" if more else "") + "</ListBucketResult>").encode())

    def do_DELETE(self):
        if self.locked:
            self.reply(403, b"<Error><Code>AccessDenied</Code><Message>no</Message></Error>")
        else:
            self.kept.pop(unquote(self.path), None)
            self.reply(204)

    def reply(self, status, body=b""):
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass


class Pictures(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Bucket)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.where = {"S3_BUCKET": "erp", "S3_ENDPOINT": f"http://127.0.0.1:{self.server.server_port}", "S3_REGION": "test", "S3_KEY": "k", "S3_SECRET": "s", "S3_STYLE": "path"}
        Bucket.kept.clear()
        storage._s3.cache_clear()

    def tearDown(self):
        storage._s3.cache_clear()
        self.server.shutdown()
        self.server.server_close()

    def test_object_storage(self):
        """对象存储里只删这一家的，编号开头相同的别家不受牵连；没有删除权限要说出来。"""
        async def go():
            for company, n in ((71, 5), (712, 3)):
                for _ in range(n):
                    await storage.save(company, PNG, "image/png")
            self.assertEqual([await storage.tally(c) for c in (71, 712, 7)], [5, 3, 0])
            with mock.patch.object(Bucket, "locked", True), self.assertLogs("erp", "ERROR") as seen, self.assertRaises(Stop):
                await storage.wipe(71)
            self.assertIn("AccessDenied", seen.output[0])
            self.assertEqual(await storage.tally(71), 5)
            self.assertEqual(await storage.wipe(71), 5)
            self.assertEqual([await storage.tally(c) for c in (71, 712)], [0, 3])
            self.assertEqual(await storage.wipe(71), 0)
        with mock.patch.multiple(config, **self.where):
            asyncio.run(go())

    def test_storage_trouble_on_the_command_line(self):
        """附件桶连不上或没有权限：命令行说清楚停在哪、为什么，不甩一屏英文；修好了接着做完。"""
        s = Shop("附件在桶里")
        s.call("POST", "/files", content=PNG)
        name = rows("SELECT name FROM file WHERE company = $1", s.id)[0]["name"]
        Bucket.kept[f"/erp/{s.id}/{name}"] = PNG
        there = {"ERP_" + k: v for k, v in self.where.items()}
        with tempfile.TemporaryDirectory() as folder:
            code, out, err = command("export", s.id, Path(folder) / "带走.zip", "核对", **there | {"ERP_S3_ENDPOINT": "http://127.0.0.1:9"})
            self.assertEqual((code, "没有导出：" in err, "Traceback" in err, os.listdir(folder)), (1, True, False, []), err)
        rows("UPDATE company SET frozen = true WHERE id = $1", s.id, db_name="platform")
        code, out, err = command("purge", s.id, "注销", say="附件在桶里", **there | {"ERP_S3_ENDPOINT": "http://127.0.0.1:9"})
        self.assertEqual((code, "没有做完：" in err, "Traceback" in err, left(s.id) > 0), (1, True, False, True), err)
        with mock.patch.object(Bucket, "locked", True):
            code, out, err = command("purge", s.id, "注销", say="附件在桶里", **there)
        self.assertEqual((code, "没有做完：" in err, "AccessDenied" in err, "Traceback" in err, left(s.id)), (1, True, True, False, 0), err)
        code, out, err = command("purge", s.id, "注销", say="附件在桶里", **there)
        self.assertEqual((code, Bucket.kept), (0, {}), out + err)


if __name__ == "__main__":
    unittest.main()
