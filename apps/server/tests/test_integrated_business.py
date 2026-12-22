"""把两条历史线的功能放在同一笔合成交易中核对。"""
import unittest
import uuid

from .support import D, Fail, Shop, check


class IntegratedBusiness(unittest.TestCase):
    def setUp(self):
        self.s = s = Shop()
        self.c = s.party(name="签约客户", is_default=True)
        self.p = s.product(retail_price="3.33", opening=[dict(warehouse=s.wh, qty=100, price=1)])
        s.put("/settings", dict(points_rate="0.25"))

    def checkout(self, **options):
        s = self.s
        return s.post("/retail/checkout", dict(key=uuid.uuid4().hex, type="sale", party=self.c,
                      warehouse=s.wh, lines=[dict(product=self.p, qty=3, price="3.33")],
                      discount="0.01", paid="9.98", paid_fund=s.funds["现金"]) | options)


    def test_salesperson_commission_and_return_follow_original(self):
        s = self.s
        rep = s.post("/salespeople", {"name": "外勤"})["id"]
        self.assertLess(rep, 0)
        plan = dict(account=rep, basis="sales", rate="5", effective_from=s.today, key=uuid.uuid4().hex)
        s.post("/commission/plans", dict(basis="sales", rate="1", effective_from=s.today))
        created = s.post("/commission/plans", plan)
        self.assertEqual(s.post("/commission/plans", plan)["id"], created["id"])
        self.assertEqual(s.get("/commission/plans", account=rep)["rows"][0]["account_name"], "外勤")
        sale = s.doc("sale", [(self.p, 3, 7)], party=self.c, salesman=rep)
        s.doc("sale_return", [dict(product=self.p, qty=1, price=7, src_line=1)], party=self.c,
              salesman=s.account, src=sale)
        period = dict(since=s.today, until=s.today)
        def total(**kw):
            return D(s.get("/reports/commission", **period, **kw)["commission"])
        self.assertEqual(total(account=rep), D("0.70"))
        self.assertEqual(total(by="maker"), D("0.14"))
        self.assertEqual(total(account=s.account), D(0))
        with self.assertRaises(Fail):
            Shop().post("/commission/plans", plan)
        s.post(f"/commission/plans/{created['id']}/disable", {"rev": created["rev"]})
        self.assertEqual(total(account=rep), D("0.14"))
        s.put(f"/salespeople/{rep}", dict(name="外勤", active=False))
        with self.assertRaises(Fail):
            s.post("/commission/plans", dict(plan, key=uuid.uuid4().hex))
        check(self, s.id)

    def test_sales_without_stock_view_do_not_disclose_quantities(self):
        from .test_sheets import table

        s = self.s
        second = s.product("另一件", retail_price=4)
        kit = s.post("/product-kits", dict(name="组合装", trade_price=7, retail_price=7,
                     items=[dict(product=self.p, qty=1), dict(product=second, qty=1)]))["id"]
        perms = ["sale.view", "sale.edit", "price.edit", "product.edit"]
        staff = s.staff("sales", perms=perms, see_cost=False, own_only=False)
        second_wh = s.warehouse("无库存查询权限")
        refs = dict(ids=str(self.p), locations=f"{s.wh},{second_wh}", warehouse=s.wh)
        for key, data in {
            "商品列表": staff.get("/products", **refs)["rows"][0],
            "商品档案": staff.get(f"/products/{self.p}"),
            "套餐": staff.get(f"/product-kits/{kit}")["items"][0],
            "展开": staff.post(f"/product-kits/{kit}/expand", dict(price_type="retail", sets=1))["items"][0],
        }.items():
            with self.subTest(key):
                for field in ("stock", "total", "value", "by_warehouse", "buy_price", "cost"):
                    self.assertNotIn(field, data)
                self.assertFalse(data.get("stocks"))
                self.assertFalse(data.get("batches"))
        self.assertNotIn("当前库存", table(staff.get("/export/products"))[0])
        with self.assertRaises(Fail) as denied:
            staff.get("/products", stock="have")
        self.assertEqual(denied.exception.status, 403)
        with self.assertRaises(Fail) as short:
            s.doc("sale", [(self.p, 105, 4)], party=self.c, who=staff)
        self.assertEqual(short.exception.body["code"], "short")
        self.assertNotIn("100", short.exception.body["error"])
        sale = s.doc("sale", [(self.p, 2, 4)], party=self.c, who=staff)
        self.assertEqual(staff.get(f"/docs/{sale}")["status"], "done")
        self.assertEqual(D(s.get(f"/products/{self.p}")["total"]), 98)
        s.put(f"/members/{staff.account}", dict(name="销售", role="sales", perms=perms+["stock.view"],
                                                scopes={"stock":[second_wh]}))
        self.assertNotIn("stock", staff.get("/products", **refs)["rows"][0])
        self.assertEqual(staff.get("/products", stock="zero", warehouse=s.wh)["count"], 0)
        self.assertNotIn("stock", staff.get(f"/product-kits/{kit}", warehouse=s.wh)["items"][0])
        with self.assertRaises(Fail) as short:
            s.doc("sale", [(self.p, 120, 4)], party=self.c, who=staff)
        self.assertNotIn("98", short.exception.body["error"])
        self.assertEqual(D(s.get(f"/product-kits/{kit}")["items"][0]["stock"]), 98)
        check(self, s.id)

    def test_restricted_count_requires_reading_the_same_warehouse(self):
        s = self.s
        second = s.warehouse("二仓")
        staff = s.staff("keeper", perms=["stock.view","stock.edit","stock.approve"], scopes={"stock":[second]})
        doc = s.doc("count", [(self.p, 75)], approve=False)
        with self.assertRaises(Fail):
            staff.get(f"/docs/{doc}")
        with self.assertRaises(Fail):
            staff.post(f"/docs/{doc}/act", dict(do="approve"))
        with self.assertRaises(Fail):
            s.doc("count", [(self.p, 75)], who=staff)
        self.assertEqual(staff.get("/docs", type="count")["count"], 0)
        self.assertNotIn("/docs/count?status=draft", staff.get("/home/reminders")["counts"])
        self.assertEqual(D(s.get(f"/products/{self.p}")["total"]), 100)
        s.doc("count", [(self.p, 4)], who=staff, warehouse=second)
        self.assertEqual(D(staff.get(f"/products/{self.p}")["total"]), 4)
        check(self, s.id)

    def test_batch_management_checks_hidden_conflicts_without_detail(self):
        s = self.s
        editor = s.staff("buyer", perms=["product.edit", "price.edit"], own_only=False, see_cost=False)
        src = s.doc("purchase_order", [(self.p, 1, 10)], party=s.party("supplier"))
        hidden_no = s.get(f"/docs/{src}")["no"]
        ref = dict(id=self.p, version=s.get(f"/products/{self.p}")["version"])
        data = dict(action="disable", items=[ref])
        batch = "/products/batch"
        listing = editor.get(batch+"/items")["rows"][0]
        preview = editor.post(batch+"/preview", data)
        with self.assertRaises(Fail) as error:
            editor.post(batch+"/apply", dict(data, key=uuid.uuid4().hex))
        self.assertFalse(preview["can_apply"])
        self.assertFalse(listing["can_disable"])
        for label, obj in [("列表", listing), ("预览", preview["items"][0]), ("执行", error.exception.body)]:
            with self.subTest(label):
                self.assertNotIn(hidden_no, str(obj))
                self.assertNotIn("100", str(obj.get("reasons", obj.get("disable_reasons",obj.get("error","")))))
                self.assertFalse(obj.get("nonzero_warehouses"))
                self.assertNotIn("stock", obj)
                self.assertFalse(obj.get("open_docs"))
        with self.assertRaises(Fail):
            editor.get(batch+"/items", stock="zero")
        cleared = editor.post(batch+"/preview", dict(action="price", price_field="trade_price",
                                                        price_mode="fixed",price_value="8",items=[ref]))
        self.assertTrue(cleared["can_apply"])
        self.assertNotIn("stock", cleared["items"][0])
        self.assertIn(hidden_no, str(s.post(batch+"/preview", data)))
        check(self, s.id)

    def test_home_readiness_and_alerts_follow_actual_scope(self):
        from .test_sheets import table

        s = self.s
        goods = s.product("低库存商品", low_stock=9, opening=[dict(warehouse=s.wh, qty=2, price=1)])
        s.doc("sale", [(goods, 1, 4)], party=self.c)
        seller = s.staff("sales", own_only=True)
        keeper = s.staff("keeper", perms=["stock.view"], see_cost=False)
        self.assertFalse(seller.get("/home")["ready"]["docs"])
        self.assertFalse(keeper.get("/home")["ready"]["docs"])
        self.assertTrue(s.get("/home")["ready"]["docs"])
        self.assertEqual(keeper.get("/home/reminders")["counts"]["/stock?state=low"], 1)
        sale = s.doc("sale", [(self.p, 1, 5)], party=self.c, salesman=seller.account)
        self.assertEqual(seller.get("/docs", type="sale")["rows"][0]["id"], sale)
        self.assertTrue(seller.get("/home")["ready"]["docs"])
        other = s.warehouse("业务仓")
        for scope in (dict(warehouses=[], scopes={}), dict(warehouses=None, scopes={"stock": []}),
                      dict(warehouses=[s.wh], scopes={"stock": [other]})):
            with self.subTest(scope):
                s.put(f"/members/{keeper.account}", dict(name="库管", role="keeper", perms=["stock.view"],
                                                          see_cost=True, **scope))
                self.assertNotIn("stock_qty", keeper.get("/home"))
                self.assertNotIn("/stock?state=low", keeper.get("/home/reminders")["counts"])
                self.assertEqual(keeper.get("/stock", state="low")["count"], 0)
                self.assertEqual(keeper.get("/stock")["rows"], [])
                self.assertEqual(len(table(keeper.get("/export/stock"))), 1)
        s.put(f"/members/{keeper.account}", dict(name="库管", role="keeper", perms=["stock.view"],
                                                  see_cost=False, warehouses=[s.wh], scopes={}))
        self.assertEqual(keeper.get("/home/reminders")["counts"]["/stock?state=low"], 1)
        self.assertNotIn("value", keeper.get("/stock", state="low"))
        self.assertEqual(keeper.get("/stock", state="low", warehouse=other)["count"], 0)
        self.assertEqual(keeper.get("/stock", state="low", warehouses=str(other))["count"], 0)
        check(self, s.id)

    def test_delegated_names_follow_people_scope_without_losing_sales(self):
        from .test_sheets import table

        s = self.s
        s.put("/settings", dict(choose_preparer=True))
        other = s.staff("sales", name="不可见职员")
        staff = s.staff("manager", scopes={"employees": []}, own_only=False, see_cost=False,
                        perms=["sale.view", "cash.view", "report.view"])
        hidden = s.party(salesman=other.account)
        sale = s.doc("sale", [(self.p, 2, 9)], party=hidden, salesman=other.account, prepared_by=staff.account, paid=6)
        s.doc("sale", [(self.p, 1, 9)], party=self.c, salesman=staff.account, prepared_by=staff.account)
        day = dict(since=s.today, until=s.today)
        self.assertEqual(s.get(f"/docs/{sale}")["salesman_name"], "不可见职员")
        self.assertEqual(s.get(f"/docs/{sale}")["entered_by_name"], "老板")
        checks = {
            "单据": staff.get(f"/docs/{sale}"),
            "列表": staff.get("/docs", type="sale"),
            "客户": staff.get(f"/parties/{hidden}"),
            "客户名单": staff.get("/parties", kind="customer"),
            "收款": staff.get("/cash", party=hidden),
            "业务员统计": staff.get("/reports/sales", group="salesman", **day),
            "业务员导出": table(staff.get("/export/sales", group="salesman", **day)),
        }
        for label, output in checks.items():
            with self.subTest(label=label):
                self.assertNotIn("不可见职员", str(output))
                self.assertNotIn("老板", str(output))
        report = checks["业务员统计"]
        self.assertEqual(report["count"], 2)
        self.assertEqual(D(report["amount"]), 27)
        self.assertNotIn("profit", report)
        self.assertEqual({r["key"] for r in report["rows"]}, {staff.account, None})
        unknown = staff.get("/reports/sales", group="doc", within="salesman", bucket="", **day)
        self.assertEqual([r["key"] for r in unknown["rows"]], [sale])
        self.assertEqual(staff.get("/reports/sales", salesman=other.account, **day)["count"], 0)
        self.assertEqual(staff.get("/docs", type="sale", salesman=other.account)["count"], 0)
        self.assertEqual(staff.get("/docs", type="sale", salesman=staff.account)["count"], 1)
        check(self, s.id)

    def test_maker_in_another_store_cannot_be_looked_up_by_id(self):
        s = self.s
        store = s.post("/stores", dict(name="新门店"))["id"]
        wh = s.post("/warehouses", dict(name="新库", store=store))["id"]
        staff = s.staff("manager", store=store, scopes={"stores": [store]}, own_only=False, see_cost=True)
        p = s.product(opening=[dict(warehouse=wh, qty=3, price=2)])
        rep = s.post("/salespeople", dict(name="本店业务员", store=store))["id"]
        sale = s.doc("sale", [(p, 1, 9)], warehouse=wh, party=self.c, salesman=rep)
        record = staff.get(f"/docs/{sale}")
        self.assertIsNone(record["maker_name"])
        self.assertEqual(record["salesman_name"], "本店业务员")
        day = dict(since=s.today, until=s.today)
        summary = staff.get("/reports/sales", group="employee", **day)
        self.assertEqual([(r["key"], D(r["amount"])) for r in summary["rows"]], [(None, 9)])
        for path, field in (("/reports/sales", "employee"), ("/reports/compare", "maker"),
                            ("/stock/moves", "account")):
            with self.subTest(path=path):
                self.assertGreater(staff.get(path, **day)["count"], 0)
                self.assertEqual(staff.get(path, **day, **{field: s.account})["count"], 0)
                self.assertGreater(s.get(path, **day, **{field: s.account})["count"], 0)

    def test_customer_tier_lists_independent_representative(self):
        s = self.s
        agent = s.post("/salespeople", dict(name="驻店代表"))["id"]
        c = s.party(name="外勤客户", salesman=agent)
        row, = s.get("/customer-prices/customers", q="外勤客户")["rows"]
        self.assertEqual((row["party"], row["salesman"], row["salesman_name"]), (c, agent, "驻店代表"))

    def test_fine_scope_excludes_other_commission_plans_and_amounts(self):
        s = self.s
        other = s.staff("sales", name="其他职员")
        staff = s.staff("manager", own_only=False, see_cost=True, scopes={"employees": [s.account]},
                        perms=["customer.edit", "product.edit", "price.edit", "report.view", "sale.view",
                               "sale.edit", "buy.view", "setting.edit", "cash.view"])
        plan = dict(basis="sales", rate="5", effective_from=s.today)
        s.post("/commission/plans", dict(plan, account=other.account, note="其他职员的备注"))
        s.post("/commission/plans", dict(plan, account=staff.account))
        s.post("/commission/plans", plan)
        s.doc("sale", [(self.p, 2, 9)], party=self.c, salesman=other.account)
        s.doc("sale", [(self.p, 1, 9)], party=self.c, salesman=staff.account)
        plans = staff.get("/commission/plans")
        self.assertFalse(plans["can_edit"])
        self.assertEqual(plans["count"], 2)
        self.assertEqual({x["account"] for x in plans["rows"]}, {None, staff.account})
        self.assertEqual(staff.get("/commission/plans", account=other.account)["count"], 0)
        day = dict(since=s.today, until=s.today)
        for view in ("summary", "detail"):
            report = staff.get("/reports/commission", view=view, **day)
            self.assertEqual((report["docs"], D(report["commission"])), (1, D("0.45")))
            self.assertNotIn("其他职员", str(report))
            self.assertEqual(staff.get("/reports/commission", view=view, account=other.account, **day)["count"], 0)
        maker = staff.get("/reports/commission", view="detail", by="maker", **day)
        self.assertEqual(maker["docs"], 2)
        self.assertNotIn("其他职员", str(maker))
        self.assertTrue(all(x["salesman"] in (None,staff.account) for x in maker["rows"]))
        self.assertFalse(staff.get("/product-kits")["can_manage"])
        self.assertIn("rows", staff.get("/customer-prices/applicable", party=self.c, products=str(self.p)))
        for path in ["/products/batch/items", "/customer-prices/tiers"]:
            with self.assertRaises(Fail) as bad:
                staff.get(path)
            self.assertEqual(bad.exception.status, 403)
        with self.assertRaises(Fail) as bad:
            staff.post("/commission/plans", dict(plan, account=staff.account))
        self.assertEqual(bad.exception.status, 403)
        check(self, s.id)

    def test_commission_plan_people_are_scoped_to_store(self):
        s = self.s
        store = s.post("/stores", dict(name="南店"))["id"]
        s.put(f"/warehouses/{s.wh}", dict(name="南店一仓", store=store, is_default=True))
        rep = s.post("/salespeople", dict(name="店内", store=store))["id"]
        hidden = s.post("/salespeople", dict(name="外店"))["id"]
        manager = s.staff("manager", store=store, scopes={"stores": [store]})
        for account in (rep, hidden, s.account, manager.account, None):
            s.post("/commission/plans", dict(account=account, basis="sales", rate="2", effective_from=s.today))
        result = manager.get("/commission/plans", size=2)
        self.assertEqual(result["count"], 3)
        visible = result["rows"] + manager.get("/commission/plans", size=2, page=2)["rows"]
        self.assertEqual({r["account"] for r in visible}, {None, rep, manager.account})
        self.assertTrue(all(r["maker"] is None and not r["maker_name"] for r in visible))
        self.assertEqual(manager.get("/commission/plans", account=hidden)["count"], 0)
    def test_shared_customer_price_does_not_disclose_orders_or_hot_ranking(self):
        s = self.s
        later, other = s.product("普通商品", opening=[dict(warehouse=s.wh, qty=10, price=1)]), s.warehouse("另一仓")
        customer = s.party()
        for _ in range(4):
            s.doc("sale", [(later, 1, "2")], party=customer)
        staff = s.staff("sales", perms=["sale.view", "sale.edit"], own_only=True, warehouses=[s.wh])
        original = s.doc("sale", [(self.p, 1, "8.21")], party=self.c)
        s.doc("transfer", [(self.p, 5)], to_warehouse=other)
        s.doc("sale", [(self.p, 1, "9.32")], party=self.c, warehouse=other)
        s.doc("sale", [(self.p, 1, "7.25")], party=s.walkin, paid="7.25", paid_fund=s.funds["现金"])

        def picks(user, party=self.c):
            return user.get("/products", kind="sale", party=party, hot=True)["rows"]

        self.assertEqual([r["id"] for r in picks(s)], [self.p, later])
        self.assertEqual([r["id"] for r in picks(staff)], [later, self.p])
        self.assertEqual([r["id"] for r in picks(staff, None)], [later, self.p])
        self.assertEqual(D(picks(staff)[1]["last_price"]["瓶"]), D("8.21"))
        self.assertEqual(D(picks(s)[0]["last_price"]["瓶"]), D("9.32"))
        self.assertEqual(picks(s, s.walkin)[0]["last_price"], {})
        quick = staff.get("/retail/picks", mode="all", party=self.c, warehouse=s.wh)["rows"]
        self.assertEqual(D(next(x for x in quick if x["id"] == self.p)["last_price"]["瓶"]), D("8.21"))
        with self.assertRaises(Fail):
            staff.get(f"/docs/{original}")
        for price in ["9.32", "7.25"]:
            with self.assertRaises(Fail):
                s.doc("sale", [(self.p, 1, price)], party=self.c, who=staff)
        s.doc("sale", [(self.p, 1, "8.21")], party=self.c, who=staff)
        self.assertEqual(picks(staff)[0]["id"], self.p)
        check(self, s.id)

    def test_scoped_account_editor_can_change_metadata_only(self):
        s = self.s
        used = s.post("/funds", dict(name="限额账户", opening="23"))["id"]
        empty = s.post("/funds", dict(name="未用账户"))["id"]
        inactive = s.post("/funds", dict(name="停用账户", active=False))["id"]
        employee = s.staff("manager", perms=["cash.view", "cash.edit", "cash.approve", "setting.edit"],
                           scopes={"funds": [used, empty, inactive]})
        for ref in [used, empty, inactive]:
            path, fields = f"/funds/{ref}", dict(name="授权账户" + str(ref), code=str(ref), note="新备注")
            employee.put(path, fields)
            with self.assertRaises(Fail) as err:
                employee.post(path + "/remove")
            self.assertEqual(err.exception.status, 403)
            for change in [dict(active=ref == inactive), dict(opening=0), dict(opening=23),
                           dict(opening_date=s.today), dict(is_default=True)]:
                with self.subTest(ref=ref, change=change), self.assertRaises(Fail) as err:
                    employee.put(path, fields | change)
                self.assertEqual(err.exception.status, 403)
        rows = {x["id"]: x for x in employee.get("/funds")["rows"]}
        self.assertEqual(set(rows), {used, empty, inactive})
        self.assertTrue(all(x["note"] == "新备注" and "balance" not in x for x in rows.values()))
        self.assertFalse(rows[inactive]["active"])
        self.assertEqual(D(next(x["balance"] for x in s.get("/funds")["rows"] if x["id"] == used)), 23)
        check(self, s.id)

    def test_only_creator_can_replay_payment_on_shared_party(self):
        s = self.s
        staff = s.staff("sales", perms=["cash.edit", "cash.view"], own_only=True)
        b = dict(key=uuid.uuid4().hex, type="receive", party=self.c, funds=[dict(fund=s.funds["现金"], amount=12)])
        first = s.post("/cash", b)
        for data in [b, b | {"note": "改内容"}]:
            with self.assertRaises(Fail) as err:
                staff.post("/cash", data)
            self.assertEqual(err.exception.status, 403)
            self.assertNotIn(first["no"], str(err.exception))
        self.assertTrue(s.post("/cash", b)["repeated"])
        check(self, s.id)

    def test_default_member_and_walkin_are_distinct(self):
        s = self.s
        member = self.checkout()
        walk = self.checkout(party=s.walkin)
        self.assertEqual([D(member["points"]), D(walk["points"])], [D("2.50"), 0])
        for detail in (True, False):
            tickets = s.get("/retail/tickets", kind="sale", detail=detail)["rows"]
            self.assertEqual([(r["party"], r["walkin"]) for r in tickets], [(s.walkin, True), (self.c, False)])
        self.assertEqual(D(s.get("/exchanges", party=self.c)["party_points"]), D("2.50"))
        self.assertIsNone(s.get("/exchanges", party=s.walkin)["party_points"])
        with self.assertRaises(Fail):
            s.exchange(s.walkin, self.p)
        s.exchange(self.c, self.p)
        self.assertEqual(D(s.get("/exchanges")["rows"][0]["available_points"]), D("1.5"))
        self.assertEqual(D(s.get(f"/wallet/{self.c}", type="stock_out")["rows"][0]["points"]), -1)
        check(self, s.id)

    def test_tax_points_and_reversal_follow_unreturned_shares(self):
        s = self.s
        s.put("/settings", dict(sale_tax="net", sale_rate="10"))
        sale = self.checkout(paid="10.98")
        original = s.get("/docs/" + str(sale["id"]))
        self.assertEqual((D(original["tax"]), D(sale["points"])), (1, D("2.75")))
        s.put("/settings", dict(sale_tax="off", points_rate="5"))
        def refund():
            body = dict(key=uuid.uuid4().hex, src=sale["id"], lines=[dict(src_line=1, qty=1)])
            quote = s.post("/retail/return/preview", body)
            got = s.post("/retail/return", body | {"paid": quote["paid"]})
            d = s.get("/docs/" + str(got["id"]))
            self.assertEqual(D(d["points"]), D(quote["points"]))
            self.assertEqual(D(d["total"]), D(quote["paid"]))
            self.assertLess(D(d["fee"]), D("0.02"))
            self.assertEqual(s.post("/retail/return", body | {"paid": quote["paid"]})["id"], d["id"])
            return d

        first = refund()
        second = refund()
        s.act(first["id"], "void")
        live = [second, refund(), refund()]
        for field in ("tax", "total", "cost"):
            self.assertEqual(sum(D(x[field]) for x in live), D(original[field]), field)
        self.assertEqual(sum(D(x["points"]) for x in live), -D(sale["points"]))
        self.assertEqual((D(s.get(f"/wallet/{self.c}")["points"]), s.fund(), s.stock(self.p)[0]), (0, 0, 100))
        check(self, s.id)

    def test_wallet_history_respects_location_and_self(self):
        s = self.s
        second = s.warehouse("另一仓")
        s.doc("transfer", [(self.p, 10)], to_warehouse=second)
        visible = self.checkout()
        self.checkout(warehouse=second)
        perms = ["sale.view", "sale.edit", "sale.approve", "cash.view"]
        staff = s.staff("sales", warehouses=[s.wh], perms=perms, own_only=False)
        path = f"/wallet/{self.c}"
        wallet = staff.get(path)
        self.assertEqual(wallet["count"], 1)
        self.assertEqual(wallet["rows"][0]["doc"], visible["id"])
        self.assertFalse({"balance", "score"} & wallet["rows"][0].keys())
        self.assertEqual(D(wallet["points"]), 5)  # 结算使用客户可用额，不泄露不可见单据
        self.assertEqual(D(staff.get(f"/retail/points/{self.c}")["points"]), 5)
        s.put(f"/members/{staff.account}", dict(name="销售", role="sales", perms=perms, own_only=True))
        self.assertEqual(staff.get(path)["count"], 0)
        s.put(f"/members/{staff.account}", dict(name="销售", role="sales", perms=["sale.view"]))
        with self.assertRaises(Fail):
            staff.get(path)
        with self.assertRaises(Fail):
            Shop().get(path)
        check(self, s.id)

    def test_applicable_and_default_prices_follow_document_precision(self):
        s = self.s
        s.put("/settings", dict(price_decimals=8, price_memory=False))
        product = s.product("多位单价", retail_price=2, trade_price="1.23456789", min_price="1.11111111",
                            units=[dict(name="箱", factor=3)], opening=[dict(warehouse=s.wh, qty=100, price=1)])
        staff = s.staff("sales", warehouses=[s.wh])
        def lookup():
            return staff.get("/customer-prices/applicable", party=self.c, product=product)["rows"][0]["units"]

        eight = lookup()
        self.assertEqual(D(eight["箱"]["price"]), D("3.70370367"))
        self.assertEqual(D(eight["箱"]["min_price"]), D("3.33333333"))
        s.put("/settings", dict(price_decimals=2))
        two = lookup()
        self.assertEqual([D(two[k]["price"]) for k in ("瓶","箱")], [D("1.23"),D("3.70")])
        tier = s.post("/customer-prices/tiers", {"name": "合成专价"})["id"]
        s.put(f"/customer-prices/customers/{self.c}", {"tier": tier})
        s.put(f"/customer-prices/tiers/{tier}/items",
              dict(items=[dict(product=product, price="1.1234", mode="discounted")]))
        by_unit = lookup()
        listed = staff.get("/products", party=self.c, kind="sale", ids=str(product))["rows"][0]["tier_price"]
        for unit in ("瓶", "箱"):
            entry = by_unit[unit]
            self.assertEqual(D(entry["price"]), D(two[unit]["price"]))
            self.assertEqual([listed[unit][k] for k in ("price","rate","net")], [entry[k] for k in ("price","rate","net")])
            ref = s.doc("sale", [dict(product=product, qty=10, unit=unit, price=entry["price"], rate=entry["rate"])],
                        who=staff, party=self.c)
            self.assertEqual(D(s.get(f"/docs/{ref}")["total"]), D("11.23" if unit == "瓶" else "33.70"))
        check(self, s.id)

    def test_exact_tier_or_verified_kit_only(self):
        s = self.s
        tier = s.post("/customer-prices/tiers", {"name": "签约等级"})["id"]
        s.put(f"/customer-prices/customers/{self.c}", {"tier": tier})
        s.put(f"/customer-prices/tiers/{tier}/items", {"items": [dict(product=self.p, price="2.3456", mode="price")]})
        s.put("/settings", dict(price_decimals=2))
        for price, rate in (("2.3457", 100), ("2.3456", 99)):
            with self.assertRaises(Fail) as caught:
                s.doc("sale", [dict(product=self.p, qty=1, price=price, rate=rate)], party=self.c)
            self.assertEqual(caught.exception.status, 422)
        s.doc("sale", [(self.p, 1, "2.3456")], party=self.c)
        b = s.product("搭配商品", retail_price=10, opening=[dict(warehouse=s.wh, qty=20, price=4)])
        kit = s.post("/product-kits", dict(name="签约礼盒", trade_price="11.11", retail_price="11.11",
                     items=[dict(product=self.p, qty="1"), dict(product=b, qty="1")]))["id"]
        exp = s.post(f"/product-kits/{kit}/expand", dict(price_type="retail", sets="1", warehouse=s.wh))
        s.put("/settings", dict(price_decimals=0))
        group = dict(kit=kit, sets="1", price_type="retail", version=1, first_line=1, last_line=2)
        result = self.checkout(lines=exp["lines"], kits=[group], paid=exp["total"], discount=0)
        self.assertEqual(D(result["paid"]), D("11.11"))
        with self.assertRaises(Fail):
            self.checkout(lines=exp["lines"][:1], kits=[group], paid=exp["total"], discount=0)
        check(self, s.id)

    def test_pos_serial_lot_secondary_return_and_exchange(self):
        s = self.s
        p = s.product("合成称重机", serialized=True, batched=True, secondary_unit="千克", retail_price=20)
        line = dict(product=p, qty=3, serials=["SN-01", "SN-02", "SN-03"], batch="A", secondary=11)
        s.doc("stock_in", [line | dict(price=8, expires="2099-01-01")], reason="opening")
        sale = self.checkout(lines=[line | dict(price=20)], discount=0, paid="60")
        self.assertEqual(s.stock(p)[0], 0)
        def request(**extra):
            return dict(key=uuid.uuid4().hex, src=sale["id"], lines=[dict(src_line=1, qty=1) | extra])
        one = dict(serials=["SN-02"], secondary=2)
        for bad in ({}, dict(serials=["SN-01"]), one | dict(serials=["SN-04"]),
                    one | dict(secondary=12), one | dict(batch="B"), one | dict(qty=2, serials=["SN-02"] * 2)):
            for endpoint in ("preview", "submit"):
                with self.assertRaises(Fail):
                    s.post("/retail/return" + ("/preview" if endpoint == "preview" else ""), request(**bad))
        part = request(**one)
        quote = s.post("/retail/return/preview", part)
        result = s.post("/retail/return", part | {"paid": quote["paid"]})
        self.assertEqual(D(result["points"]), -5)
        self.assertEqual(s.stock(p)[0], 1)
        with self.assertRaises(Fail):
            s.post("/retail/return/preview", request(**one))
        with self.assertRaises(Fail):
            s.post("/retail/return", part | dict(paid=quote["paid"], lines=[one | dict(src_line=1, qty=1, secondary=4)]))
        remaining = s.post("/retail/return", request(qty=2))
        row = s.get(f"/docs/{remaining['id']}")["lines"][0]
        self.assertEqual((row["serials"], D(row["secondary"]), row["batch"]), (["SN-01", "SN-03"], 9, "A"))
        self.assertEqual((s.stock(p)[:2], s.fund()), ((3, 24), 0))
        self.checkout()
        body = dict(key=uuid.uuid4().hex, party=self.c, warehouse=s.wh, approve=True,
                    lines=[dict(product=p, qty=1, batch="A", unit_points=1, **one)])
        ex = s.post("/exchanges", body)
        self.assertTrue(s.post("/exchanges", body)["repeated"])
        got = s.get(f"/exchanges/{ex['id']}")["lines"][0]
        self.assertEqual((got["serials"], got["batch"], D(got["secondary"])), (["SN-02"], "A", 2))
        self.assertEqual(s.stock(p)[0], 2)
        s.post(f"/exchanges/{ex['id']}/act", {"do": "void"})
        self.assertEqual(s.stock(p)[:2], (3, 24))
        check(self, s.id)

    def test_import_and_refund_after_tightening_precision(self):
        from .test_line_import import make_xlsx
        s = self.s
        s.put("/settings", dict(qty_decimals=8, price_decimals=8))
        product = s.product("称重样品", code="P-08", retail_price="9.12345678",
                            opening=[dict(warehouse=s.wh, qty=3, price=1)])
        qty, price = "1.23456789", "9.12345678"
        data = make_xlsx(["商品编号*", "数量*", "单价"], ["P-08", qty, price])
        def preview():
            return s.call("POST", "/line-import/preview", params=dict(type="sale", party=self.c, warehouse=s.wh), content=data)
        item = preview()["rows"][0]
        self.assertEqual((item["qty"], item["price"]), (qty, price))
        sale = self.checkout(lines=[dict(product=product, qty=qty, price=price)], discount=0, paid="11.26")
        s.put("/settings", dict(qty_decimals=2, price_decimals=2))
        self.assertEqual({x["field"] for x in preview()["errors"]}, {"qty", "price"})
        source = make_xlsx(["原小票号*", "原单行号*", "原单单位*", "本次退货数量*"], [sale["no"], 1, "瓶", qty])
        result = s.call("POST", "/return-import/preview", params={"src": sale["id"]}, content=source)
        self.assertEqual(result["rows"][0]["qty"], qty)
        body = dict(key=uuid.uuid4().hex, src=sale["id"], lines=[dict(src_line=1, qty=qty)])
        with self.assertRaises(Fail):
            s.post("/retail/return/preview", body | {"lines": [dict(src_line=1, qty="0.123")]})
        s.post("/retail/return", body)
        self.assertEqual((s.stock(product)[0], s.fund()), (3, 0))
        check(self, s.id)

    def test_shared_party_keeps_sums_but_not_other_bill_numbers(self):
        s, c = self.s, self.c
        sale = s.doc("sale", [(self.p, 3, "3.33")], party=c, paid="3.33", note="只在销售单上")
        receipt = s.get(f"/docs/{sale}")["money"][0]["id"]
        original = s.get(f"/docs/{sale}")["no"]
        seller = s.staff("sales", perms=["sale.view", "cash.view", "cash.edit", "cash.approve"])
        cashier = s.staff("finance", perms=["cash.view", "cash.edit", "cash.approve"])
        for agent in (seller, cashier):
            with self.subTest(own=agent == seller):
                payment = agent.get(f"/cash/{receipt}")
                self.assertEqual(D(payment["amount"]), D("3.33"))
                self.assertNotIn(original, str(payment))
                self.assertIsNone(payment["doc_no"])
                self.assertIsNone(payment["doc"])
                self.assertTrue(payment["attached"])
                listing = agent.get("/cash", party=c)["rows"][0]
                self.assertIsNone(listing["doc"])
                self.assertTrue(listing["attached"])
                self.assertIsNone(payment["allocs"][0]["no"])
                ledger = agent.get(f"/parties/{c}/statement", since=s.today, until=s.today)
                self.assertNotIn(original, str(ledger))
                self.assertNotIn("只在销售单上", str(ledger))
                self.assertEqual(D(ledger["end"]), D("6.66"))
                self.assertIsNone(agent.get(f"/parties/{c}")["open"][0]["no"])
                with self.assertRaises(Fail) as ex:
                    agent.post(f"/cash/{receipt}/void")
                self.assertNotIn(original, str(ex.exception))
        self.assertEqual(s.get(f"/cash/{receipt}")["doc_no"], original)
        check(self, s.id)

    def test_only_own_cannot_rewrite_shared_receipts(self):
        s, c = self.s, self.c
        seller = s.staff("sales", perms=["sale.view", "cash.view", "cash.edit", "cash.approve"])
        sale = s.doc("sale", [(self.p, 5, "3.33")], party=c)
        ref = s.cash("receive", 5, c)
        self.assertFalse(seller.get(f"/cash/{ref}")["can_change"])
        for action, body in (("settle", {"auto": True}), ("release", {}), ("void", {})):
            with self.subTest(action=action):
                with self.assertRaises(Fail) as ex:
                    seller.post(f"/cash/{ref}/{action}", body)
                self.assertEqual(ex.exception.status, 403)
        self.assertEqual(s.get(f"/cash/{ref}")["status"], "done")
        self.assertEqual(D(s.get(f"/docs/{sale}")["settled"]), 0)
        own = s.cash("receive", 3, c, who=seller, auto=True)
        self.assertTrue(seller.get(f"/cash/{own}")["can_change"])
        self.assertEqual(D(s.get(f"/docs/{sale}")["settled"]), 3)
        seller.post(f"/cash/{own}/release")
        seller.post(f"/cash/{own}/void")
        self.assertEqual(D(s.get(f"/docs/{sale}")["settled"]), 0)
        check(self, s.id)

    def test_delegated_child_does_not_grant_its_source(self):
        s, c = self.s, self.c
        rep = s.staff("manager", own_only=True)
        order = s.doc("sale_order", [(self.p, 3, "3.33")], party=c)
        row = dict(product=self.p, price="3.33", qty=1, src_line=1)
        ref = s.doc("sale", [row], party=c, src=order, salesman=rep.account, approve=False)
        original = s.get(f"/docs/{order}")["no"]
        with self.assertRaises(Fail):
            rep.get(f"/docs/{order}")
        draft = rep.get(f"/docs/{ref}")
        with self.subTest(read=True):
            self.assertNotIn(original, str(draft))
            self.assertIsNone(draft["src"])
            self.assertFalse(draft["can"]["approve"])
            self.assertFalse(draft["can"]["edit"])
        with self.subTest(edit=True):
            body = dict(key=uuid.uuid4().hex, type="sale", party=c, src=order, warehouse=s.wh, lines=[row],
                        salesman=rep.account, approve=False, version=draft["version"])
            with self.assertRaises(Fail) as ex:
                rep.put(f"/docs/{ref}", body)
            self.assertEqual(ex.exception.status, 403)
        with self.subTest(approve=True):
            with self.assertRaises(Fail) as ex:
                s.act(ref, "approve", who=rep)
            self.assertEqual(ex.exception.status, 403)
        self.assertEqual(D(s.get(f"/docs/{order}")["lines"][0]["done"]), 0)
        s.act(ref, "approve")
        with self.assertRaises(Fail):
            s.act(ref, "unapprove", who=rep)
        self.assertEqual(D(s.get(f"/docs/{order}")["lines"][0]["done"]), 1)
        self.assertEqual(s.get(f"/docs/{ref}")["src_no"], original)
        s.act(ref, "unapprove")
        check(self, s.id)

    def test_retail_return_source_after_scope_change(self):
        s = self.s
        cashier = s.staff("manager", own_only=False)
        sale = self.checkout()
        body = dict(key=uuid.uuid4().hex, src=sale["id"], lines=[dict(src_line=1, qty=1)])
        quote = cashier.post("/retail/return/preview", body)
        ref = cashier.post("/retail/return", body | {"paid": quote["paid"]})["id"]
        self.assertEqual(cashier.get(f"/docs/{ref}")["src_no"], sale["no"])
        s.put(f"/members/{cashier.account}", dict(name="门店经理", role="manager", own_only=True))
        for detail in (False, True):
            with self.subTest(detail=detail):
                params = dict(kind="sale_return", detail=detail)
                data = cashier.get("/retail/tickets", **params)
                self.assertEqual(data["count"], 1)
                self.assertIsNone(data["rows"][0]["src"])
                self.assertNotIn(sale["no"], str(data))
                self.assertEqual(cashier.get("/retail/tickets", q=sale["no"], **params)["count"], 0)
                self.assertEqual(s.get("/retail/tickets", q=sale["no"], **params)["count"], 1)
        self.assertIsNone(cashier.get(f"/docs/{ref}")["src"])
        with self.assertRaises(Fail):
            s.act(ref, "void", who=cashier)
        self.assertEqual(s.get(f"/docs/{ref}")["status"], "done")
        check(self, s.id)

    def test_cash_and_other_peoples_references_do_not_cross_into_errors(self):
        s, c = self.s, self.c
        account = s.staff("sales", perms=["sale.view", "sale.edit", "sale.approve", "cash.view", "cash.edit"])
        peer = s.staff("sales", perms=["sale.view"], own_only=False)
        mine = s.doc("sale", [(self.p, 3, "3.33")], party=c, salesman=account.account, paid="3.33")
        d = s.get(f"/docs/{mine}")
        self.assertEqual(len(account.get(f"/docs/{mine}")["money"]), 1)
        self.assertEqual(peer.get(f"/docs/{mine}")["money"], [])
        other = s.doc("sale_return", [dict(product=self.p, qty=1, price="3.33", src_line=1)], party=c, src=mine)
        no = s.get(f"/docs/{other}")["no"]
        self.assertEqual(account.get(f"/docs/{mine}")["after"], [])
        with self.assertRaises(Fail) as ex:
            s.act(mine, "unapprove", who=account)
        self.assertNotIn(no, str(ex.exception))
        another = s.doc("sale", [(self.p, 1, "3.33")], party=c)
        with self.assertRaises(Fail) as ex:
            s.cash("receive", 4, c, who=account, allocs=[dict(doc=another, amount=4)])
        self.assertNotIn(s.get(f"/docs/{another}")["no"], str(ex.exception))
        check(self, s.id)
