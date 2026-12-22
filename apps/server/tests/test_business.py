"""开单辅助、参数与单号。"""

import unittest
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal as D

from .support import Client, Fail, Shop, check


class Business(unittest.TestCase):
    def setUp(self):
        self.s = Shop()
        self.addCleanup(check, self, self.s.id)

    def test_extended_precision_turn_and_roundtrip(self):
        s, qty, price = self.s, "2.12345678", "10.12345678"
        with self.assertRaises(Fail):
            s.product(trade_price=price)
        s.put("/settings", dict(price_decimals=8, qty_decimals=8, price_memory=True))
        goods = s.product(trade_price=price, units=[dict(name="对", factor=2)], opening=[dict(warehouse=s.wh, qty=qty, price=price)])
        self.assertEqual(s.stock(goods)[0], D(qty))
        customer = s.party()
        row = dict(product=goods, qty=qty, price=price)
        for key in ("price", "qty"):
            with self.assertRaises(Fail):
                s.doc("sale", [dict(row, **{key: "1.000000001"})], party=customer)
        order = s.doc("sale_order", [row], party=customer)
        s.doc("sale", [dict(row, qty=1, src_line=1)], party=customer, src=order)
        s.put("/settings", dict(price_decimals=2, qty_decimals=2))
        turn = s.get(f"/docs/{order}/turn", to="sale")["lines"][0]
        self.assertEqual((D(turn["qty"]), D(turn["price"])), (D("1.12345678"), D(price)))
        sale = s.doc("sale", [turn], party=customer, src=order)
        self.assertEqual((s.stock(goods)[0], D(s.get(f"/docs/{sale}")["total"])), (0, D("11.37")))
        s.doc("sale_return", [dict(row, qty=1, src_line=1)], party=customer, src=sale)
        rest = s.get(f"/docs/{sale}/turn", to="sale_return")["lines"][0]
        self.assertEqual(D(rest["qty"]), D("0.12345678"))
        last = s.doc("sale_return", [rest], party=customer, src=sale)
        self.assertEqual(s.stock(goods)[0], D("1.12345678"))
        s.act(last, "unapprove")
        self.assertEqual(s.stock(goods)[0], 1)
        s.act(last, "approve")
        self.assertEqual(s.stock(goods)[0], D("1.12345678"))
        prod = s.get(f"/products/{goods}")
        s.put(f"/products/{goods}", dict(prod, note="降低录入精度后仍可改备注"))
        self.assertEqual(D(s.get(f"/products/{goods}")["trade_price"]), D(price))
        self.assertEqual(D(s.get("/products", party=customer, kind="sale")["rows"][0]["last_price"]["瓶"]), D("10.12"))

    def test_unchanged_draft_and_staff_price(self):
        s = self.s
        s.put("/settings", dict(price_decimals=8, qty_decimals=8))
        p, c = s.product(trade_price="10.12345678", units=[dict(name="双", factor=2)]), s.party()
        row = dict(product=p, qty="1.00000001", price="10.12345678")
        d = s.doc("sale", [row], party=c, approve=False)
        s.put("/settings", dict(price_decimals=2, qty_decimals=2))
        body = dict(key="saved-precision", type="sale", version=1, warehouse=s.wh, party=c, lines=[row])
        for k in ("price", "qty"):
            with self.assertRaisesRegex(Fail, "最多 2 位"):
                s.put(f"/docs/{d}", dict(body, lines=[dict(row, **{k: "1.001"})]))
        s.put(f"/docs/{d}", dict(body, note="只改备注"))
        self.assertEqual(D(s.get(f"/docs/{d}")["lines"][0]["qty"]), D(row["qty"]))
        seller = s.staff()
        s.doc("sale", [(p, 1, "10.12"), dict(product=p, qty=1, price="20.25", unit="双")], who=seller, party=c, approve=False)
        with self.assertRaisesRegex(Fail, "改价"):
            s.doc("sale", [(p, 1, "10.11")], who=seller, party=c, approve=False)

    def test_match(self):
        s = self.s
        a = s.product("矿泉水", units=[dict(name="箱", factor=12, barcode="6901234567890")])
        b = s.product("纯牛奶")
        s.product("红茶", spec="甲")
        s.product("红茶", spec="乙")
        data = s.post("/recognize", dict(text="矿泉水 2箱，纯牛乃 ×3瓶；椰汁2瓶\n6901234567890 5\n红茶一瓶"))["rows"]
        self.assertEqual([x["state"] for x in data], ["exact", "similar", "none", "exact", "similar"])
        self.assertEqual([(D(x["qty"]), x["unit"]) for x in data[:2]], [(2, "箱"), (3, "瓶")])
        self.assertEqual([x["options"][0]["id"] for x in (data[0], data[1], data[3])], [a, b, a])
        self.assertEqual(data[3]["unit"], "箱")
        self.assertEqual(len(data[4]["options"]), 2)
        self.assertEqual(s.get("/docs", type="sale")["count"], 0)
        self.assertEqual(Shop().post("/recognize", dict(text="纯牛奶 1"))["rows"][0]["options"], [])
        with self.assertRaises(Fail):
            s.staff("keeper").post("/recognize", dict(text="矿泉水1瓶"))

    def test_match_ambiguous_and_quantity(self):
        s = self.s
        s.product("果汁", units=[dict(name="箱", factor=12, barcode="U17017")])
        named = s.product("三只松鼠", unit="袋")
        row = s.post("/recognize", dict(text="三只松鼠 2袋"))["rows"][0]
        self.assertEqual((row["state"], row["options"][0]["id"], D(row["qty"]), row["unit"]), ("exact", named, 2, "袋"))
        s.product("型号2026")
        s.product("甲乙甲乙")
        s.product("蓝莓")
        s.product("蓝莓2")
        text = (
            "果汁十二瓶、二十五箱果汁、U17017 3瓶、u17017、型号2026、型号2026 2、蓝莓2、果汁1000000000瓶、甲乙甲乙甲乙、果汁1.5瓶"
        )
        rows = s.post("/recognize", dict(text=text))["rows"]
        self.assertEqual([(D(x["qty"]), x["unit"]) for x in rows[:2]], [(12, "瓶"), (25, "箱")])
        self.assertEqual([r["state"] for r in rows[:7]], ["exact", "exact", "similar", "exact", "exact", "exact", "similar"])
        self.assertEqual(rows[3]["unit"], "箱")
        self.assertEqual([D(rows[i]["qty"]) for i in (3, 4, 5, 9)], [1, 1, 2, D("1.5")])
        self.assertNotEqual(rows[7]["state"], "exact")
        self.assertEqual(rows[8]["state"], "similar")
        s.put("/settings", dict(duplicate_barcode=True))
        s.product("橙汁", barcode="U17017")
        self.assertEqual(s.post("/recognize", dict(text="U17017"))["rows"][0]["state"], "similar")
        for text in ("牛奶" + " " * 4800 + "瓶", "红茶1箱，" * 51):
            with self.assertRaises(Fail):
                s.post("/recognize", dict(text=text))

    def test_number_fields_and_logs(self):
        s = self.s
        p, c = s.product(), s.party()
        with self.assertRaises(Fail):
            s.put("/settings", dict(fields={"qty": dict(hidden=True)}))
        with self.assertRaises(Fail):
            s.put("/settings", dict(numbers={"sale": dict(prefix="坏", stamp="none", reset=True)}))
        rule = dict(prefix="TEST", stamp="month", digits=5, reset=True)
        values = dict(
            numbers={"sale_order": rule}, fields={"qty": dict(label="订货量"), "note": dict(hidden=True)}, qty_decimals=2
        )
        s.put("/settings", values)
        for x in ("qty", "note"):
            self.assertIn(x, s.get("/me")["company"]["settings"]["fields"])
        preview = s.post("/settings/preview", rule)["sample"]
        prefix = "TEST" + s.today[:7].replace("-", "") + "-"
        self.assertEqual(preview, prefix + "00001")
        clients = [Client().login(s.phone) for i in range(6)]
        with ThreadPoolExecutor(6) as pool:
            ids = list(pool.map(lambda who: s.doc("sale_order", [(p, 2, 1)], party=c, who=who), clients))
        self.assertEqual({s.get(f"/docs/{i}")["no"] for i in ids}, {prefix + f"{i:05}" for i in range(1, 7)})
        self.assertGreater(s.get("/logs", account=s.account, q="审核", since=s.today, until=s.today)["count"], 0)
        with self.assertRaises(Fail):
            s.doc("sale", [(p, "1.001", 9)], party=c, approve=False)
        with self.assertRaises(Fail):
            s.staff().put("/settings", values)

    def test_home_permissions_and_serial_search(self):
        s = self.s
        p = s.product(serialized=True)
        d = s.doc("stock_in", [dict(product=p, qty=2, price=3, serials=["X9", "Y9"])], reason="opening")
        self.assertEqual(s.get("/docs", type="stock_in", serial="X9")["rows"][0]["id"], d)
        self.assertEqual(s.get("/docs", type="stock_in", serial="Q")["count"], 0)
        self.assertEqual(D(s.get("/home")["stock_qty"]), 2)
        self.assertNotIn("stock_value", s.staff("keeper").get("/home"))

    def test_cross_kind_number_switch(self):
        s = self.s
        p, c = s.product(), s.party()
        def number(kind):
            d = s.doc(kind, [(p, 1, 10)], party=c, approve=False)
            return s.get(f"/docs/{d}")["no"]

        first = number("sale")
        rule = dict(prefix="XS", stamp="short", digits=3, reset=True)
        for name, prefix in (("sale_order", "XS"), ("sale_retail", "XD"), ("income", "SK"), ("voucher_pay", "SKD")):
            with self.subTest(name=name), self.assertRaisesRegex(Fail, "前缀"):
                s.put("/settings", dict(numbers={name: rule | dict(prefix=prefix)}))
        s.put("/settings", dict(numbers={"sale": rule | dict(prefix="PF"), "sale_order": rule}))
        with ThreadPoolExecutor(max_workers=4) as workers:
            values = list(workers.map(number, ["sale_order"] * 6))
        self.assertEqual(sorted(values), [first[:-3] + f"{n:03d}" for n in range(2, 8)])
        s.put("/settings", dict(numbers={}))
        self.assertEqual(number("sale"), first[:-3] + "008")

    def test_same_series_and_rule_change(self):
        s = self.s
        p, c = s.product(), s.party(level="retail")

        def issue(**kw):
            doc = s.doc("sale", [(p, 1, 1)], party=c, approve=False, **kw)
            return s.get(f"/docs/{doc}")["no"]

        original = issue()
        rule = dict(prefix="XS", stamp="short", digits=3, reset=False)
        s.put("/settings", dict(numbers={"sale": rule, "sale_retail": rule}))
        self.assertEqual(issue(), original[:-3] + "002")
        self.assertEqual(issue(price_level="trade"), original[:-3] + "003")
        s.put("/settings", dict(numbers={"sale": rule | dict(reset=True)}))
        self.assertEqual(issue(), original[:-3] + "004")
        s.put("/settings", dict(numbers={}))
        self.assertEqual(issue(), original[:-3] + "005")
        rule = dict(prefix="LS", stamp="none", reset=False, digits=4, by_customer=True)
        s.put("/settings", dict(numbers={"sale_retail": rule}))
        self.assertEqual(issue(), f"LS-{c}-0001")
        self.assertEqual(issue(price_level="trade"), original[:-3] + "006")
        for key in ("x.y", "goods.unit", "sale.product", "sale.qty", "sale.secondary", "debt.note"):
            with self.assertRaises(Fail):
                s.put("/settings", dict(fields={key: dict(hidden=True)}))
        s.put("/settings", dict(fields={"sale.note": dict(label="交货说明"), "purchase.invoice": dict(hidden=True)}))
        self.assertEqual(s.get("/me")["company"]["settings"]["fields"]["sale.note"]["label"], "交货说明")

    def test_trace_preferences(self):
        s = self.s
        old = s.product("旧货", batched=True)
        s.put("/settings", dict(require_expiry=False))
        p = s.product("新货", batched=True)
        line = dict(product=p, qty=5, batch="A", price=10)
        with self.assertRaises(Fail):
            s.doc("stock_in", [line | dict(product=old)], reason="opening")
        s.doc("stock_in", [line], reason="opening")
        self.assertEqual(s.get("/stock/expiring", days=365)["rows"], [])
        s.put("/settings", dict(batch_enabled=False, secondary_enabled=False, serial_enabled=False, auto_lots=False))
        for kw in (dict(batched=True), dict(serialized=True), dict(secondary_unit="公斤")):
            with self.assertRaises(Fail):
                s.product(**kw)
        with self.assertRaises(Fail):
            s.doc("stock_out", [(p, 1)], reason="other")
        ref = s.doc("stock_out", [line | dict(qty=2)], reason="other")
        self.assertEqual(s.stock(p)[0], 3)
        s.act(ref, "unapprove")
        self.assertEqual(s.stock(p)[0], 5)
        s.put("/settings", dict(auto_lots=True))
        s.doc("stock_out", [(p, 1)], reason="other")
        self.assertEqual(s.stock(p)[0], 4)

    def test_duplicate_settings(self):
        s = self.s
        s.party(name="甲")
        with self.assertRaises(Fail):
            s.party(name="甲")
        a = s.product("饮品", spec="紫", barcode="ABC")
        s.put("/settings", dict(duplicate_customer=True, duplicate_goods=False, duplicate_barcode=True))
        with self.assertRaises(Fail):
            s.product("饮品", spec="紫")
        b = s.product("饮品", spec="绿", units=[dict(name="箱", factor=10, barcode="ABC")])
        self.assertEqual({r["id"] for r in s.get("/products", code="ABC")["rows"]}, {a, b})
        s.party(name="甲", phone="1234567")
        self.assertEqual(s.get("/parties", kind="customer", q="甲")["count"], 2)
        with self.assertRaises(Fail):
            s.product("同一个商品", barcode="DEF", units=[dict(name="箱", factor=5, barcode="DEF")])
        s.put("/settings", dict(duplicate_goods=True))
        same = s.product("饮品", spec="紫", barcode="OTHER")
        s.put("/settings", dict(duplicate_barcode=False, duplicate_goods=False))
        for pid in (a, b, same):
            path = f"/products/{pid}"
            s.put(path, {**s.get(path), "note": "保留原编码改备注"})
            self.assertEqual(s.get(path)["note"], "保留原编码改备注")
        path = f"/products/{same}"
        for patch in (dict(spec="绿"), dict(barcode="ABC"), dict(units=[dict(name="箱", factor=10, barcode="ABC")])):
            with self.assertRaises(Fail) as err:
                s.put(path, {**s.get(path), **patch})
            self.assertEqual(err.exception.status, 409)
        with self.assertRaises(Fail):
            s.product(barcode="ABC")

        def create(params):
            u = Client().login(s.phone)
            try:
                return u.post("/products", params)["id"]
            except Fail as e:
                return e.status

        with ThreadPoolExecutor(2) as pool:
            out = list(
                pool.map(
                    create,
                    [dict(name="产品A", barcode="XXX"), dict(name="产品B", units=[dict(name="袋", factor=3, barcode="XXX")])],
                )
            )
        self.assertEqual(out.count(409), 1)

    def test_preparer_and_author_are_independent(self):
        s = self.s
        staff = s.staff("buyer")
        other = s.staff("sales")
        p = s.product("礼盒", trade_price=30, opening=[dict(warehouse=s.wh, qty=4, price=8)])
        c = s.party()
        order = dict(type="sale", party=c, lines=[(p, 1, 30)], prepared_by=staff.account)
        with self.assertRaises(Fail) as error:
            s.doc(**order)
        self.assertEqual(error.exception.status, 403)
        s.put("/settings", dict(choose_preparer=True))
        allowed = ["sale.view", "sale.edit", "doc.assign"]
        scoped = s.staff("sales", perms=allowed, scopes={"employees": [s.account]}, own_only=False)
        own = s.staff("sales", perms=allowed, own_only=True)
        for person in (other, scoped, own):
            with self.assertRaises(Fail) as error:
                s.doc(**order, who=person, approve=False)
            self.assertEqual(error.exception.status, 403)
        ref = s.doc(**order)
        record = s.get(f"/docs/{ref}")
        self.assertEqual((record["maker"], record["entered_by_name"]), (s.account, "老板"))
        self.assertEqual((record["prepared_by"], record["maker_name"]), (staff.account, "buyer"))
        self.assertEqual(s.get("/docs", type="sale", employee=staff.account)["rows"][0]["id"], ref)
        self.assertEqual(s.get("/docs", type="sale", employee=s.account)["count"], 0)
        lines = s.get("/reports/sales", group="employee", since=s.today, until=s.today)["rows"]
        self.assertEqual([(r["name"], D(r["amount"])) for r in lines], [("buyer", 30)])
        self.assertEqual(scoped.get("/docs", type="sale")["count"], 0)
        logs = s.get("/logs", q=record["no"], account=s.account)["rows"]
        self.assertTrue(any(r["name"] == "老板" and "制单职员" in r["detail"] for r in logs))
        self.assertFalse(s.get("/logs", q=record["no"], account=staff.account)["rows"])
        with self.assertRaises(Fail):
            s.doc(**{**order, "prepared_by": Shop().account})
        s.act(ref, "unapprove")
        s.put("/settings", dict(choose_preparer=False))
        body = dict(type="sale", key="preparer-retain", party=c, warehouse=s.wh, lines=[dict(product=p, qty=2, price=30)])
        path = f"/docs/{ref}"
        s.put(path, body)
        self.assertEqual(s.get(path)["prepared_by"], staff.account)
        with self.assertRaises(Fail):
            s.put(path, dict(body, prepared_by=None))

    def test_auto_review_per_type(self):
        s = self.s
        p = s.product("茶", trade_price=2)
        c, v = s.party(), s.party("supplier")
        user = s.staff(perms=["sale.view", "sale.edit", "buy.view", "buy.edit"], own_only=False)
        s.put("/settings", dict(auto_approve=False, sale_review="manual", purchase_review="auto"))
        s.doc("purchase", [(p, 5, 1)], who=user, party=v)
        with self.assertRaises(Fail):
            s.doc("sale", [(p, 1, 2)], who=user, party=c)
        s.put("/settings", dict(auto_approve=True, sale_review="auto", purchase_review="manual"))
        with self.assertRaises(Fail):
            s.doc("purchase", [(p, 2, 1)], who=user, party=v)
        s.doc("sale", [(p, 1, 2)], who=user, party=c)
        self.assertEqual(s.stock(p)[0], 4)
