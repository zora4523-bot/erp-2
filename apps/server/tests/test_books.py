"""仅使用临时测试库。新建和恢复账套必须保留原始流水、权限和编号。"""

import asyncio
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal as D

import asyncpg

from .support import DB, Client, Fail, Shop, check, rows


class Archive(unittest.TestCase):
    def setUp(self):
        s = self.s = Shop("归档演练")
        self.customer = s.party(name="客户甲")
        self.supplier = s.party("supplier", "供应商甲")
        self.product = s.product(
            "饮料",
            barcode="ABC",
            units=[dict(name="箱", factor=10, barcode="XYZ")],
            opening=[dict(warehouse=s.wh, qty=20, price=2)],
        )
        self.bill = s.doc("sale", [(self.product, 4, 6)], party=self.customer, paid=10)
        s.put("/settings", dict(print_title="测试抬头", wallet_enabled=True))
        s.post("/wallet", dict(party=self.customer, key=uuid.uuid4().hex, amount=10, bonus=1, fund=s.funds["现金"]))

    def request(self, mode, target=None):
        preview = self.s.post("/books/preview", dict(mode=mode, target=target))
        self.assertEqual(preview["name"], "归档演练")
        return dict(name=preview["name"], challenge=preview["challenge"])

    def apply(self, data):
        s = self.s
        result = s.post("/books/apply", data)
        s.http.headers["X-ERP-Book"] = str(result["generation"])
        self.assertEqual(s.get("/me")["company"]["generation"], result["generation"])
        check(self, s.id)
        return result["edition"]

    def test_keep_inactive_scope_when_switching_back(self):
        s = self.s
        edition = self.apply(self.request("keep"))
        new_wh = s.warehouse("临时新仓")
        new_party = s.party(name="新账客户")
        staff = s.staff("sales", scopes={"customers": [new_party], "stock": [new_wh]}, warehouses=[new_wh])
        self.apply(self.request("restore", 0))
        path = f"/members/{staff.account}"
        data = next(r for r in s.get("/members")["rows"] if r["account"] == staff.account)
        self.assertEqual(staff.get("/parties", kind="customer")["count"], 0)
        with self.assertRaises(Fail) as bad:
            s.put(path, dict(data, warehouses=[new_wh, new_wh+99999]))
        self.assertEqual(bad.exception.status, 422)
        s.put(path, dict(data, active=False))
        s.put(path, dict(name="已离职", role="sales"))
        saved = next(r for r in s.get("/members")["rows"] if r["account"] == staff.account)
        self.assertEqual((saved["active"], saved["warehouses"], saved["scopes"]), (False, [new_wh], data["scopes"]))
        with self.assertRaises(Fail):
            staff.get("/products")
        self.apply(self.request("restore", edition))
        s.put(path, dict(data, active=True))
        self.assertEqual(staff.get("/parties", kind="customer")["rows"][0]["id"], new_party)

    def test_attachments_follow_document_and_book(self):
        s = self.s
        staff, other = s.staff(), s.staff()
        content = b"\x89PNG\r\n\x1a\n" + b"0" * 80
        photo = staff.call("POST", "/files?purpose=sale", content=content)["id"]
        path = f"/files/{photo}"
        self.assertEqual(staff.get(path), content)
        with self.assertRaises(Fail):
            other.get(path)
        doc = s.doc("sale", [(self.product, 1, 6)], who=staff, party=self.customer, attachments=[photo], approve=False)
        self.assertEqual(s.get(path), content)
        self.assertEqual(s.get(f"/docs/{doc}")["attachments"], [photo])
        with self.assertRaises(Fail):
            other.get(path)
        with self.assertRaises(Fail):
            s.product("不是商品图片", image=photo)
        with self.assertRaises(Fail):
            s.doc("sale", [(self.product, 1, 6)], party=self.customer, attachments=[photo])
        self.apply(self.request("keep"))
        with self.assertRaises(Fail):
            s.get(path)
        with self.assertRaises(Fail):
            s.doc("sale_order", [(self.product, 1, 6)], party=self.customer, attachments=[photo])
        self.apply(self.request("restore", 0))
        self.assertEqual(s.get(path), content)

    def verify_original(self):
        s = self.s
        bill = s.get(f"/docs/{self.bill}")
        self.assertEqual(bill["status"], "done")
        payment = s.get(f"/cash/{bill['money'][0]['id']}")
        self.assertEqual((D(payment["used"]), payment["allocation_version"]), (10, 2))
        self.assertEqual((s.balance(self.customer), s.fund(), s.stock(self.product)[:2]), (14, 20, (16, 32)))
        self.assertEqual(D(s.get(f"/wallet/{self.customer}")["balance"]), 11)
        self.assertEqual(s.get("/me")["company"]["settings"]["print_title"], "测试抬头")

    def test_both_modes_restore_stale_and_replay(self):
        s = self.s
        old = Client().login(s.phone)
        other = Shop()
        admin = s.staff("admin")
        with self.assertRaises(Fail):
            admin.post("/books/preview", {"mode": "keep"})
        data = self.request("keep")
        for client in (admin, other):
            with self.assertRaises(Fail):
                client.post("/books/apply", data)
        with self.assertRaises(Fail):
            self.apply(data | dict(name="错误名字"))
        self.verify_original()
        kept = self.apply(data)
        self.assertNotEqual(kept, 0)
        self.assertEqual(s.get("/docs", type="sale")["count"], 0)
        self.assertEqual((s.balance(self.customer), s.fund(), s.stock(self.product)[:2]), (0, 0, (0, 0)))
        self.assertEqual(D(s.get(f"/wallet/{self.customer}")["balance"]), 0)
        self.assertEqual(s.get("/products", code="XYZ")["count"], 1)
        with self.assertRaises(Fail):
            old.post("/products", dict(name="过期页面"))
        self.assertEqual(old.get("/products")["count"], 1)
        old.http.headers["X-ERP-Book"] = "0"
        for path in ("/products", "/stock", "/export/parties"):
            with self.assertRaisesRegex(Fail, "账套已切换"):
                old.get(path, **({"kind": "customer"} if path == "/export/parties" else {}))
        old.http.headers["X-ERP-Book"] = s.http.headers["X-ERP-Book"]
        self.assertEqual(old.get("/products")["count"], 1)
        with self.assertRaises(Fail):
            self.apply(data)
        s.doc("stock_in", [(self.product, 5, 4)], reason="opening")
        cleared = self.apply(self.request("all"))
        self.assertEqual(s.get("/products")["count"], 0)
        self.assertEqual(s.get(f"/parties/{self.supplier}")["name"], "供应商甲")
        s.product("饮料", barcode="ABC")
        self.apply(self.request("restore", 0))
        self.verify_original()
        self.assertEqual(len(s.get("/books")["rows"]), 3)
        self.apply(self.request("restore", kept))
        self.assertEqual(s.stock(self.product)[:2], (5, 20))
        self.apply(self.request("restore", cleared))
        self.assertEqual(s.get("/products")["count"], 1)
        self.assertEqual(rows("SELECT sum(qty) FROM stock_move WHERE company=$1 AND edition=0", s.id)[0][0], 16)

    def test_move_restore_after_reset(self):
        # support 先配置临时库，再加载依赖数据库配置的运维入口。
        from erp.move import copy, move, restore

        s = self.s
        rep = s.post("/salespeople", dict(name="随库迁移业务员"))["id"]
        plan = s.post("/commission/plans", dict(account=rep, basis="sales", rate=3, effective_from=s.today))
        who = s.staff("sales", scopes=dict(customers=[self.customer], funds=[]))
        self.apply(self.request("keep"))
        asyncio.run(move(s.id, "biz1"))
        self.assertEqual(s.stock(self.product)[:2], (0, 0))
        self.assertEqual(s.get("/commission/plans")["count"], 0)
        self.apply(self.request("restore", 0))
        self.verify_original()
        self.assertEqual(who.get("/funds")["rows"], [])
        self.assertEqual(s.get("/commission/plans", account=rep)["rows"][0]["id"], plan["id"])

        async def backup():
            a = await asyncpg.connect(DB.url("erp_owner", "biz1"))
            b = await asyncpg.connect(DB.url("erp_owner", "biz0"))
            try:
                await copy(a, b, s.id)
            finally:
                await a.close()
                await b.close()

        asyncio.run(backup())
        self.apply(self.request("all"))
        self.assertGreater(asyncio.run(restore(s.id, DB.url("erp_owner", "biz0"), lambda _: True)), 0)
        with self.assertRaisesRegex(Fail, "账套已切换"):
            s.get("/products")
        s.http.headers["X-ERP-Book"] = str(s.get("/me")["company"]["generation"])
        self.verify_original()
        self.assertEqual(who.get("/funds")["rows"], [])
        self.assertEqual(s.get("/commission/plans", account=rep)["rows"][0]["id"], plan["id"])

    def test_pending_totals_stay_in_current_book_and_allowed_locations(self):
        s, p = self.s, self.product
        other = Shop()
        q = other.product()
        other.doc("sale_order", [(q, 11, 8)], party=other.party())
        s.doc("sale_order", [(p, 6, 8)], party=self.customer)

        async def reservations():
            conn = await asyncpg.connect(DB.url("erp_app", "biz0"))
            try:
                async with conn.transaction():
                    await conn.fetchrow("SELECT * FROM enter($1,$2)", s.id, s.account)
                    sql = "SELECT * FROM stock_pending($1,NULL,NULL)"
                    items = await conn.fetch(sql, [p, q])
                    for dimension in ("warehouses", "stock", "stores"):
                        name = "app.limits." + dimension
                        await conn.execute("SELECT set_config($1,'{}',true)", name)
                        self.assertFalse(await conn.fetch(sql, [p, q]))
                        await conn.execute("SELECT set_config($1,'',true)", name)
                    return [tuple(row) for row in items]
            finally:
                await conn.close()

        original = [(p, s.wh, 0, 6)]
        self.assertEqual(asyncio.run(reservations()), original)
        self.apply(self.request("keep"))
        self.assertEqual(asyncio.run(reservations()), [])
        s.doc("sale_order", [(p, 2, 8)], party=self.customer)
        self.assertEqual(asyncio.run(reservations()), [(p, s.wh, 0, 2)])
        self.apply(self.request("restore", 0))
        self.assertEqual(asyncio.run(reservations()), original)
        check(self, other.id)

    def test_prepaid_cap_stays_in_current_company_and_edition(self):
        s = self.s
        other = Shop()
        other.cash("receive", 99, other.party())
        s.cash("receive", 73, self.customer)
        s.cash("pay", 42, self.supplier)

        async def caps():
            conn = await asyncpg.connect(DB.url("erp_app", "biz0"))
            try:
                async with conn.transaction():
                    await conn.fetchrow("SELECT * FROM enter($1,$2)", s.id, s.account)
                    pairs = await conn.fetch("SELECT party,available FROM prepaid_cap WHERE available>0")
                    await conn.execute("SELECT set_config('app.limits.customers','{}',true)")
                    self.assertFalse(await conn.fetch("SELECT party FROM prepaid_cap WHERE party=$1", self.customer))
                    return dict(pairs)
            finally:
                await conn.close()

        old = {self.customer: 73, self.supplier: 42}
        self.assertEqual(asyncio.run(caps()), old)
        self.apply(self.request("keep"))
        self.assertEqual(asyncio.run(caps()), {})
        s.cash("receive", 8, self.customer)
        self.assertEqual(asyncio.run(caps()), {self.customer: 8})
        self.apply(self.request("restore", 0))
        self.assertEqual(asyncio.run(caps()), old)
        check(self, other.id)

    def test_active_transaction_blocks_preview_and_switch(self):
        """另一连接刚进原账、尚未写入时，不能让切账先行提交。"""
        s, other = self.s, Shop()
        plan = self.request("keep")

        async def in_flight():
            conn = await asyncpg.connect(DB.url("erp_app", "biz0"))
            try:
                async with conn.transaction():
                    me = await conn.fetchrow("SELECT * FROM enter($1,$2)", s.id, s.account)
                    self.assertEqual(me["generation"], 0)
                    for action, body in [("preview", {"mode": "all"}), ("apply", plan)]:
                        with self.assertRaisesRegex(Fail, "还有其他操作") as err:
                            s.post(f"/books/{action}", body)
                        self.assertEqual(err.exception.status, 409)
                    other.post("/books/preview", {"mode": "keep"})
                    await conn.execute(
                        """INSERT INTO log(company,account,name,action)
                           VALUES($1,$2,'经办人','在途操作')""", s.id, s.account
                    )
            finally:
                await conn.close()

        asyncio.run(in_flight())
        with self.assertRaisesRegex(Fail, "预览后还有业务变更"):
            self.apply(plan)
        self.apply(self.request("keep"))
        old = Client().login(s.phone)
        old.http.headers["X-ERP-Book"] = "0"
        for call in [lambda: old.get("/docs", type="sale"), lambda: old.get(f"/docs/{self.bill}"),
                     lambda: s.act(self.bill, "void", who=old)]:
            with self.assertRaises(Fail) as err:
                call()
            self.assertEqual((err.exception.status, err.exception.body.get("code")), (409, "book_changed"), err.exception)
        self.assertEqual(s.get("/docs", type="sale")["count"], 0)
        self.apply(self.request("restore", 0))
        self.verify_original()

    def test_double_apply(self):
        s = self.s
        data = self.request("all")

        def run(u):
            try:
                return u.post("/books/apply", data)["edition"]
            except Fail as exc:
                return exc.status

        with ThreadPoolExecutor(2) as pool:
            done = list(pool.map(run, [s, Client().login(s.phone)]))
        if all(i == 409 for i in done):
            self.apply(data)
        self.assertEqual(len(s.get("/books")["rows"]), 2)
        self.assertEqual(sum(i > 1000 for i in done) <= 1, True)
