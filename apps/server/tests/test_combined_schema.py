"""两条历史升级路径都必须保留原编号、账套关系和隔离策略。"""
import unittest
from pathlib import Path

import asyncpg

from .support import DB, db

MIGRATIONS = Path(db.__file__).parent / "migrations"


class CombinedSchema(unittest.IsolatedAsyncioTestCase):
    async def fresh(self, name):
        admin = await asyncpg.connect(DB.url("postgres", "postgres"))
        try:
            await admin.execute(f'CREATE DATABASE "{name}" OWNER erp_owner')
        finally:
            await admin.close()
        c = await asyncpg.connect(DB.url("erp_owner", name))
        self.addAsyncCleanup(c.close)
        await c.execute("CREATE TABLE schema_version(name text PRIMARY KEY, at timestamptz NOT NULL DEFAULT now())")
        return c

    async def install(self, c, sql, legacy=None):
        async with c.transaction():
            await c.execute(sql.read_text())
            await c.execute("INSERT INTO schema_version(name) VALUES($1)", legacy or sql.name)

    def test_unique_numbers(self):
        for kind in ("platform", "biz"):
            # 鸿蒙和安卓各自发过一份平台 0003，文件名已记在旧库里，不能再改。其余编号必须唯一。
            ids = [int(p.name.split("_")[0]) for p in (MIGRATIONS / kind).glob("*.sql")
                   if (kind, p.name) != ("platform", "0003_reminder.sql")]
            self.assertEqual(len(ids), len(set(ids)), kind)

    async def test_portal_before_bundles(self):
        c = await self.fresh("old_portal")
        folder = MIGRATIONS / "platform"
        await self.install(c, folder / "0001_init.sql")
        await self.install(c, folder / "0004_portal.sql", "0003_portal.sql")
        await c.execute("ALTER TABLE session ADD COLUMN reminder bytea")
        await c.execute("INSERT INTO schema_version(name) VALUES('0003_reminder.sql')")
        await c.execute("INSERT INTO qr_login(ticket,proof,code,agent,origin) VALUES('t','p','123456','test','o')")
        await db.migrate(c, "platform")
        self.assertEqual(await db.migrate(c, "platform"), [])
        self.assertEqual(await c.fetchval("SELECT count(*) FROM qr_login"), 1)
        self.assertEqual(await c.fetchval("SELECT count(*) FROM bundle"), 0)
        self.assertEqual(await c.fetchval("SELECT count(*) FROM device"), 0)
        self.assertTrue(await c.fetchval("SELECT EXISTS(SELECT 1 FROM schema_version WHERE name='0003_portal.sql')"))

    async def test_upgrade_both_directions(self):
        paths = sorted((MIGRATIONS / "biz").glob("*.sql"))
        for old in ("android", "retail"):
            with self.subTest(first=old):
                c = await self.fresh("upgrade_" + old)
                for path in paths:
                    num = int(path.name[:4])
                    if num <= 2 or (old == "android" and 3 <= num <= 25) or (old == "retail" and 29 <= num <= 40):
                        await self.install(c, path)
                await c.execute("""
                    INSERT INTO tenant(id,name) VALUES(101,'合成甲'),(102,'合成乙');
                    INSERT INTO member(company,account,name,phone,role) VALUES(101,11,'店主甲','1','owner'),(102,12,'店主乙','2','owner');
                    INSERT INTO party(company,id,kind,name) VALUES(101,1,'customer','甲客户'),(102,1,'customer','乙客户');
                    INSERT INTO product(company,id,code,name) VALUES(101,2,'A','甲商品'),(102,2,'A','乙商品');
                    INSERT INTO doc(company,id,type,no,key,date,party,maker,status)
                      VALUES(101,3,'sale','XS1','upgrade-1',current_date,1,11,'done');
                    INSERT INTO doc_line(company,doc,n,product,name,unit,qty,base) VALUES(101,3,1,2,'甲商品','件',3,3);""")
                await c.execute("""INSERT INTO cash(company,id,type,no,key,date,party,amount,maker)
                                   VALUES(101,5,'receive','SK-1','cash-1',current_date,1,100,11)""")
                if old == "retail":
                    await c.execute("""INSERT INTO commission_plan(company,version,account,basis,rate,effective_from,key,hash,maker)
                                      VALUES(101,1,11,'sales',3,current_date,'legacy-plan','saved',11)""")
                    await c.execute("""INSERT INTO retail_ticket(company,doc,party,kind,points,line_points,native,hash)
                                       VALUES (101,3,1,'sale',12,ARRAY[12],false,'sample')""")
                else:
                    await c.execute("""INSERT INTO wallet_move(company,party,date,delta,points,balance,score,doc,maker)
                                       VALUES(101,1,current_date,0,12,0,12,3,11)""")
                await db.migrate(c, "biz0")
                self.assertEqual(await db.migrate(c, "biz0"), [])
                self.assertEqual(await c.fetchval("SELECT count(*) FROM schema_version"), len(paths))
                self.assertEqual(tuple(await c.fetchrow("SELECT amount, allocation_version, last_manual FROM cash WHERE id=5")),
                                 (100, 1, None))
                self.assertEqual(await c.fetchval("SELECT count(*) FROM pg_constraint WHERE NOT convalidated"), 0)
                if old == "retail":
                    self.assertEqual(await c.fetchval("SELECT account FROM commission_plan WHERE key='legacy-plan'"), 11)
                    await c.execute("INSERT INTO salesperson(company,id,name) VALUES(102,-20,'乙业务员')")
                    for person in (12, -20):
                        with self.assertRaises(asyncpg.ForeignKeyViolationError):
                            await c.execute("""INSERT INTO commission_plan(company,version,account,basis,rate,effective_from,key,hash,maker)
                                VALUES(101,1,$1,'sales',3,current_date,'invalid-plan','bad',11)""", person)
                # 扩展的来源单和商品不能借用其他账套的同号数据。
                with self.assertRaises(asyncpg.ForeignKeyViolationError):
                    await c.execute("""INSERT INTO retail_ticket(company,edition,doc,party,kind,points,native,hash)
                                       VALUES(101,7,3,1,'sale',0,true,'invalid')""")
                conn = await asyncpg.connect(DB.url("erp_app", "upgrade_" + old))
                try:
                    async with conn.transaction():
                        await conn.fetchrow("SELECT * FROM enter(101,11)")
                        self.assertEqual(await conn.fetchval("SELECT name FROM product WHERE id=2"), "甲商品")
                        self.assertEqual(await conn.fetchval("SELECT count(*) FROM party WHERE company=102"), 0)
                        self.assertEqual(await conn.fetchval("SELECT sum(points) FROM wallet_move"), 12)
                        self.assertEqual(await conn.fetchval("SELECT count(*) FROM retail_ticket WHERE NOT native"), 0)
                        if old == "retail":
                            self.assertEqual(await conn.fetchval("SELECT points FROM doc WHERE id=3"), 12)
                            self.assertEqual(await conn.fetchval("SELECT points FROM doc_line WHERE doc=3"), 12)
                        self.assertFalse(await conn.fetchval("SELECT has_table_privilege('wallet_move','UPDATE')"))
                        self.assertTrue(await conn.fetchval("""SELECT 'security_invoker=true' = ANY(reloptions)
                                                             FROM pg_class WHERE oid='ledger_lines'::regclass"""))
                        self.assertTrue(await conn.fetchval("SELECT has_table_privilege('ledger_lines','SELECT')"))
                        self.assertFalse(await conn.fetchval("SELECT has_table_privilege('ledger_lines','INSERT,UPDATE,DELETE')"))
                    async with conn.transaction():
                        await conn.fetchrow("SELECT * FROM enter(102,12)")
                        self.assertEqual(await conn.fetchval("SELECT name FROM product WHERE id=2"), "乙商品")
                        self.assertEqual(await conn.fetchval("SELECT count(*) FROM doc"), 0)
                finally:
                    await conn.close()

    async def test_points_upgrade_rolls_back_and_keeps_books_separate(self):
        c = await self.fresh("points_upgrade")
        for path in sorted((MIGRATIONS / "biz").glob("*.sql")):
            if path.name < "0041":
                await self.install(c, path)
        await c.execute("""
            INSERT INTO tenant(id,name) VALUES (101,'合成甲'),(102,'合成乙');
            INSERT INTO member(company,account,name,phone,role)
              VALUES (101,11,'店主甲','1','owner'),(102,12,'店主乙','2','owner');""")
        # 同号会员、商品和历史单据。一个账套有存量储值及积分，其他账套必须从零算起。
        for company, edition, points in [(101, 0, 7), (101, 9, 3), (102, 0, 11)]:
            maker = company - 90
            await c.execute("""INSERT INTO party(company,edition,id,kind,name)
                               VALUES($1,$2,1,'customer','会员')""", company, edition)
            await c.execute("""INSERT INTO product(company,edition,id,code,name)
                               VALUES($1,$2,2,'P','商品')""", company, edition)
            await c.execute("""INSERT INTO doc(company,edition,id,type,no,key,date,party,maker,status)
                               VALUES($1,$2,3,'sale','S1','sample-1',current_date,1,$3,'done')""",
                            company, edition, maker)
            await c.execute("""INSERT INTO doc_line(company,edition,doc,n,product,name,unit,qty,base)
                               VALUES($1,$2,3,1,2,'商品','件',1,1)""", company, edition)
            await c.execute("""INSERT INTO retail_ticket(company,edition,doc,party,kind,points,line_points,native,hash)
                               VALUES($1,$2,3,1,'sale',$3,ARRAY[$3::numeric],false,'sample')""",
                            company, edition, points)
        await c.execute("""
            INSERT INTO wallet_move(company,edition,party,date,delta,points,balance,score,maker)
              VALUES(101,0,1,current_date,9,2,9,2,11);
            UPDATE retail_ticket SET line_points=ARRAY[10] WHERE company=102""")
        with self.assertRaisesRegex(asyncpg.RaiseError, "积分分摊不符"):
            await db.migrate(c, "biz0")
        self.assertEqual(await c.fetchval("SELECT count(*) FROM wallet_move"), 1)
        self.assertEqual(await c.fetchval("SELECT count(*) FROM retail_ticket WHERE native"), 0)
        self.assertEqual(await c.fetchval("SELECT sum(points) FROM doc_line"), 0)
        self.assertFalse(await c.fetchval("SELECT EXISTS(SELECT 1 FROM schema_version WHERE name LIKE '0041%')"))
        await c.execute("UPDATE retail_ticket SET line_points=ARRAY[11] WHERE company=102")
        self.assertIn("0041_retail_points.sql", await db.migrate(c, "biz0"))
        self.assertEqual(await db.migrate(c, "biz0"), [])
        rows = await c.fetch("""SELECT company,edition,balance,score,points FROM wallet_move
                                WHERE doc=3 ORDER BY company,edition""")
        self.assertEqual([tuple(x) for x in rows], [(101, 0, 9, 9, 7), (101, 9, 0, 3, 3), (102, 0, 0, 11, 11)])

    def test_replay_of_original_request_formats(self):
        """两版旧客户端的合成请求回执。沿用操作编号不得使新增内容被当作已保存。"""
        from erp import docs, money

        line = dict(product=35, qty=3, price="8.50")
        sale = dict(key="unit-case", type="sale", party=2, warehouse=4, lines=[line])
        original = docs.DocIn(**sale)
        self.assertEqual(docs.digest(original), "e4cb2f221136d314")
        self.assertTrue(docs.same_doc("495863a5f00cccf7", docs.digest(original), original))
        group = dict(kit=20, version=1, sets=1, price_type="retail", first_line=1, last_line=1)
        kit = docs.DocIn(**sale, kits=[group])
        self.assertTrue(docs.same_doc("2307aaa70712080c", docs.digest(kit), kit))
        for change in [{"delivery": "自取"}, {"lines": [line | {"secondary": 1}]},
                       {"lines": [line | {"qty": 2}]}, {"kits": [group]}]:
            updated = docs.DocIn(**(sale | change))
            self.assertFalse(docs.same_doc("495863a5f00cccf7", docs.digest(updated), updated))
        payment = money.CashIn(key="unit-case", type="receive", party=2, funds=[dict(fund=3, amount="5.50")])
        self.assertEqual(docs.digest(payment), "21cef92898126e18")
        self.assertEqual(docs.digest(payment, omit=("newest", "quick")), "1dfd51899a52d847")
