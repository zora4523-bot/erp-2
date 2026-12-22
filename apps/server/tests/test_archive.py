"""导出全部数据：老板在网页上导，运维用命令行导，内容要全、只有自己家的。"""
import asyncio
import csv
import datetime as dt
import gc
import io
import os
import subprocess
import sys
import tempfile
import unittest
import uuid
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import asyncpg

from .support import DB, Client, Fail, Shop, rows

from erp import archive, config  # noqa: E402
from erp.move import move, tables_of  # noqa: E402

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 100


class Package(zipfile.ZipFile):
    """打开导出的压缩包，按表读成一行行的字典。"""

    def table(self, path) -> list[dict]:
        text = self.read(path + ".csv")
        assert text.startswith(b"\xef\xbb\xbf"), "Excel 靠开头的标记认出中文"
        return list(csv.DictReader(io.StringIO(text.decode("utf-8-sig"), newline="")))


def export(who, **params) -> Package:
    return Package(io.BytesIO(who.get("/export/all", **params)))


def run(*args, **env):
    return subprocess.run([sys.executable, "-B", "-m", "erp", *map(str, args)], cwd=Path(__file__).parents[1],
                          env=os.environ | env, capture_output=True, text=True, timeout=120)


class Archive(unittest.TestCase):
    def filled(self, name="打包演练"):
        s = Shop(name)
        s.customer = s.party(name="甲客户" + uuid.uuid4().hex[:4], phone="0571-88886666", note="=1+1")
        s.goods = s.product("带走的商品" + uuid.uuid4().hex[:4], code="SKU-" + uuid.uuid4().hex[:6], barcode="6921168509256",
                            opening=[{"warehouse": s.wh, "qty": "10", "price": "3.5"}])
        s.bill = s.doc("sale", [(s.goods, 2, "9.5")], party=s.customer, paid=5)
        s.picture = s.call("POST", "/files", content=PNG)["id"]
        return s

    def test_owner_takes_everything_away(self):
        """老板拿到的压缩包能直接看懂：中文表头、单号和名称，数字和库里一致。"""
        s = self.filled()
        z = export(s)
        self.assertIsNone(z.testzip())
        goods = next(r for r in z.table("当前账套/商品") if r["内部编号"] == str(s.goods))
        self.assertEqual((goods["条码"], goods["启用"]), ("6921168509256", "是"))
        bill = next(r for r in z.table("当前账套/单据") if r["内部编号"] == str(s.bill))
        saved = s.get(f"/docs/{s.bill}")
        self.assertEqual((bill["类型"], bill["单号"], bill["状态"], bill["应收应付"]), ("销售单", saved["no"], "已审核", "19"))
        self.assertEqual((bill["往来单位"], bill["制单人"], bill["日期"]), (saved["party_name"], "老板", s.today))
        line = next(r for r in z.table("当前账套/单据明细") if r["单据内部编号"] == str(s.bill))
        self.assertEqual((line["单据"], line["商品编号"], line["数量"], line["单价"], line["成本"]), (saved["no"], goods["商品编号"], "2", "9.5", "7"))
        self.assertEqual({r["变动数量"] for r in z.table("当前账套/库存流水") if r["商品内部编号"] == str(s.goods)}, {"10", "-2"})
        self.assertEqual(z.read(f"图片和附件/{s.picture}.png"), PNG)
        people = z.table("企业资料/员工")
        self.assertEqual([(r["姓名"], r["岗位"]) for r in people], [("老板", "老板")])
        guide = z.read("说明.txt").decode("utf-8-sig")
        self.assertIn("打包演练", guide)
        self.assertIn("counter", dict(archive.SKIPPED))
        for reason in dict(archive.SKIPPED).values():
            self.assertIn(reason, guide)
        self.assertIn("导出全部数据", [r["action"] for r in s.get("/logs")["rows"]])

    def test_every_row_is_there(self):
        """每张业务表都在包里，行数和库里一样；没放进去的要在说明里讲清楚。"""
        s = self.filled()
        s.staff("sales")
        z = export(s, files="false")
        self.assertFalse([n for n in z.namelist() if n.startswith("图片和附件/")])

        async def tables():
            conn = await asyncpg.connect(DB.url("erp_owner", "biz0"))
            try:
                return await tables_of(conn)
            finally:
                await conn.close()
        guide = z.read("说明.txt").decode("utf-8-sig")
        for t in asyncio.run(tables()):
            if t in archive.SKIPPED:
                continue
            path = next(n for n in z.namelist() if n.endswith("/" + archive.TABLES[t] + ".csv"))
            want = rows(f'SELECT count(*) AS n FROM "{t}" WHERE {"id" if t == "tenant" else "company"} = $1', s.id)[0]["n"]
            # 导出以后才记这次导出的日志，所以包里的日志少一行
            self.assertEqual(len(z.table(path[:-4])), want - (t == "log"), t)
            self.assertIn(f"{path}　{want - (t == 'log')} 行", guide)

    def test_every_column_has_a_chinese_name(self):
        """加了表或字段要起中文名，或者写明不导的原因；同一张表的表头不能重名。"""
        async def shape():
            conn = await asyncpg.connect(DB.url("erp_owner", "biz0"))
            try:
                return await archive.shape(conn)
            finally:
                await conn.close()
        found = asyncio.run(shape())
        self.assertFalse(set(found) - set(archive.TABLES) - set(archive.SKIPPED), "这些表还没起中文名")
        self.assertFalse((set(archive.TABLES) | set(archive.SKIPPED)) - set(found), "这些表已经不在了")
        self.assertFalse(set(archive.TABLES) & set(archive.SKIPPED))
        for t in archive.TABLES:
            head = [label for label, _ in archive.columns(t, found)]
            self.assertEqual(len(head), len(set(head)), f"{t} 表头重名：{sorted(h for h in head if head.count(h) > 1)}")
            for label in head:
                self.assertNotRegex(label, r"^[a-z_]+$", f"{t} 有字段还没起中文名")
        kept = {c for t in archive.TABLES for c, _ in found[t]}
        self.assertFalse({c for t, c in archive.LABELS if t} - kept, "这些字段已经不在了")

    def test_technical_secrets_stay_inside(self):
        """防重复提交的编号、打印盒子的凭据和图片的存储名不给出去。"""
        s = self.filled()
        proof = uuid.uuid4().hex
        rows("INSERT INTO printer_box(company, name, proof) VALUES ($1, '前台盒子', $2) RETURNING id", s.id, proof)
        key = rows("SELECT key FROM doc WHERE company = $1 AND id = $2", s.id, s.bill)[0]["key"]
        stored = rows("SELECT name FROM file WHERE company = $1", s.id)[0]["name"]
        z = export(s)
        text = b"".join(z.read(n) for n in z.namelist() if not n.endswith(".png"))
        self.assertIn("前台盒子".encode(), text)
        for secret in (proof, key, stored):
            self.assertNotIn(secret.encode(), text)

    def test_only_the_owner_and_only_his_company(self):
        s, other = self.filled(), self.filled("别家企业")
        for role in ("admin", "finance", "sales"):
            with self.assertRaises(Fail) as e:
                export(s.staff(role))
            self.assertEqual(e.exception.status, 403)
        with self.assertRaises(Fail) as e:
            Client().get("/export/all")
        self.assertEqual(e.exception.status, 401)
        z = export(s)
        for n in z.namelist():
            self.assertNotIn("别家企业".encode(), z.read(n), n)
        self.assertNotIn(str(other.bill), [r["内部编号"] for r in z.table("当前账套/单据")])

    def test_formula_text_is_defused(self):
        """= + - @ 开头的文字，表格软件会当公式执行。前面加一个撇号，负数照旧是数字。"""
        s = self.filled()
        s.doc("purchase", [(s.goods, 1, 3)], party=s.party("supplier", "@供应商"))
        z = export(s)
        parties = {r["名称"]: r for r in z.table("当前账套/客户和供应商")}
        self.assertIn("'@供应商", parties)
        self.assertEqual(next(r["备注"] for r in parties.values() if r["内部编号"] == str(s.customer)), "'=1+1")
        self.assertEqual(parties["'@供应商"]["往来余额"], "3")
        self.assertIn("'@供应商", [r["往来单位"] for r in z.table("当前账套/单据")])

    def test_archived_books_come_along(self):
        """新开过账套的，旧账套也要在包里，两套不混在一起。"""
        s = self.filled()
        old = s.get(f"/docs/{s.bill}")["no"]
        plan = s.post("/books/preview", {"mode": "keep"})
        s.post("/books/apply", {"name": plan["name"], "challenge": plan["challenge"]})
        z = export(s)
        self.assertEqual(z.table("当前账套/单据"), [])
        self.assertIn(old, [r["单号"] for r in z.table("归档账套 0/单据")])
        self.assertEqual(len([n for n in z.namelist() if n.endswith("/员工.csv")]), 1)
        self.assertEqual({r["归档时间"] == "" for r in z.table("企业资料/账套")}, {True, False})

    def test_lost_picture_is_reported(self):
        s = self.filled()
        name = rows("SELECT name FROM file WHERE company = $1", s.id)[0]["name"]
        (config.FILES_DIR / str(s.id) / name).unlink()
        z = export(s)
        self.assertIn(str(s.picture), z.read("图片和附件/找不到的图片.txt").decode("utf-8-sig"))

    def test_one_at_a_time_and_a_time_limit(self):
        """打包要占一个数据库连接，每个程序进程同时只打一个；数据太多时说清楚找谁。"""
        s = self.filled()
        with mock.patch.object(archive, "TURN", mock.Mock(locked=lambda: True)), self.assertRaises(Fail) as e:
            export(s)
        self.assertEqual(e.exception.status, 429)
        with mock.patch.object(archive, "SECONDS", 0), self.assertRaises(Fail) as e:
            export(s)
        self.assertEqual((e.exception.status, "联系客服" in e.exception.body["error"]), (413, True))
        self.assertIsNone(export(s).testzip())         # 上一次没打完，不影响下一次
        self.assertEqual([r["action"] for r in s.get("/logs")["rows"]].count("导出全部数据"), 1)

    def test_a_cut_download_ends_quietly(self):
        """还没开始下载、下载到一半就断开：临时文件收掉，日志里不留下看着像故障的报错。"""
        s, noise = self.filled(), []

        async def go():
            conn = await asyncpg.connect(DB.url("erp_app", "biz0"))
            try:
                async with conn.transaction():
                    await conn.fetchrow("SELECT * FROM enter($1, $2)", s.id, s.account)
                    w = SimpleNamespace(me={"role": "owner", "tenant_name": "演练", "name": "老板"}, db=conn, company=s.id, today=dt.date.today(), log=mock.AsyncMock())
                    for pieces in (0, 1):
                        body = (await archive.everything(w)).body_iterator
                        for _ in range(pieces):
                            self.assertTrue(await anext(body))
                        await body.aclose()
                        del body
                        gc.collect()
            finally:
                await conn.close()
        with mock.patch.object(sys, "unraisablehook", lambda x: noise.append(str(x.exc_value))), mock.patch.object(archive, "PIECE", 100):
            asyncio.run(go())
        self.assertEqual(noise, [])

    def test_queries_do_not_slow_down_quadratically(self):
        """行级隔离的条件会让数据库把单据估成一行、选中嵌套循环，20 万张单就导不完。直接看执行计划，不靠计时。"""
        s, plans = self.filled(), {}

        async def explain(conn, query, box, path, big):
            plans[path] = "\n".join(r[0] for r in await conn.fetch("EXPLAIN " + query))
            return 0

        async def go():
            conn = await asyncpg.connect(DB.url("erp_app", "biz0"))
            try:
                async with conn.transaction():
                    await conn.fetchrow("SELECT * FROM enter($1, $2)", s.id, s.account)
                    await archive.tables(conn, s.id, zipfile.ZipFile(io.BytesIO(), "w"), "演练", "老板")
            finally:
                await conn.close()
        with mock.patch.object(archive, "_pour", explain):
            asyncio.run(go())
        self.assertGreater(len(plans), 40)
        self.assertEqual([path for path, plan in plans.items() if "Nested Loop" in plan], [])

    def test_a_failed_export_leaves_no_file(self):
        s = self.filled()

        async def go(path):
            plat = await asyncpg.connect(DB.url("erp_owner", "platform"))
            try:
                await archive.save(plat, s.id, path, "核对")
            finally:
                await plat.close()
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(archive, "pictures", side_effect=OSError("网络断了")):
            with self.assertRaisesRegex(OSError, "网络断了"):
                asyncio.run(go(Path(folder) / "带走.zip"))
            self.assertEqual(list(Path(folder).iterdir()), [])

    def test_operator_exports_from_the_command_line(self):
        """到期、暂停的企业登录不了，由运维代导。搬过家的也要从现在的库里取。"""
        s = self.filled()
        asyncio.run(move(s.id, "biz1"))
        rows("UPDATE company SET frozen = true, expires = '2020-01-01' WHERE id = $1 RETURNING id", s.id, db_name="platform")
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "带走.zip"
            done = run("export", s.id, path, "客户书面申请")
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            with Package(path) as z:
                self.assertIsNone(z.testzip())
                self.assertIn(str(s.bill), [r["内部编号"] for r in z.table("当前账套/单据")])
                self.assertEqual(z.read(f"图片和附件/{s.picture}.png"), PNG)
            again = run("export", s.id, path, "客户书面申请")
            self.assertNotEqual(again.returncode, 0)
            self.assertIn("已经有", again.stderr)
            self.assertNotEqual(run("export", 999999999, Path(folder) / "无.zip", "核对").returncode, 0)
            self.assertEqual(sorted(p.name for p in Path(folder).iterdir()), ["带走.zip"])
        audit = rows("SELECT action, reason, after_data FROM vendor_audit WHERE target_company = $1 AND action = 'company.export'", s.id, db_name="platform")
        self.assertEqual([(r["action"], r["reason"]) for r in audit], [("company.export", "客户书面申请")])


if __name__ == "__main__":
    unittest.main()
