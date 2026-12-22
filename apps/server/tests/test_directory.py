"""业务基础资料、组合建档、独立业务员和按对象授权。"""

import unittest
from decimal import Decimal as D

from .support import Fail, Shop, check, rows as db_rows


class Directory(unittest.TestCase):
    def setUp(self):
        self.s = Shop()
        self.addCleanup(check, self, self.s.id)

    def test_stores_people_and_shipping(self):
        s = self.s
        store = s.post("/stores", {"name": "中山店", "bank": "甲行", "tax_id": "810"})["id"]
        rep = s.post("/salespeople", {"name": "华南代理", "store": store})["id"]
        self.assertLess(rep, 0)
        s.put(f"/warehouses/{s.wh}", {"name": "一仓", "store": store, "is_default": True})
        self.assertEqual(s.get("/warehouses")["rows"][0]["store"], store)
        profile = {
            "group": "企业",
            "tax_id": "123",
            "bank": "乙行",
            "addresses": [{"address": "中山路"}, {"address": "南湖", "default": True}],
        }
        p = s.party(salesman=rep, profile=profile, is_default=True)
        self.assertFalse(s.get(f"/parties/{s.walkin}")["is_default"])
        self.assertTrue(s.get("/parties", kind="customer", group="企业")["rows"][0]["is_default"])
        v = s.party("supplier", profile={"group": "批发", "bank": "甲行"}, is_default=True)
        self.assertEqual(s.get(f"/parties/{v}")["profile"]["bank"], "甲行")
        sku = s.product(opening=[dict(warehouse=s.wh, qty=10, price=1)])
        ref = s.doc("sale", [(sku, 2, 8)], party=p, paid=16)
        s.put(f"/parties/{p}", dict(kind="customer", name="新名字", profile={}))
        bill = s.get(f"/docs/{ref}")
        self.assertEqual((bill["salesman_name"], bill["address"], bill["store"]), ("华南代理", "南湖", store))
        stats = s.get("/reports/sales", since=s.today, until=s.today, group="salesman")
        self.assertEqual(stats["rows"][0]["name"], "华南代理")
        with self.assertRaises(Fail):
            s.post("/stores", dict(name="中山店"))
        with self.assertRaises(Fail):
            s.doc("sale", [(sku, 1, 3)], salesman=Shop().account + 10000, party=p)

    def test_dimensions(self):
        s = self.s
        wh = s.warehouse("分仓")
        own = s.party()
        hidden = s.party()
        v = s.party("supplier")
        sku = s.product(opening=[dict(warehouse=h, qty=4, price=2) for h in [wh, s.wh]])
        role = dict(customers=[own], suppliers=[], funds=[s.funds["微信"]], stock=[wh], transfer=[s.wh], employees=[s.account])
        c = s.staff("manager", see_cost=True, scopes=role)
        self.assertEqual([r["id"] for r in c.get("/parties", kind="customer")["rows"]], [own])
        self.assertEqual(c.get("/parties", kind="supplier")["count"], 0)
        self.assertEqual([r["name"] for r in c.get("/funds")["rows"]], ["微信"])
        self.assertEqual(D(c.get("/stock")["qty"]), 4)
        self.assertEqual(D(c.get(f"/products/{sku}")["total"]), 4)
        sale = s.doc("sale", [(sku, 1, 5)], party=hidden)
        s.doc("sale", [(sku, 1, 5)], party=own)
        cash = s.cash("receive", 2, own)
        self.assertEqual(c.get("/cash")["count"], 0)
        self.assertEqual(c.get("/docs", type="sale")["count"], 1)
        for url in [f"/docs/{sale}", f"/parties/{v}", f"/parties/{hidden}", f"/cash/{cash}"]:
            with self.assertRaises(Fail):
                c.get(url)
        with self.assertRaises(Fail):
            s.cash("receive", 1, own, who=c)
        with self.assertRaises(Fail):
            s.doc("transfer", [(sku, 1)], to_warehouse=wh, who=c)
        with self.assertRaises(Fail):
            s.doc("sale", [(sku, 1, 3)], party=hidden, who=c)
        with self.assertRaises(Fail):
            c.post("/members", dict(phone="13900202020", name="X", role="admin"))
        self.assertEqual(c.get("/reports/sales", since=s.today, until=s.today)["count"], 1)

    def test_scoped_balances_reconcile_with_visible_documents(self):
        from .test_sheets import table

        s = self.s
        a, b = [s.post("/stores", dict(name=n))["id"] for n in ("门店甲", "门店乙")]
        wh, other = [s.post("/warehouses", dict(name="仓" + str(store), store=store))["id"] for store in (a, b)]
        p = s.product(opening=[dict(warehouse=h, qty=12, price=4) for h in (wh, other)])
        viewer = s.staff("manager", scopes={"stores": [a]}, store=a, see_cost=True)
        day = dict(since=s.today, until=s.today)
        for kind, typ, field in (("customer", "sale", "receivable"), ("supplier", "purchase", "payable")):
            party = s.party(kind, name=kind + "往来")
            one = s.doc(typ, [(p, 1, 25)], party=party, paid=5, warehouse=wh)
            s.doc(typ, [(p, 2, 79)], party=party, paid=8, warehouse=other)
            self.assertEqual(D(s.get(f"/parties/{party}")["balance"]), 170)
            self.assertNotIn("party_balance", viewer.get(f"/docs/{one}"))
            link = f"/parties/{party}"
            self.assertEqual(D(viewer.get(link)["balance"]), 20)
            self.assertEqual(D(viewer.get(link + "/statement", **day)["end"]), 20)
            self.assertEqual(D(viewer.get("/home")[field]), 20)
            data = viewer.get("/parties", kind=kind, owe=True)
            self.assertTrue(data["scoped"])
            self.assertEqual(D(data["owed"]), 20)
            self.assertEqual([D(r["balance"]) for r in data["rows"]], [20])
            rows = table(viewer.get("/export/parties", kind=kind, owe=True))
            self.assertEqual([row[4] for row in rows], ["授权范围内欠款", 20])
            self.assertEqual(viewer.get("/cash", party=party)["count"], 1)

    def assert_local_debt(self, user, party, amount, allocated=0, kind="customer"):
        from .test_sheets import table

        link = f"/parties/{party}"
        day = dict(since=self.s.today, until=self.s.today)
        key = "receivable" if kind == "customer" else "payable"
        summary = user.get("/balances", kind=kind, state="", **day)["summary"]
        report = user.get(link + "/statement", **day)
        values = [user.get("/home")[key], user.get(link)["balance"], summary["balance"], report["end"],
                  table(user.get(f"/export/statement/{party}", **day))[-1][-1], summary["allocated"]]
        self.assertEqual([D(str(v)) for v in values], [amount] * 5 + [allocated])
        return report

    def test_delegated_document_payment_follows_document(self):
        s = self.s
        employee = s.staff("manager", see_cost=True, scopes={"employees": []})
        team = s.staff("manager", see_cost=True, scopes={"employees": [employee.account]})
        outsider = s.staff("manager", see_cost=True, scopes={"employees": []})
        s.put("/settings", dict(choose_preparer=True))
        p = s.product(opening=[dict(warehouse=s.wh, qty=8, price=4)])
        for kind, typ in (("customer", "sale"), ("supplier", "purchase")):
            c = s.party(kind)
            s.doc(typ, [(p, 1, 100)], party=c, prepared_by=employee.account, paid=100)
            for viewer in (employee, team):
                with self.subTest(kind=kind, viewer=viewer.account):
                    report = self.assert_local_debt(viewer, c, 0, kind=kind)
                    self.assertEqual(len(report["rows"]), 2)
                    self.assertEqual(viewer.get("/cash", party=c)["count"], 1)
            self.assertEqual(outsider.get("/cash", party=c)["count"], 0)

    def test_receipts_in_other_account_or_by_other_employee(self):
        s = self.s
        employee = s.staff("manager", see_cost=True, scopes={"employees": []})
        wechat = s.staff("manager", see_cost=True, scopes={"funds": [s.funds["微信"]]})
        p = s.product(opening=[dict(warehouse=s.wh, qty=8, price=4)])
        for kind, typ, pay in (("customer", "sale", "receive"), ("supplier", "purchase", "pay")):
            c = s.party(kind)
            sale = s.doc(typ, [(p, 1, 100)], party=c, who=employee)
            if s.get(f"/docs/{sale}")["status"] == "draft":
                s.act(sale, "approve")
            receipt = s.cash(pay, 100, c, allocs=[dict(doc=sale, amount=100)], note="另一职员的现金")
            for viewer in (employee, wechat):
                with self.subTest(kind=kind, viewer=viewer.account):
                    report = self.assert_local_debt(viewer, c, 0, 100, kind)
                    self.assertNotIn("另一职员的现金", str(report))
                    with self.assertRaises(Fail):
                        viewer.get(f"/cash/{receipt}")
            s.post(f"/cash/{receipt}/void")
            for viewer in (employee, wechat):
                self.assert_local_debt(viewer, c, 100, kind=kind)

    def test_cross_scope_allocations_leave_fund_history_intact(self):
        s = self.s
        c = s.party()
        p = s.product(opening=[dict(warehouse=s.wh, qty=8, price=4)])
        payee = s.staff("manager")
        staff = s.staff("manager", see_cost=True, scopes={"employees": [payee.account]})
        account = s.funds["微信"]
        wechat = s.staff("manager", see_cost=True, scopes={"funds": [account]})
        sale = s.doc("sale", [(p, 1, 100)], party=c, who=payee)
        other = s.doc("sale", [(p, 1, 500)], party=c, paid=10, paid_fund=s.funds["现金"])
        s.cash("receive", 490, c, "微信", who=payee, allocs=[dict(doc=other, amount=490)], note="跨范围")
        for user in (staff, wechat):
            with self.subTest(user=user.account):
                self.assert_local_debt(user, c, 100)
                self.assertEqual(D(user.get("/funds/moves", fund=account)["closing"]), 490)
        extra = s.doc("sale", [(p, 1, 70)], party=c, paid=10, paid_fund=s.funds["现金"])
        mixed = s.cash("receive", 90, c, "微信", who=payee, note="不显示整笔",
                       allocs=[dict(doc=sale, amount=30), dict(doc=extra, amount=60)])
        for user in (staff, wechat):
            with self.subTest(mixed=user.account):
                report = self.assert_local_debt(user, c, 70, 30)
                self.assertNotIn("不显示整笔", str(report))
                self.assertEqual(D(user.get("/funds/moves", fund=account)["closing"]), 580)
        s.post(f"/cash/{mixed}/void")
        for user in (staff, wechat):
            with self.subTest(reversed=user.account):
                self.assert_local_debt(user, c, 100)
                self.assertEqual(D(user.get("/funds/moves", fund=account)["closing"]), 490)

    def test_mixed_payment_many_invisible_lines_do_not_duplicate_visible_allocations(self):
        s = self.s
        supplier, product = s.party("supplier"), s.product()
        other = s.warehouse("另一仓")
        restricted = s.staff("manager", warehouses=[s.wh], see_cost=True)
        purchases = [s.doc("purchase", [(product, 1, 30)], party=supplier, warehouse=h)
                     for h in (s.wh, other, s.wh, other)]
        payment = s.cash("pay", 60, supplier, allocs=[
            dict(doc=ref, amount=amount) for ref, amount in zip(purchases, (10, 15, 20, 15))
        ])
        self.assert_local_debt(restricted, supplier, 30, 30, kind="supplier")
        self.assertEqual(s.balance(supplier), 60)
        with self.assertRaises(Fail):
            restricted.get(f"/cash/{payment}")
        s.post(f"/cash/{payment}/void")
        self.assert_local_debt(restricted, supplier, 60, kind="supplier")
        self.assertEqual(s.balance(supplier), 120)

    def test_warehouse_ledger_and_independent_receipts(self):
        from .test_sheets import table

        s = self.s
        stores = [s.post("/stores", dict(name=n))["id"] for n in ("东店", "西店")]
        a, b = [s.post("/warehouses", dict(name="仓" + str(store), store=store))["id"] for store in stores]
        p = s.product(opening=[dict(warehouse=h, qty=30, price=10) for h in (a, b)])
        c = s.party(name="两店客户")
        one = s.doc("sale", [(p, 1, 100)], party=c, warehouse=a)
        two = s.doc("sale", [(p, 1, 500)], party=c, warehouse=b)
        lines = [dict(product=p, qty=1, price=100), dict(product=p, qty=1, price=200, warehouse=b)]
        multi = s.doc("sale", lines, party=c, warehouse=a)
        s.doc("sale", lines, party=c, warehouse=a, approve=False)
        paid = s.cash("receive", 500, c, allocs=[dict(doc=two, amount=500)], note="另一店独立收款")
        report = dict(since=s.today, until=s.today)
        east = s.staff("manager", store=stores[0], scopes={"stores": [stores[0]]}, see_cost=True)
        single = s.staff("manager", warehouses=[a], see_cost=True)
        west = s.staff("manager", warehouses=[b], see_cost=True)
        for actor in (single, east):
            with self.subTest(account=actor.account):
                self.assertEqual(actor.get("/docs", type="sale")["count"], 1)
                home = actor.get("/home")
                self.assertEqual([D(home[k]["amount"]) for k in ("day", "month")], [100, 100])
                self.assertEqual(D(home["receivable"]), 100)
                self.assertNotIn("/docs/sale?status=draft", actor.get("/home/reminders")["counts"])
                stats = actor.get("/reports/sales", group="doc", **report)
                self.assertEqual((D(stats["amount"]), [r["key"] for r in stats["rows"]]), (100, [one]))
                self.assertNotIn("party_balance", actor.get(f"/docs/{one}"))
                for path in (f"/docs/{multi}", f"/docs/{two}", f"/cash/{paid}"):
                    with self.assertRaises(Fail):
                        actor.get(path)
                moves = actor.get("/stock/moves", product=p)["rows"]
                self.assertTrue(any(r["doc"] is None and not r["no"] and not r["party_name"] for r in moves))
                self.assertEqual(actor.get("/cash", party=c)["count"], 0)
                link = f"/parties/{c}"
                party = actor.get(link)
                self.assertEqual((D(party["balance"]), [d["id"] for d in party["open"]]), (100, [one]))
                self.assertEqual(D(actor.get("/balances", kind="customer", **report)["summary"]["balance"]), 100)
                data = actor.get(link + "/statement", **report)
                self.assertEqual((D(data["end"]), len(data["rows"])), (100, 1))
                content = str(table(actor.get(f"/export/statement/{c}", **report)))
                self.assertIn(s.get(f"/docs/{one}")["no"], content)
                self.assertNotIn(s.get(f"/docs/{two}")["no"], content)
                self.assertNotIn("另一店独立收款", content)

        three = s.doc("sale", [(p, 1, 60)], party=c, warehouse=b)
        mixed = s.cash("receive", 90, c, allocs=[dict(doc=one, amount=30), dict(doc=three, amount=60)], note="合并款")
        for actor, due, part in ((single, 70, 30), (east, 70, 30), (west, 0, 60)):
            with self.subTest(mixed=actor.account):
                statement = actor.get(f"/parties/{c}/statement", **report)
                self.assertEqual(D(statement["end"]), due)
                self.assertNotIn("合并款", str(statement))
                self.assertEqual(D(actor.get(f"/parties/{c}")["balance"]), due)
                amounts = actor.get("/balances", kind="customer", state="", **report)["summary"]
                self.assertEqual((D(amounts["balance"]), D(amounts["allocated"])), (due, part))
                with self.assertRaises(Fail):
                    actor.get(f"/cash/{mixed}")
        self.assertEqual(s.balance(c), 370)
        s.post(f"/cash/{mixed}/void")
        self.assertEqual(D(east.get(f"/parties/{c}")["balance"]), 100)

    def test_voucher_list_files_and_reminders_follow_allocation_scope(self):
        from .test_vouchers import key

        s = self.s
        east = s.staff("manager", warehouses=[s.wh])
        west = s.post("/warehouses", dict(name="另一仓"))["id"]
        p, c = s.product(opening=[dict(warehouse=west, qty=10, price=10)]), s.party()
        sale = s.doc("sale", [(p, 1, 60)], party=c, warehouse=west)
        photo = s.call("POST", "/files?purpose=cash", content=b"\x89PNG\r\n\x1a\n" + b"0" * 80)["id"]
        v = dict(type="receive", party=c, funds=[dict(fund=s.funds["现金"], amount=30)])
        draft = s.post("/vouchers", v | dict(key=key(), allocs=[dict(doc=sale, amount=30)]))["id"]
        received = s.post("/vouchers", v | dict(key=key(), auto=True, attachments=[photo], approve=True))["id"]
        self.assertEqual(D(s.get(f"/docs/{sale}")["settled"]), 30)
        self.assertEqual(s.get("/vouchers")["count"], 2)
        self.assertEqual(s.get("/home/reminders")["counts"]["/vouchers?status=draft"], 1)
        self.assertEqual(east.get("/vouchers")["count"], 0)
        self.assertNotIn("/vouchers?status=draft", east.get("/home/reminders")["counts"])
        for path in (f"/vouchers/{draft}", f"/vouchers/{received}", f"/files/{photo}"):
            with self.subTest(path=path), self.assertRaises(Fail):
                east.get(path)
        s.post(f"/vouchers/{received}/act", {"do": "unapprove"})
        self.assertEqual(D(s.get(f"/docs/{sale}")["settled"]), 0)

    def test_log_only_selected_employees_without_other_limits(self):
        s = self.s
        clerk = s.staff("manager", perms=["product.edit"])
        clerk.post("/products", dict(name="员工的新品", unit="支"))
        s.product("老板的新品")
        scope = {"employees": [clerk.account]}
        boss = s.staff("manager", perms=["log.view"])
        for options, count in [
            (dict(scopes=scope), 1),
            (dict(scopes=scope, own_only=True), 0),
            (dict(scopes=scope, warehouses=[s.wh]), 0),
            (dict(scopes=scope | {"customers": []}), 0),
            (dict(own_only=True), 0),
        ]:
            with self.subTest(options=options):
                s.put(f"/members/{boss.account}", dict(name="看日志", role="manager", perms=["log.view"], **options))
                self.assertEqual(boss.get("/logs", q="新品", account=clerk.account)["count"], count)
                self.assertEqual(boss.get("/logs", q="新品", account=s.account)["count"], 0)

    def test_prepared_by_in_scope_and_reports(self):
        s = self.s
        own = s.staff("manager", own_only=True)
        manager = s.staff("manager", scopes={"employees": [own.account]})
        self_only = s.staff("manager", scopes={"employees": []})
        outside = s.staff("manager", scopes={"employees": []})
        s.put("/settings", dict(choose_preparer=True))
        p = s.product(opening=[dict(warehouse=s.wh, qty=8, price=4)])
        period = dict(since=s.today, until=s.today)
        for staff in (own, self_only):
            c = s.party()
            issued = dict(party=c, prepared_by=staff.account)
            ref = s.doc("sale", [(p, 1, 25)], **issued)
            s.doc("sale_order", [(p, 1, 25)], approve=False, **issued)
            for actor in ([staff, manager] if staff == own else [staff]):
                with self.subTest(staff=staff.account, actor=actor.account):
                    self.assertEqual(actor.get(f"/docs/{ref}")["prepared_by"], staff.account)
                    self.assertEqual([r["id"] for r in actor.get("/docs", type="sale")["rows"]], [ref])
                    self.assertEqual(D(actor.get("/home")["day"]["amount"]), 25)
                    self.assertEqual(actor.get("/home/reminders")["counts"]["/docs/sale_order?status=draft"], 1)
                    self.assertEqual(D(actor.get("/reports/sales", group="employee", **period)["amount"]), 25)
                    self.assertIn(ref, [r["doc"] for r in actor.get("/stock/moves", product=p)["rows"]])
                    self.assertEqual(actor.get(f"/parties/{c}/statement", **period)["rows"][0]["doc"], ref)
            self.assertEqual(outside.get("/docs", type="sale")["count"], 0)
            with self.assertRaises(Fail):
                outside.get(f"/docs/{ref}")

    def test_walkin_balances_and_profit_visibility(self):
        s = self.s
        p = s.product(opening=[dict(warehouse=s.wh, qty=3, price=2)])
        own = s.staff("manager", own_only=True)
        restricted = s.staff("manager", perms=["report.view"], see_cost=True)
        s.doc("sale", [(p, 1, 200)], party=s.walkin)
        ref = s.doc("sale", [(p, 1, 50)], party=s.walkin, who=own)
        self.assertEqual(D(own.get("/home")["receivable"]), 0)
        self.assertNotIn("party_balance", own.get(f"/docs/{ref}"))
        self.assertNotIn("balance", own.get(f"/parties/{s.walkin}"))
        with self.assertRaises(Fail) as err:
            restricted.get("/reports/profit", since=s.today, until=s.today)
        self.assertEqual(err.exception.status, 403)

    def test_unapprove_keeps_hidden_deposit_linked(self):
        s = self.s
        manager = s.staff("manager", perms=["sale.view", "sale.edit", "sale.approve"])
        employee = s.staff("manager", perms=["sale.view", "sale.edit", "sale.approve"], scopes={"employees": [s.account]})
        p = s.product()
        order = s.doc("sale_order", [(p, 2, 25)], party=s.party(), paid=10, approve=False)
        s.act(order, "approve", manager)
        with self.assertRaises(Fail) as err:
            s.act(order, "unapprove", employee)
        self.assertEqual(err.exception.status, 403)
        self.assertEqual(D(s.get(f"/docs/{order}")["deposit_left"]), 10)
        s.act(order, "unapprove")
        self.assertEqual(s.fund(), 0)

    def test_restricted_prepaid_never_exceeds_refunded_balance(self):
        s = self.s
        c = s.party()
        p = s.product(opening=[dict(warehouse=s.wh, qty=3, price=5)])
        cash = s.funds["现金"]
        viewer = s.staff("manager", scopes={"funds": [cash]})
        s.cash("receive", 80, c)
        s.cash("refund", 60, c, fund="微信")
        self.assertEqual(D(s.get(f"/parties/{c}")["spare"]), 20)
        self.assertEqual(D(viewer.get(f"/parties/{c}")["spare"]), 20)
        ref = s.doc("sale", [(p, 1, 60)], who=viewer, party=c)
        self.assertEqual(D(s.get(f"/docs/{ref}")["settled"]), 20)
        self.assertEqual(s.balance(c), 40)

    def test_store_and_grants(self):
        s = self.s
        a, b = [s.post("/stores", dict(name=x))["id"] for x in "甲乙"]
        h1, h2 = [s.post("/warehouses", dict(name=str(x), store=x))["id"] for x in [a, b]]
        p = s.product()
        bill = s.doc("stock_in", [(p, 10, 2)], warehouse=h2, reason="other")
        user = s.staff("manager", perms=["stock.view", "member.edit"], scopes={"stores": [a]}, store=a)
        self.assertEqual([r["id"] for r in user.get("/warehouses")["rows"]], [h1])
        with self.assertRaises(Fail):
            user.get(f"/docs/{bill}")
        bad = dict(
            phone="13912221222", name="外店", role="keeper", perms=["stock.view"], password="test1234", scopes={"stores": [b]}
        )
        with self.assertRaises(Fail):
            user.post("/members", bad)
        self.assertEqual(len(user.get("/stores")["rows"]), 1)
        with self.assertRaises(Fail):
            s.staff("keeper", scopes={"funds": [Shop().funds["现金"]]})

    def test_opening_and_draft_recheck_active_warehouse(self):
        s = self.s
        wh = s.warehouse("新货架")
        p = s.product("旧款")
        draft = s.doc("stock_in", [(p, 2, 3)], reason="opening", warehouse=wh, approve=False)
        s.put(f"/warehouses/{wh}", dict(name="新货架", active=False))
        with self.assertRaises(Fail):
            s.act(draft, "approve")
        with self.assertRaises(Fail):
            s.product("新款", opening=[dict(warehouse=wh, qty=10, price=5)])
        self.assertEqual(s.get("/products", q="新款")["count"], 0)
        self.assertEqual(s.stock(p)[0], 0)
        with self.assertRaises(Fail):
            s.product("重复", unit=" 瓶 ", units=[dict(name="瓶", factor=2)])
        with self.assertRaises(Fail):
            s.product("  ")

    def test_reference_variants_and_units(self):
        s = self.s
        for kind in ["unit", "brand", "customer", "supplier", "attribute"]:
            ref = dict(kind=kind, name="M", options=["白", "黑"] if kind == "attribute" else [])
            s.post("/directory", ref)
            with self.assertRaises(Fail):
                s.post("/directory", ref)
        self.assertEqual(len(s.get("/directory")["rows"]), 5)
        base = {"name": "短袖", "unit": "件", "units": [dict(name="箱", factor=5, barcode="abc")], "sale_unit": "箱"}
        s.post("/products", base)
        data = [dict(name="长袖", attributes={"颜色": i}, unit="件", barcode=b) for i, b in zip("白黑", ["CCC", "abc"])]
        with self.assertRaises(Fail):
            s.post("/variants", dict(products=data))
        self.assertEqual(s.get("/products", q="长袖")["count"], 0)
        data[1]["barcode"] = "DDD"
        ids = s.post("/variants", dict(products=data))["ids"]
        self.assertEqual(len(ids), 2)
        self.assertEqual(s.get("/products", q="长袖", attribute="白")["count"], 1)
        self.assertTrue(s.get(f"/products/{ids[0]}")["family"])
        with self.assertRaises(Fail):
            s.post("/products", base | {"units": [dict(name=f"箱{i}", factor=i + 2) for i in range(4)], "sale_unit": ""})

    def test_opening_requires_all_staff_and_approval(self):
        s = self.s
        basic = ["cash.view", "cash.edit", "customer.edit", "supplier.edit", "product.edit", "stock.edit"]
        manager = s.staff("manager", perms=basic, see_cost=True)
        limited = s.staff("manager", perms=basic + ["cash.approve"], see_cost=True, scopes={"employees": []})
        clerk = s.staff("manager", perms=basic + ["cash.approve", "stock.approve"], see_cost=True)
        for kind in ("supplier", "customer"):
            for amount in (1000, -1000):
                with self.subTest(kind=kind, amount=amount):
                    ref = s.party(kind, name=f"期初{kind}{amount}", opening=amount)
                    path = f"/parties/{ref}"
                    data = dict(name=s.get(path)["name"], kind=kind)
                    for actor in (limited, manager):
                        for target in (500, 0):
                            result = actor.http.put(path, json=data | dict(opening=target))
                            self.assertEqual(result.status_code, 403, result.text)
                            self.assertEqual(s.balance(ref), amount)
                    limited.put(path, data | dict(contact="高青"))
                    self.assertEqual(s.get(path)["contact"], "高青")
                    clerk.put(path, data | dict(opening=-amount))
                    self.assertEqual(s.balance(ref), -amount)
        s.put("/settings", dict(auto_approve=False))
        goods = dict(name="新商品", unit="件", opening=[dict(warehouse=s.wh, qty=8, price=5)])
        buyer = dict(name="新客户", kind="customer", opening=10)
        for path, data in (("/products", goods), ("/parties", buyer)):
            with self.subTest(path=path):
                result = manager.http.post(path, json=data)
                self.assertEqual(result.status_code, 403, result.text)
                self.assertEqual(s.get(path, q=data["name"], **({"kind": "customer"} if path == "/parties" else {}))["count"], 0)
        self.assertEqual(s.stock(clerk.post("/products", goods)["id"])[:2], (8, 40))
        self.assertEqual(s.balance(clerk.post("/parties", buyer)["id"]), 10)

    def test_warehouse_edit_preserves_omitted_fields_and_limits(self):
        s = self.s
        store = s.post("/stores", {"name": "南店"})["id"]
        attrs = dict(code="WH1", contact="库管", phone="0000", store=store, address="南门", active=False)
        ref = s.post("/warehouses", dict(name="待用仓", **attrs))["id"]
        def read(user):
            return next(x for x in user.get("/warehouses")["rows"] if x["id"] == ref)

        editor = s.staff("manager", perms=["setting.edit"], warehouses=[ref])
        self.assertEqual([w["id"] for w in editor.get("/warehouses")["rows"]], [ref])
        self.assertTrue(all("phone" not in r for r in editor.get("/warehouses", all=True)["rows"]))
        editor.put(f"/warehouses/{ref}", dict(name="修改仓名"))
        self.assertEqual({k: read(editor)[k] for k in attrs}, attrs)
        editor.put(f"/warehouses/{ref}", dict(name="修改仓名", phone="", address="东门"))
        self.assertEqual((read(s)["phone"], read(s)["address"]), ("", "东门"))
        for denied, bad_ref in ((editor, s.wh), (Shop(), ref)):
            with self.assertRaises(Fail):
                denied.put(f"/warehouses/{bad_ref}", dict(name="范围外"))
        self.assertEqual(read(s)["name"], "修改仓名")

    def test_branch_warehouse_and_default(self):
        s = self.s
        store = s.post("/stores", dict(name="东站"))["id"]
        warehouse = s.post("/warehouses", dict(name="东仓", store=store))["id"]
        branch = s.staff("manager", perms=["setting.edit"], scopes={"stores": [store]})
        local = s.staff("manager", perms=["setting.edit"], warehouses=[warehouse])
        path = f"/warehouses/{warehouse}"
        data = dict(name="东仓库", store=store, phone="001")
        for actor in (branch, local):
            with self.subTest(actor=actor.account):
                actor.put(path, data)
                self.assertEqual(actor.get("/warehouses")["rows"][0]["phone"], "001")
                self.assertEqual(actor.http.put(path, json=data | dict(is_default=True)).status_code, 403)
        self.assertEqual(branch.http.post("/warehouses", json=dict(name="空门店")).status_code, 422)
        branch.post("/warehouses", dict(name="东站二仓", store=store))
        self.assertEqual([w["id"] for w in s.get("/warehouses")["rows"] if w["is_default"]], [s.wh])
        self.assertEqual(s.http.put(f"/warehouses/{s.wh}", json=dict(name="主仓库", is_default=False)).status_code, 409)
        s.put(path, data | dict(is_default=True))
        branch.put(path, data | dict(is_default=True, address="东门"))
        self.assertEqual([w["id"] for w in s.get("/warehouses")["rows"] if w["is_default"]], [warehouse])

    def test_branch_creation_and_staff(self):
        s = self.s
        s.put("/settings", dict(duplicate_customer=True))
        db_rows("UPDATE company SET seats=8 WHERE id=$1", s.id, db_name="platform")
        store = s.post("/stores", dict(name="甲店"))["id"]
        other = s.post("/stores", dict(name="乙店"))["id"]
        s.post("/warehouses", dict(name="甲仓", store=store))
        scopes = {"stores": [store], "customers": [], "suppliers": []}
        manager = s.staff("manager", perms=["member.edit", "customer.edit", "supplier.edit", "setting.edit", "sale.view"],
                          store=store, scopes=scopes)
        for kind in ("supplier", "customer"):
            with self.subTest(kind=kind):
                self.assertEqual(manager.http.post("/parties", json=dict(name="临时", kind=kind)).status_code, 403)
        self.assertEqual(manager.http.post("/stores", json=dict(name="新店")).status_code, 403)
        new = dict(name="张小西", role="sales", perms=["sale.view"], see_cost=False, password="test1234", phone="13700001199")
        for path, item in (("/salespeople", dict(name="小张")), ("/members", new)):
            with self.subTest(path=path):
                self.assertEqual(manager.http.post(path, json=item).status_code, 422)
                manager.post(path, item | dict(store=store))
                person = next(row for row in manager.get(path)["rows"] if row["name"] == item["name"])
                self.assertEqual(person["store"], store)
                key = person.get("id") or person["account"]
                self.assertEqual(manager.http.put(f"{path}/{key}", json=item | dict(store=None)).status_code, 422)
        ruled = dict(role="sales", perms=["sale.view"], store=store, scopes=scopes, see_cost=False)
        own = s.staff(**ruled)
        away = s.staff(**(ruled | dict(store=other, scopes={"stores": [other]})))
        wider = s.staff(**(ruled | dict(scopes={})))
        people = {r["account"]: r for r in manager.get("/members")["rows"]}
        self.assertNotIn(away.account, people)
        self.assertFalse(people[wider.account]["editable"])
        self.assertTrue(people[own.account]["editable"])
        manager.put(f"/members/{own.account}", dict(name="下属", role="sales"))
        manager.post(f"/members/{own.account}/password", dict(password="newpass12"))
        manager.put(f"/members/{own.account}", dict(name="下属", role="sales", active=False))
        current = next(r for r in s.get("/members")["rows"] if r["account"] == own.account)
        self.assertIsNone(current["warehouses"])
        self.assertFalse(current["active"])

    def test_normalized_catalog(self):
        s = self.s
        with self.assertRaises(Fail):
            s.post("/categories", dict(name="　 "))
        with self.assertRaises(Fail):
            s.put("/categories/123", dict(name="不存在"))
        a = dict(name="包装", unit="件", attributes={" 颜色 ": " 蓝 "})
        with self.assertRaisesRegex(Fail, "组合"):
            s.post("/variants", dict(products=[a, a | dict(attributes={"颜色": "蓝"})]))
        with self.assertRaisesRegex(Fail, "属性"):
            s.post("/products", a | dict(attributes={"颜色": "白", " 颜色": "蓝"}))
        pid = s.post("/products", a | dict(secondary_unit=" 公斤 ", sale_unit="箱", units=[dict(name="箱", factor=6)]))["id"]
        p = s.get(f"/products/{pid}")
        self.assertEqual((p["attributes"], p["secondary_unit"]), ({"颜色": "蓝"}, "公斤"))
        with self.assertRaisesRegex(Fail, "默认购销"):
            s.put(f"/products/{pid}", a | dict(units=[]))
        with self.assertRaisesRegex(Fail, "副数量"):
            s.put(f"/products/{pid}", a | dict(sale_unit="", units=[dict(name="公斤", factor=6)]))
        self.assertEqual(s.get("/products", ids=str(pid) + ",²," + "9" * 32)["count"], 1)

    def test_manager_can_only_assign_visible_members(self):
        s = self.s
        inside = s.staff("keeper", perms=["stock.view"], scopes={"employees": []})
        outside = s.staff("keeper", perms=["stock.view"], scopes={"employees": []})
        admin = s.staff("manager", perms=["stock.view", "member.edit"], scopes={"employees": [inside.account]})
        data = dict(name="李小北", role="keeper", note="西店", perms=["stock.view"], scopes={"employees": []})
        admin.put(f"/members/{inside.account}", data)
        listing = admin.get("/members")
        self.assertEqual(listing["used"], s.get("/members")["used"])
        self.assertGreater(listing["used"], len(listing["rows"]))
        rows = {r["account"]: r for r in listing["rows"]}
        self.assertEqual(set(rows), {admin.account, inside.account})
        self.assertEqual((rows[inside.account]["pinyin"], rows[inside.account]["note"]), ("LXB", "西店"))
        self.assertTrue(rows[inside.account]["editable"])
        self.assertNotIn("note", inside.get("/members")["rows"][0])
        with self.assertRaises(Fail):
            admin.put(f"/members/{outside.account}", data)
        with self.assertRaises(Fail):
            admin.post(f"/members/{outside.account}/password", dict(password="changed123"))
        with self.assertRaises(Fail):
            admin.put(f"/members/{inside.account}", data | dict(scopes={"employees": [outside.account]}))
        with self.assertRaises(Fail):
            admin.put(f"/members/{inside.account}", data | dict(perms=["setting.edit"]))
