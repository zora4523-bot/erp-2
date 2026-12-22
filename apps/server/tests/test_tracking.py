"""在真实 HTTP 与临时库上交叉核对批次、串码、副库存和加工。"""

import datetime as dt
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from .support import Client, D, Fail, Shop, check, rows


class Tracking(unittest.TestCase):
    def setUp(self):
        self.s = Shop()
        self.client = self.s.party()
        self.to = self.s.warehouse("北仓")
        self.future = (dt.date.fromisoformat(self.s.today) + dt.timedelta(days=30)).isoformat()

    def tearDown(self):
        check(self, self.s.id)
        self.assertFalse(
            rows(
                """SELECT 1 FROM stock s JOIN product p ON p.id=s.product AND p.company=s.company
            WHERE s.company=$1 AND (p.batched AND s.qty <> (SELECT coalesce(sum(t.qty),0) FROM trace_stock t
            WHERE t.company=$1 AND t.product=p.id AND t.warehouse=s.warehouse AND t.batch<>'')
            OR p.serialized AND s.qty<>(SELECT count(*) FROM serial_card c JOIN serial_step x ON c.company=x.company AND c.step=x.id
            WHERE c.company=$1 AND x.product=p.id AND x.warehouse=s.warehouse AND x.state='in'))""",
                self.s.id,
            )
        )
        self.assertFalse(
            rows(
                """SELECT 1 FROM trace_stock s WHERE company=$1 AND (qty,secondary) <>
            (SELECT COALESCE(sum(qty),0),COALESCE(sum(secondary),0) FROM trace_move m WHERE m.company=$1 AND (s.warehouse,s.product,s.batch)=(m.warehouse,m.product,m.batch))""",
                self.s.id,
            )
        )

    def race(self, f):
        def try_once(c):
            try:
                return f(c)
            except Fail as e:
                return e.status

        with ThreadPoolExecutor(2) as pool:
            return list(pool.map(try_once, (self.s, Client().login(self.s.phone))))

    def test_serial_and_lot_undo_after_sale(self):
        s = self.s
        p = s.product("冰箱", serialized=True, batched=True)
        line = dict(product=p, qty=2, batch="B", serials=["A1", "A2"], expires=self.future, price=80)
        receipt = s.doc("stock_in", [line], reason="opening")
        one = dict(product=p, qty=1, batch="B", serials=["A2"])
        shipping = s.doc("transfer", [one], to_warehouse=self.to)
        sale = s.doc("sale", [one | dict(price=100)], warehouse=self.to, party=self.client)
        with self.assertRaises(Fail):
            s.act(shipping, "unapprove")
        back = s.doc("sale_return", [one | dict(price=100, src_line=1)], warehouse=self.to, party=self.client, src=sale)
        self.assertEqual(s.get("/stock/serials", q="A2", state="in")["rows"][0]["warehouse"], self.to)
        self.assertEqual(s.get("/stock/serials", q="A2", history=True)["count"], 4)
        for ref in (back, sale, shipping, receipt):
            s.act(ref, "unapprove")
        self.assertEqual(s.get("/stock/serials")["count"], 0)
        s.act(receipt, "approve")
        self.assertEqual(s.stock(p)[0], 2)

    def test_turn_again_after_partial_and_undo(self):
        s = self.s
        p = s.product("称重设备", serialized=True, batched=True, secondary_unit="千克")
        line = dict(product=p, qty=3, batch="A", serials=["W1", "W2", "W3"], secondary=11, price=10)
        v = s.party("supplier")
        invoice = s.doc("purchase", [line | dict(expires=self.future)], party=v)
        for typ in ("sale", "purchase"):
            party = self.client if typ == "sale" else v
            ref = s.doc("sale", [line], party=party) if typ == "sale" else invoice
            back = typ + "_return"
            one = line | dict(qty=1, serials=["W2"], secondary=2, src_line=1)
            child = s.doc(back, [one], party=party, src=ref)
            left = s.get(f"/docs/{ref}/turn", to=back)["lines"][0]
            self.assertEqual(
                (left["serials"], left["batch"], left["batches"][0]["qty"], D(left["secondary"])), (["W1", "W3"], "A", "2", 9)
            )
            rest = one | dict(qty=2, serials=left["serials"])
            with self.assertRaisesRegex(Fail, "副数量"):
                s.doc(back, [rest], party=party, src=ref)
            s.doc(back, [rest | dict(secondary=9)], party=party, src=ref)
            s.act(child, "unapprove")
            left = s.get(f"/docs/{ref}/turn", to=back)["lines"][0]
            self.assertEqual((left["serials"], D(left["secondary"])), (["W2"], 2))
            s.act(child, "approve")

    def test_serial_visible_in_stock_without_hidden_source(self):
        s = self.s
        a, b = s.party("supplier"), s.party("supplier")
        p = s.product("投影机", serialized=True, trade_price=11)
        buy = s.doc("purchase", [dict(product=p, qty=2, price=9, serials=["V-01", "V-02"])], party=b)
        seller = s.staff()
        buyer = s.staff("manager", scopes={"suppliers": [a]})
        keeper = s.staff("keeper", scopes={"employees": [seller.account]}, warehouses=[s.wh])
        self.assertEqual(s.get("/stock/serials", q="V-01")["rows"][0]["doc"], buy)
        for viewer in (seller, buyer, keeper):
            with self.subTest(viewer.account):
                r = viewer.get("/stock/serials", q="V-01", state="in")
                self.assertEqual(r["count"], 1)
                item = r["rows"][0]
                self.assertEqual((item["code"], item["doc"], item["no"], item["type"]), ("V-01", None, None, None))
                self.assertFalse(set(item) & {"maker", "salesman"})
        s.doc("transfer", [dict(product=p, qty=1, serials=["V-02"])], to_warehouse=self.to)
        self.assertEqual(keeper.get("/stock/serials", q="V-02")["count"], 0)
        sold = s.doc("sale", [dict(product=p, qty=1, price=11, serials=["V-01"])], party=self.client, who=seller)
        self.assertEqual(seller.get("/stock/serials", q="V-01")["rows"][0]["doc"], sold)
        self.assertEqual(s.staff().get("/stock/serials", q="V-01", state="sold")["count"], 0)

    def test_transfer_undo_requires_receiving_warehouse(self):
        s = self.s
        a, b = [s.post("/stores", dict(name=name))["id"] for name in ("东店", "南店")]
        one, two = [s.post("/warehouses", dict(name=str(store), store=store))["id"] for store in (a, b)]
        p = s.product("追溯设备", batched=True, serialized=True)
        line = dict(product=p, qty=1, serials=["K355"], batch="LT")
        s.doc("stock_in", [dict(line, expires=self.future)], warehouse=one, reason="opening")
        doc = s.doc("transfer", [line], warehouse=one, to_warehouse=two)
        for staff in (s.staff("manager", scopes={"stores": [a]}, store=a), s.staff("manager", warehouses=[one])):
            for action in ("unapprove", "void"):
                with self.subTest(staff.account, action=action):
                    with self.assertRaises(Fail) as problem:
                        s.act(doc, action, who=staff)
                    self.assertEqual(problem.exception.status, 403)
                    self.assertFalse(staff.get(f"/docs/{doc}")["can"][action])
                    self.assertEqual(s.get("/stock/serials", q="K355")["rows"][0]["warehouse"], two)
                    self.assertEqual(s.stock(p)[2], {s.wh: 0, self.to: 0, one: 0, two: 1})
        s.act(doc, "unapprove", who=s.staff("manager", warehouses=[one, two]))
        self.assertEqual(s.get("/stock/serials", q="K355")["rows"][0]["warehouse"], one)
        self.assertEqual(s.stock(p)[2], {s.wh: 0, self.to: 0, one: 1, two: 0})

    def test_undo_last_cost_includes_invisible_purchase_skips_reversed(self):
        s = self.s
        v = s.party("supplier")
        p = s.product(buy_price=7)
        s.doc("purchase", [(p, 1, 11)], party=v)
        other = s.doc("stock_in", [(p, 1, 21)], reason="other")
        s.act(other, "unapprove")
        s.act(other, "approve")
        s.act(other, "unapprove")
        worker = s.staff("manager", scopes={"suppliers": []})
        current = s.doc("stock_in", [(p, 1, 18)], reason="other")
        self.assertEqual(worker.get("/docs", type="purchase")["count"], 0)
        s.act(current, "unapprove", who=worker)
        self.assertEqual(rows("SELECT last FROM product_cost WHERE company=$1 AND product=$2", s.id, p)[0]["last"], 11)

    def test_return_last_batch_requires_secondary_balance(self):
        s = self.s
        p = s.product("散茶", batched=True, secondary_unit="克")
        v = s.party("supplier")
        row = dict(product=p, qty=10, price=3, batch="A", secondary=100)
        buy = s.doc("purchase", [dict(row, expires=self.future)], party=v)
        s.doc("sale", [dict(row, qty=7, secondary=71)], party=self.client)
        with self.assertRaisesRegex(Fail, "副数量"):
            s.doc("purchase_return", [dict(row, qty=3, secondary=28, src_line=1)], src=buy, party=v)
        ret = s.doc("purchase_return", [dict(row, qty=3, secondary=29, src_line=1)], src=buy, party=v)
        self.assertEqual(D(s.get("/stock", warehouse=s.wh)["rows"][0]["secondary"]), 0)
        s.act(ret, "unapprove")
        self.assertEqual(D(s.get("/stock", warehouse=s.wh)["rows"][0]["secondary"]), 29)

    def test_opposite_orders_race_for_same_lots_and_serials(self):
        s = self.s
        a, b = [s.product(name, serialized=True, batched=True) for name in ("蓝件", "白件")]
        kit = s.product("套件")
        items = [dict(product=p, batch="LOT", qty=2, serials=[code+"2", code+"1"])
                 for p, code in [(a, "A"), (b, "B")]]
        s.doc("stock_in", [dict(x, price=10, expires=self.future) for x in items], reason="opening")
        drafts = [
            s.doc("transfer", items, to_warehouse=self.to, approve=False),
            s.doc("sale", [dict(x, price=20, serials=x["serials"][::-1]) for x in reversed(items)],
                  party=self.client, approve=False),
            s.doc("assemble", [*reversed(items), dict(product=kit, qty=1, output=True)], approve=False),
        ]
        clients = [s, Client().login(s.phone), Client().login(s.phone)]
        start = Barrier(len(drafts), timeout=10)

        def approve(ref, who):
            start.wait()
            try:
                s.act(ref, "approve", who=who)
                return ref
            except Fail as err:
                self.assertEqual(err.status, 409, err)
                return None

        with ThreadPoolExecutor(len(drafts)) as pool:
            winners = [ref for ref in pool.map(approve, drafts, clients) if ref]
        self.assertEqual(len(winners), 1)
        for p in (a, b):
            self.assertEqual(s.stock(p)[2].get(s.wh, 0), 0)
        s.act(winners[0], "unapprove")
        for p in (a, b):
            self.assertEqual(s.stock(p)[:2], (2, 20))
        self.assertEqual(s.get("/stock/serials", state="in")["count"], 4)

    def test_serial_replay_and_race(self):
        s = self.s
        p = s.product("相机", serialized=True)
        line = dict(product=p, qty=1, serials=["A"])
        key = uuid.uuid4().hex
        ids = self.race(lambda c: s.doc("stock_in", [line], reason="opening", who=c, key=key))
        self.assertEqual(ids[0], ids[1])
        self.assertEqual(s.stock(p)[0], 1)
        self.assertEqual(self.race(lambda c: s.doc("sale", [line], party=self.client, who=c)).count(409), 1)
        with self.assertRaises(Fail):
            s.doc("stock_in", [dict(product=p, qty=2, serials=["B", "B"])], reason="other")
        self.assertEqual(s.staff().get("/stock/serials", state="sold")["count"], 0)
        self.assertEqual(Shop().get("/stock/serials")["count"], 0)
        with self.assertRaises(Fail):
            s.doc("stock_in", [line], reason="opening", who=s.staff())

    def test_scoped_stock_rounding_and_flow_filters(self):
        from .test_sheets import table

        s = self.s
        stock = [dict(warehouse=s.wh, qty=1, price=1), dict(warehouse=self.to, qty=2, price="0.5")]
        p, _ = (s.product(name, opening=stock) for name in ("钢笔", "毛笔"))
        viewer = s.staff("manager", scopes={"stock": [s.wh]}, see_cost=True)
        with self.subTest("分仓金额逐品舍入"):
            self.assertEqual(D(viewer.get("/stock")["value"]), D("1.34"))
            self.assertEqual(D(viewer.get("/home")["stock_value"]), D("1.34"))
        with self.subTest("收发存日期"):
            with self.assertRaisesRegex(Fail, "起止日期"):
                s.get("/reports/flow", since=self.future, until=s.today)
        order = s.doc("transfer", [(p, 1)], to_warehouse=self.to)
        sale = s.doc("sale", [(p, 1, 2)], party=self.client, warehouse=self.to)
        with self.subTest("多类型导出保留调入仓库"):
            header, *rows = table(s.get("/export/docs", type="sale,transfer"))
            column = header.index("调入仓库")
            values = {r[0]: r[column] for r in rows}
            self.assertEqual(values[s.get(f"/docs/{order}")["no"]], "北仓")
            self.assertFalse(values[s.get(f"/docs/{sale}")["no"]])
        limited = s.staff("manager", scopes={"employees": []})
        with self.assertRaises(Fail) as err:
            limited.get(f"/docs/{sale}")
        self.assertEqual(err.exception.status, 403)

    def test_unbatched_secondary_clears_with_its_location(self):
        s = self.s
        p = s.product("钢材", secondary_unit="千克")
        q = dict(product=p, qty=3, secondary=7)
        s.doc("stock_in", [dict(q, price=5)], reason="opening")
        with self.assertRaisesRegex(Fail, "副数量只有") as message:
            s.doc("stock_out", [dict(q, secondary=9)], reason="loss")
        self.assertNotIn("批号", str(message.exception))
        with self.assertRaisesRegex(Fail, "副数量"):
            s.doc("stock_out", [dict(product=p, qty=3)], reason="loss")
        with self.assertRaisesRegex(Fail, "副数量"):
            s.doc("transfer", [dict(q, secondary=6)], to_warehouse=self.to)
        self.assertEqual(s.stock(p)[0], 3)
        self.assertEqual(D(s.get("/stock")["rows"][0]["secondary"]), 7)
        ref = s.doc("transfer", [q], to_warehouse=self.to)
        self.assertEqual(D(s.get("/stock", warehouse=self.to)["rows"][0]["secondary"]), 7)
        s.act(ref, "unapprove")
        self.assertEqual(D(s.get("/stock", warehouse=s.wh)["rows"][0]["secondary"]), 7)

    def test_secondary_and_batch_count(self):
        s = self.s
        p = s.product("钢材", batched=True, secondary_unit="千克")
        for b in "AB":
            s.doc("stock_in", [dict(product=p, batch=b, qty=3, expires=self.future, price=7, secondary="4.5")], reason="opening")
        d = s.doc("transfer", [dict(product=p, qty=4, secondary="5.5")], to_warehouse=self.to)
        self.assertEqual(D(s.get("/stock", warehouse=self.to)["rows"][0]["secondary"]), D("5.5"))
        exact = s.get("/stock/expiring", warehouse=s.wh, product=p, batch="A", state="all", include_zero=True, size=1)
        self.assertEqual([(r["batch"], D(r["qty"])) for r in exact["rows"]], [("A", 0)])
        self.assertEqual(s.get("/stock/expiring", batch="B", warehouse=self.to, size=1)["count"], 1)
        self.assertEqual(s.get("/stock/expiring", batch="%", warehouse=self.to)["count"], 0)
        parts = s.get("/stock/expiring", warehouse=self.to)["rows"]
        self.assertEqual({r["batch"]: D(r["secondary"]) for r in parts}, {"A": D("4.5"), "B": 1})
        s.act(d, "void")
        self.assertEqual(D(s.get("/stock")["rows"][0]["secondary"]), 9)
        with self.assertRaises(Fail):
            s.doc("stock_out", [dict(product=p, qty=1, secondary=10)], reason="loss")
        self.assertEqual(s.stock(p)[0], 6)

    def test_conversion_value_and_idempotence(self):
        s = self.s
        a, b, c = (s.product(n) for n in "甲乙丙")
        s.doc("stock_in", [(a, 4, 2), (b, 2, 3)], reason="other")
        items = [(a, 4), (b, 2), dict(product=c, qty=2, output=True)]
        key = uuid.uuid4().hex
        d = s.doc("assemble", items, key=key)
        self.assertEqual(d, s.doc("assemble", items, key=key))
        self.assertEqual(s.stock(c)[:2], (2, 14))
        self.assertEqual(s.stock(a)[:2], (0, 0))
        parts = [(c, 2), dict(product=a, qty=4, output=True, weight=8), dict(product=b, qty=2, output=True, weight=6)]
        results = self.race(lambda who: s.doc("disassemble", parts, who=who))
        self.assertEqual(results.count(409), 1)
        self.assertEqual([s.stock(i)[1] for i in (a, b, c)], [8, 6, 0])
        s.act(max(results), "unapprove")
        s.act(d, "unapprove")
        self.assertEqual(s.stock(a)[:2], (4, 8))
        with self.assertRaises(Fail):
            s.doc("assemble", items, who=s.staff())
        with self.assertRaises(Fail):
            s.doc("assemble", [(a, 2), dict(product=a, qty=3, output=True)])

    def test_count_all_lots_secondary(self):
        s = self.s
        p = s.product("分批称重", batched=True, secondary_unit="公斤")
        goods = [dict(product=p, qty=3, batch=b, price=1, expires=self.future, secondary=4) for b in "AB"]
        s.doc("stock_in", goods, reason="opening")
        counted = [l | dict(qty=2, secondary=3) for l in goods]
        one = s.doc("count", counted[:1])
        after = s.get("/stock/expiring", min_days=28, max_days=31)
        self.assertEqual({r["batch"]: (D(r["qty"]), D(r["secondary"])) for r in after["rows"]}, {"A": (2, 3), "B": (3, 4)})
        self.assertEqual(s.get("/stock/expiring", max_days=28)["count"], 0)
        self.assertEqual(s.get("/home/reminders")["counts"]["/stock/lots"], 2)
        limited = s.staff("keeper", warehouses=[self.to])
        self.assertNotIn("/stock/lots", limited.get("/home/reminders")["counts"])
        s.act(one, "unapprove")
        ref = s.doc("count", counted, approve=False)
        for d in (s.get(f"/docs/{ref}"), s.act(ref, "approve")):
            self.assertEqual([D(x["book"]) for x in d["lines"]], [3, 3])
            self.assertEqual([D(x["secondary_book"]) for x in d["lines"]], [4, 4])
        self.assertEqual(s.stock(p)[0], 4)
        self.assertEqual(D(s.get("/stock")["rows"][0]["secondary"]), 6)
        s.act(ref, "unapprove")
        self.assertEqual(D(s.get("/stock")["rows"][0]["secondary"]), 8)

    def test_serial_count_during_transfer(self):
        s = self.s
        p = s.product("照相机", serialized=True)
        initial = dict(product=p, qty=2, serials=["A", "B"], price=3)
        s.doc("stock_in", [initial], reason="opening")
        each = dict(product=p, qty=1, serials=["A"])
        draft = s.doc("count", [each], approve=False)
        s.doc("transfer", [each | dict(serials=["B"])], to_warehouse=self.to)
        with self.assertRaisesRegex(Fail, "盘点期间串码有变动"):
            s.act(draft, "approve")
        counted = s.doc("count", [each | dict(serials=["C"])])
        self.assertEqual(s.get("/stock/serials", q="C", state="in")["count"], 1)
        s.act(counted, "unapprove")
        self.assertEqual(s.get("/stock/serials", state="in")["count"], 2)
        s.act(counted, "approve")
        self.assertEqual(s.get("/stock/serials", state="out", q="A")["count"], 1)
        s.act(counted, "unapprove")
        s.doc("transfer", [each], to_warehouse=self.to)
        with self.assertRaisesRegex(Fail, "盘点期间串码有变动"):
            s.act(counted, "approve")

    def test_pending_in_view_uses_whole_authorized_location(self):
        from .test_sheets import table

        s, wh = self.s, self.s.wh
        p = s.product("柜台茶", opening=[dict(warehouse=wh, qty=10, price=2)])
        more = s.party(name="可见客户")
        account = s.funds["现金"]
        doc = s.doc("sale_order", [dict(product=p, qty=8, price=6, warehouse=wh),
                                   dict(product=p, qty=5, price=6, warehouse=self.to)],
                    party=self.client, paid=1, paid_fund=account)
        seller = s.staff("keeper", warehouses=[wh])
        for scope in (dict(warehouses=[wh]), dict(scopes={"employees": [seller.account]}),
                      dict(scopes={"customers": [more]}), dict(scopes={"funds": []})):
            with self.subTest(scope):
                s.put(f"/members/{seller.account}", dict(name="柜台", role="keeper",
                      perms=["stock.view", "sale.view"], **scope))
                self.assertEqual(seller.get("/docs", type="sale_order")["count"], 0)
                with self.assertRaises(Fail):
                    seller.get(f"/docs/{doc}")
                item = seller.get("/stock", warehouse=wh)["rows"][0]
                self.assertEqual([D(item[k]) for k in ("qty", "pending_out", "available")], [10, 8, 2])
                self.assertEqual([x["id"] for x in item["parts"]], [wh])
                self.assertNotIn("cost", item)
                self.assertEqual(list(table(seller.get("/export/stock", warehouse=wh))[1][-3:]), [0, 8, 2])
                if "warehouses" in scope:
                    self.assertEqual(D(seller.get("/stock")["rows"][0]["pending_out"]), 8)
                    self.assertFalse(seller.get("/stock", warehouse=self.to)["rows"][0]["parts"])
        s.act(doc, "unapprove")
        self.assertEqual(D(seller.get("/stock")["rows"][0]["pending_out"]), 0)

    def test_pending_drafts_across_stores_and_warehouses(self):
        s = self.s
        a, b = [s.post("/stores", dict(name=n))["id"] for n in ("东店", "西店")]
        east, west = [s.post("/warehouses", dict(name="仓" + str(store), store=store))["id"] for store in (a, b)]
        p = s.product(opening=[dict(warehouse=h, qty=20, price=2) for h in (east, west)])
        s.doc("transfer", [(p, 3)], warehouse=east, to_warehouse=west, approve=False)
        s.doc("sale", [dict(product=p, qty=2, price=6, warehouse=east),
                       dict(product=p, qty=4, price=6, warehouse=west)],
              warehouse=east, party=self.client, approve=False)
        watcher = s.staff("keeper", store=b, scopes={"stores": [b]})
        for kind in ("transfer", "sale"):
            self.assertEqual(watcher.get("/docs", type=kind)["count"], 0)
        for query in ({}, {"warehouses": f"{east},{west}"}, {"warehouse": west}):
            item = watcher.get("/stock", **query)["rows"][0]
            self.assertEqual([D(item[k]) for k in ("qty", "pending_in", "pending_out", "available")], [20, 3, 4, 16])
            self.assertEqual([x["id"] for x in item["parts"]], [west])
        self.assertFalse(watcher.get("/stock", warehouse=east)["rows"][0]["parts"])
        s.put(f"/members/{watcher.account}", dict(name="西仓", role="keeper", perms=["stock.view"],
              scopes={"stock": [east], "transfer": [west]}))
        item = watcher.get("/stock")["rows"][0]
        self.assertEqual([D(item[k]) for k in ("qty", "pending_in", "pending_out", "available")], [20, 0, 5, 15])

    def test_pending_and_warehouse(self):
        s = self.s
        p = s.product("衣服", brand="京", location="C-2", attributes={"颜色": "白"})
        supplier = s.party("supplier")
        s.doc("purchase_order", [(p, 12, 4)], party=supplier)
        s.doc("sale_order", [(p, 7, 6)], party=self.client)
        s.doc("stock_in", [(p, 4, 3)], reason="opening")
        s.doc("sale", [(p, 1, 7)], approve=False, party=self.client)
        item = s.get("/stock", location="C", brand="京", attribute="白")["rows"][0]
        self.assertEqual([D(item[f]) for f in ("qty", "pending_in", "pending_out", "available")], [4, 12, 8, -4])
        # 可用量要扣除授权仓库内同事占用的库存，但不给出同事的单号或客户。
        me = s.staff("sales", own_only=True, perms=["stock.view", "sale.view"])
        self.assertEqual(D(me.get("/stock")["rows"][0]["available"]), -4)
        self.assertEqual(me.get("/docs", type="sale_order")["count"], 0)
        self.assertFalse(s.get("/stock", attribute="绿")["rows"])
        self.assertEqual(D(s.get("/stock", warehouse=self.to)["rows"][0]["pending_out"]), 0)
        s.doc("purchase", [dict(product=p, qty=1, price=2, warehouse=self.to)], party=supplier)
        self.assertEqual(s.get("/docs", type="purchase", warehouse=self.to)["count"], 1)
        self.assertEqual(s.stock(p)[0], 5)
        transfer = s.doc("transfer", [(p, 2)], to_warehouse=self.to, approve=False)
        item = s.get("/stock")["rows"][0]
        by_wh = {x["id"]: x for x in item["parts"]}
        self.assertEqual([D(by_wh[self.to][k]) for k in ("pending_in", "pending_out")], [2, 0])
        self.assertEqual(D(by_wh[s.wh]["available"]), -6)
        self.assertEqual(sum(D(t["value"]) for t in item["parts"]), D(item["value"]))
        s.act(transfer, "approve")
        no = s.get(f"/docs/{transfer}")["no"]
        self.assertEqual(s.get("/stock/moves", employee=s.account, q=no)["count"], 2)
        self.assertEqual(s.get("/stock/moves", employee=-1, q=no)["count"], 0)
