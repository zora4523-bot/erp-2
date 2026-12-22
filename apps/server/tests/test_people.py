"""谁能看什么、能做什么；几家企业之间互相看不见。"""
import asyncio
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import asyncpg
import httpx

from .support import DB, PORT, D, Client, Fail, Shop, check, rows

SECRET = {"cost", "buy_price", "profit", "gross", "stock_value", "all_value", "last"}


def keys(x) -> set[str]:
    """接口返回里出现过的所有字段名。"""
    if isinstance(x, dict):
        return set(x) | {k for v in x.values() for k in keys(v)}
    return {k for v in x for k in keys(v)} if isinstance(x, list) else set()


class People(unittest.TestCase):
    def refused(self, status, words, fn, *a, **k):
        with self.assertRaises(Fail) as e:
            fn(*a, **k)
        self.assertEqual(e.exception.status, status, e.exception)
        self.assertIn(words, e.exception.body["error"])

    def filled(self):
        s = Shop()
        s.p = s.product("可乐", buy_price="2.2", trade_price="3", retail_price="4", min_price="2.8", units=[{"name": "箱", "factor": "12", "buy_price": "26"}])
        s.c, s.v = s.party("customer", "王记"), s.party("supplier", "总代")
        s.buy = s.doc("purchase", [(s.p, 100, "2.2")], party=s.v)
        s.sale = s.doc("sale", [(s.p, 5, 3)], party=s.c)
        return s

    def test_mobile_reminders_use_home_scope(self):
        s = self.filled()
        sales = s.staff("sales", perms=["sale.view", "sale.edit"], own_only=True)
        s.doc("sale", [(s.p, 1, 3)], party=s.c, approve=False)
        s.doc("purchase", [(s.p, 2, 3)], party=s.v, approve=False)
        self.assertEqual(sales.get("/home/reminders"), {"scope": f"{sales.account}:{s.id}", "counts": {}})
        s.doc("sale", [(s.p, 1, 3)], party=s.walkin, approve=False, who=sales)
        for who in (s, sales):
            counts = {i["to"]: i["count"] for i in who.get("/home")["todo"]}
            self.assertEqual(who.get("/home/reminders")["counts"], counts)
        self.assertEqual(sales.get("/home/reminders")["counts"], {"/docs/sale?status=draft": 1})
        self.assertEqual(Shop().get("/home/reminders")["counts"], {})
        sales.post("/logout", {})
        self.refused(401, "登录", sales.get, "/home/reminders")

    def test_reminder_grant_is_scoped_and_revocable(self):
        a, b, task = Shop(), Shop(), Client()
        invite = b.post("/members", {"phone": a.phone, "role": "sales", "name": "兼任"})["code"]
        def grant():
            token = a.post("/reminders", {"enabled": True})["token"]
            task.http.headers.update({"Authorization": "Reminder " + token, "X-ERP-Company": str(a.id)})
            self.assertEqual(task.get("/home/reminders")["scope"], f"{a.account}:{a.id}")
            return token
        grant()
        new = Client().login(a.phone)
        self.assertIsNone(new.get("/me")["company"])
        self.refused(401, "待办", new.call, "DELETE", "/reminders")
        task.call("DELETE", "/reminders")
        task.call("DELETE", "/reminders")
        self.refused(401, "过期", task.get, "/home/reminders")
        token = grant()
        self.refused(401, "待办", task.get, "/me")
        self.refused(401, "待办", task.post, "/logout")
        task.http.headers["Authorization"] = "Bearer " + token
        self.refused(401, "过期", task.get, "/home")
        task.http.headers["Authorization"] = "Reminder " + token
        task.http.headers["X-ERP-Company"] = str(b.id)
        self.refused(409, "企业", task.get, "/home/reminders")
        a.post("/join", {"company": b.id, "code": invite})
        self.refused(401, "过期", task.get, "/home/reminders")
        a.post("/choose", {"company": a.id})
        for action, body in (("/reminders", {"enabled": False}), ("/password", {"old": "test1234", "new": "better123"}),
                             ("/choose", {"company": a.id}), ("/logout", {})):
            grant()
            a.post(action, body)
            self.refused(401, "过期", task.get, "/home/reminders")

    def test_harmony_session_scope_and_upgrade(self):
        from erp import config
        a, b = Shop("甲"), Shop("乙")
        code = b.post("/members", {"phone": a.phone, "role": "sales", "name": "同一人"})["code"]
        self.assertEqual(a.get("/open"), {"signup": True})
        app = Client()
        app.http.headers.update({"X-ERP-App": "1", "X-ERP-Version": "1.0.0", "X-ERP-Platform": "harmony"})
        self.assertEqual(app.get("/open")["harmony"], 1)
        a.http.headers["X-ERP-Platform"] = "harmony"
        self.refused(426, "升级", a.get, "/me")
        a.http.headers["X-ERP-Version"] = "1.0.0"
        self.refused(401, "登录", a.get, "/me")
        del a.http.headers["X-ERP-Platform"], a.http.headers["X-ERP-Version"]
        self.assertEqual(a.get("/me")["account"]["id"], a.account)
        token = app.post("/login", {"phone": a.phone, "password": "test1234"})["token"]
        self.assertNotIn("erp_session", app.http.cookies)
        app.http.headers["Authorization"] = "Bearer " + token
        self.assertIsNone(app.get("/me")["company"])
        app.post("/choose", {"company": a.id})
        for path in ("/home", "/export/products", "/files/1"):
            self.refused(409, "企业", app.get, path)
        app.http.headers["X-ERP-Company"] = "0"
        self.assertEqual(app.get("/me")["company"]["id"], a.id)
        app.http.headers["X-ERP-Company"] = str(a.id)
        self.assertEqual(app.get("/me")["company"]["id"], a.id)
        app.post("/join", {"company": b.id, "code": code})
        for method, path in (("GET", "/home/reminders"), ("GET", "/export/products"), ("POST", "/categories")):
            r = app.http.request(method, path, json={"name": "不应写入"})
            self.assertEqual((r.status_code, r.json()["code"]), (409, "scope"))
        app.http.headers["X-ERP-Company"] = str(b.id)
        self.assertEqual(app.get("/me")["company"]["id"], b.id)
        self.refused(403, "权限", app.post, "/categories", {"name": "越权"})
        self.assertEqual(b.get("/categories")["rows"], [])
        old = config.MIN_APP_VERSION, config.MIN_HARMONY_VERSION
        try:
            config.MIN_APP_VERSION = "99.0.0"
            self.assertEqual(app.get("/open")["harmony"], 1)
            self.assertEqual(a.get("/open"), {"signup": True})
            for minimum in ("v2.0.0", "2.0.0-rc1", "1.2.3.4.5", "123456789", " 1"):
                config.MIN_HARMONY_VERSION = minimum
                result = app.http.get("/open")
                self.assertEqual((result.status_code, result.json()["code"]), (503, "version_config"))
                self.assertEqual(a.get("/open"), {"signup": True})
            config.MIN_HARMONY_VERSION = "1.2.0"
            config.MIN_APP_VERSION = ""
            del app.http.headers["X-ERP-Version"]
            self.refused(426, "升级", app.get, "/open")
            for v in ["1.0.9", "1.1", "invalid", "1.2.3.0.0", "2.0.0-rc1"]:
                app.http.headers["X-ERP-Version"] = v
                self.refused(426, "升级", app.get, "/products")
            for v in ["1.2", "1.2.0", "1.2.0.0", "1.10.0"]:
                app.http.headers["X-ERP-Version"] = v
                self.assertEqual(app.get("/products")["count"], 0)
            self.assertEqual(a.get("/products")["count"], 0)
            app.http.headers["X-ERP-Version"] = "1.0.0"
            result = app.http.post("/logout")
            self.assertEqual(result.status_code, 200)
            self.assertNotIn("set-cookie", result.headers)
        finally:
            config.MIN_APP_VERSION, config.MIN_HARMONY_VERSION = old

    def test_seller_never_sees_cost(self):
        """销售员不管点哪里，都看不到进价、成本和利润。"""
        s = self.filled()
        seller = s.staff("sales", perms=["sale.view", "sale.edit", "stock.view", "report.view", "product.edit", "customer.edit", "cash.view", "buy.view", "stock.edit", "log.view", "supplier.edit"], own_only=False)
        day = {"since": s.today, "until": s.today}
        looked = {
            "商品": seller.get("/products", party=s.c, kind="sale"), "商品详情": seller.get(f"/products/{s.p}"), "库存": seller.get("/stock"), "流水": seller.get("/stock/moves"), "首页": seller.get("/home"),
            "销售单": seller.get("/docs", type="sale"), "一张单": seller.get(f"/docs/{s.sale}"), "进货单": seller.get("/docs", type="purchase"), "一张进货单": seller.get(f"/docs/{s.buy}"),
            "销售统计": seller.get("/reports/sales", **day), "收发存": seller.get("/reports/flow", **day), "单位": seller.get("/me")["company"],
        }
        for name, got in looked.items():
            self.assertFalse(keys(got) & SECRET, f"{name} 里漏出了 {keys(got) & SECRET}")
        buy = looked["一张进货单"]
        self.assertTrue(buy["masked"])
        self.assertFalse({"price", "amount", "net", "total", "goods", "paid", "settled", "open"} & (keys(buy["lines"]) | set(buy)))
        self.assertNotIn("total", keys(looked["进货单"]))
        self.refused(403, "成本和利润", seller.get, "/reports/profit", **day)
        self.refused(403, "成本和利润", seller.get, "/reports/purchases", **day)
        # 编辑商品时带上进价也不会生效
        seller.put(f"/products/{s.p}", {"name": "可乐", "unit": "瓶", "buy_price": "9", "trade_price": "3", "units": [{"name": "箱", "factor": "12", "buy_price": "1"}]})
        p = s.get(f"/products/{s.p}")
        self.assertEqual((D(p["buy_price"]), D(p["units"][0]["buy_price"])), (D("2.2"), 26))
        logs = " ".join(r["detail"] for r in seller.get("/logs")["rows"])
        self.assertNotIn("220", logs)
        self.assertEqual(seller.get("/logs", q="220")["count"], 0)                      # 靠搜索也试不出来
        self.assertIn("220", " ".join(r["detail"] for r in s.get("/logs")["rows"]))

    def test_supplier_money_needs_cost(self):
        """从付给供应商多少钱能推出进价：没有成本权限的店长，供应商的账一律看不到；采购员看得到但不能付款。"""
        s = self.filled()
        paid, got = s.cash("pay", 50, s.v, auto=True), s.cash("receive", 5, s.c, auto=True)
        m, buyer = s.staff("manager"), s.staff("buyer")
        self.assertFalse({"balance", "owed"} & keys(m.get("/parties", kind="supplier", owe="true")))
        self.assertFalse({"balance", "open", "opening"} & set(m.get(f"/parties/{s.v}")))
        for path in (f"/parties/{s.v}/statement", f"/export/statement/{s.v}"):
            self.refused(403, "没有查看这个往来账的权限", m.get, path, since=s.today, until=s.today)
        self.assertEqual([r["id"] for r in m.get("/cash")["rows"]], [got])
        self.refused(403, "成本", m.get, "/cash", type="pay")
        self.refused(403, "成本", m.get, f"/cash/{paid}")
        self.refused(403, "成本", m.post, f"/cash/{paid}/void")
        self.refused(403, "成本", s.cash, "pay", 1, s.v, who=m)
        out = next(r for r in m.get("/funds/moves")["rows"] if r["kind"] == "pay")
        self.assertEqual((D(out["amount"]), out["party_name"], out["no"], out["cash"]), (-50, None, None, None))
        self.assertNotIn("payable", m.get("/home"))
        self.assertEqual(D(m.get(f"/parties/{s.c}")["balance"]), 10)                  # 客户的账照样看
        self.assertEqual(D(buyer.get(f"/parties/{s.v}")["balance"]), 170)
        self.assertEqual(len(buyer.get(f"/parties/{s.v}/statement", since=s.today, until=s.today)["rows"]), 2)
        buyer.put(f"/parties/{s.v}", {"kind": "supplier", "name": "总代理", "phone": "0571"})
        self.refused(403, "登记收付款", s.cash, "pay", 1, s.v, who=buyer)
        self.refused(403, "登记收付款", buyer.put, f"/parties/{s.v}", {"kind": "supplier", "name": "总代理", "opening": "9"})

    def test_blind_people_keep_the_prices(self):
        """看不到进价的店长改进货草稿的数量：价格、折扣、优惠、运费、付款都照原来的。进货订单转进货单也一样。"""
        s = self.filled()
        m = s.staff("manager")
        p2 = s.product("雪碧", buy_price="1")
        lines = [{"product": s.p, "qty": "10", "price": "2.5", "rate": "90"}, {"product": s.p, "unit": "箱", "qty": "1", "price": "25"}, {"product": p2, "qty": "1", "price": "0", "gift": True}]
        d = s.doc("purchase", lines, party=s.v, discount="3", fee="2", paid="10", approve=False)
        seen = m.get(f"/docs/{d}")
        self.assertNotIn("party_balance", seen)
        body = {"key": uuid.uuid4().hex, "type": "purchase", "warehouse": s.wh, "party": s.v, "version": seen["version"], "paid": "999",
                "lines": [{"product": x["product"], "unit": x["unit"], "qty": "20" if x["n"] == 1 else x["qty"], "gift": x["gift"]} for x in seen["lines"]]}
        m.put(f"/docs/{d}", body)
        got = s.get(f"/docs/{d}")
        self.assertEqual([(D(x["price"]), D(x["rate"])) for x in got["lines"]], [(D("2.5"), 90), (25, 100), (0, 100)])
        self.assertEqual([D(got[k]) for k in ("goods", "discount", "fee", "total", "paid")], [70, 3, 2, 69, 10])
        o = s.doc("purchase_order", [{"product": s.p, "unit": "箱", "qty": "2", "price": "24"}], party=s.v, discount="8", fee="1")
        t = m.get(f"/docs/{o}/turn", to="purchase")
        self.assertFalse({"discount", "fee", "open", "worth"} & set(t))
        self.assertEqual((t["lines"][0]["price"], t["lines"][0]["worth"]), (None, None))
        half = m.post("/docs", {"key": uuid.uuid4().hex, "type": "purchase", "warehouse": s.wh, "party": s.v, "src": o, "lines": [{"product": s.p, "qty": "12", "src_line": 1}]})["id"]
        got = s.get(f"/docs/{half}")
        self.assertEqual([D(got["lines"][0]["price"])] + [D(got[k]) for k in ("goods", "discount", "fee", "total")], [2, 24, 4, 1, 21])

    def test_purchase_price_cannot_be_guessed(self):
        """看不到进价的人，也不能靠报错的不同、余额的变化，一点点试出来。"""
        s = self.filled()
        m = s.staff("manager", perms=["buy.view", "buy.edit", "stock.view", "stock.edit", "product.edit", "cash.view", "cash.edit"])
        before = m.get(f"/docs/{s.buy}")
        self.assertNotIn("party_balance", before)
        for qty in ("999999999", "1"):                                                 # 再大的数也不会因为金额放不下而报错
            s.act(s.doc("purchase", [(s.p, qty)], party=s.v, who=m, approve=False), "void", who=m)
        self.refused(422, "数量数字太大", s.doc, "purchase", [(s.p, "1000000000")], party=s.v, who=m)
        self.refused(409, "对不上", s.doc, "stock_in", [{"product": s.p, "qty": "1", "src_line": 1}], reason="other", who=m, src=s.buy)
        s.put(f"/parties/{s.v}", {"kind": "supplier", "name": "总代", "opening": "77"})
        self.assertEqual(m.get("/docs", type="debt")["count"], 0)
        debt = s.get("/docs", type="debt")["rows"][0]["id"]
        self.refused(403, "成本", m.get, f"/docs/{debt}")

    def test_keeper_stocks_without_prices(self):
        """仓管员开进出库单时填不了价格，入库价按商品资料来。"""
        s = self.filled()
        k = s.staff("keeper")
        d = s.doc("stock_in", [(s.p, 10, 999)], who=k, reason="other")
        self.assertNotIn("price", keys(k.get(f"/docs/{d}")))
        self.assertEqual(D(s.get(f"/docs/{d}")["lines"][0]["price"]), D("2.2"))
        self.refused(403, "开销售单", s.doc, "sale", [(s.p, 1, 3)], who=k, party=s.c)

    def test_own_only(self):
        """只看自己经手的：别人的单看不到、改不了，数字也不算进来。"""
        s = self.filled()
        a, b = s.staff("sales"), s.staff("sales")
        mine = s.doc("sale", [(s.p, 1, 3)], who=a, party=s.c)
        self.assertEqual([r["id"] for r in a.get("/docs", type="sale")["rows"]], [mine])
        self.assertEqual(b.get("/docs", type="sale")["count"], 0)
        self.refused(403, "不是你经手的", b.get, f"/docs/{mine}")
        self.refused(403, "不是你经手的", b.post, f"/docs/{mine}/act", {"do": "printed"})
        self.assertEqual(D(a.get("/home")["day"]["amount"]), 3)
        self.assertEqual(D(b.get("/home")["day"]["amount"]), 0)
        given = s.doc("sale", [(s.p, 1, 3)], party=s.c, salesman=b.account)        # 老板开的单算给他
        self.assertEqual([r["id"] for r in b.get("/docs", type="sale")["rows"]], [given])
        theirs = s.party("customer", "甲的客户", salesman=a.account)
        self.assertNotIn("甲的客户", str(b.get("/parties", kind="customer")))
        self.refused(403, "不归你管", b.get, f"/parties/{theirs}")
        self.assertIn("甲的客户", str(a.get("/parties", kind="customer")))
        s.doc("sale", [(s.p, 1, "2.9")], who=s, party=theirs)
        self.refused(403, "不归你管", s.doc, "sale", [(s.p, 1, 3)], who=b, party=theirs)      # 知道编号也不能替他开单
        self.assertNotIn("last_price", keys(b.get("/products", party=theirs, kind="sale")))    # 也查不到成交价
        self.assertIn("last_price", keys(a.get("/products", party=theirs, kind="sale")))
        # 给了看资金的权限，也只看得到自己的客户和自己经手的
        c, pay = s.staff("sales", perms=["sale.view", "cash.view"]), s.cash("receive", 2, theirs)
        self.assertEqual(c.get("/cash")["count"], 0)
        self.refused(403, "不是你经手的", c.get, f"/cash/{pay}")
        self.assertEqual(D(c.get("/home")["receivable"]), s.balance(s.c))

    def test_own_only_everywhere(self):
        """只看自己经手的人：库存流水、资金流水和收发存里，也看不到别人的单和客户。"""
        s = self.filled()
        a = s.staff("sales", perms=["sale.view", "sale.edit", "stock.view", "cash.view", "cash.edit", "report.view"])
        theirs, mine = s.party("customer", "别人的客户", salesman=s.account), s.doc("sale", [(s.p, 1, 3)], who=a, party=s.c)
        s.doc("sale", [(s.p, 1, 3)], party=theirs)
        s.cash("receive", 3, theirs, fund="微信")
        pay = s.cash("receive", 1, s.c, who=a)
        moves = a.get("/stock/moves")["rows"]
        self.assertEqual(([m["doc"] for m in moves if m["doc"]], len(moves)), ([mine], 4))       # 数量都在，是谁的单不说
        self.assertNotIn("别人的客户", str(moves))
        self.assertNotIn("总代", str(moves))
        self.assertEqual([m["cash"] for m in a.get("/funds/moves")["rows"]], [pay])
        self.refused(403, "只能看自己经手的", a.get, "/reports/flow", since=s.today, until=s.today)
        buyer = s.staff("buyer")                                                       # 不能看销售单的人，从库存流水里也看不到卖给谁
        self.assertNotIn("王记", str(buyer.get("/stock/moves")["rows"]))

    def test_own_only_statement(self):
        """公共客户的账人人看得到欠多少，但同事开的是哪张单、卖了什么，只看自己单据的人看不到。"""
        s = self.filled()
        a = s.staff("sales", perms=["sale.view", "sale.edit", "cash.view", "cash.edit"])
        mine, day = s.doc("sale", [(s.p, 1, 3)], who=a, party=s.c), {"since": s.today, "until": s.today}
        st = a.get(f"/parties/{s.c}/statement", **day)
        self.assertEqual([(r["doc"], D(r["amount"]), r["brief"]) for r in st["rows"]], [(None, 15, "同事经手的单"), (mine, 3, "可乐×1瓶")])
        self.assertEqual((D(st["end"]), st["rows"][0]["no"]), (s.balance(s.c), ""))
        self.assertEqual([r["doc"] for r in s.get(f"/parties/{s.c}/statement", **day)["rows"]], [s.sale, mine])
        self.assertEqual([x["no"] is None for x in a.get(f"/parties/{s.c}")["open"]], [True, False])
        pay = s.cash("receive", 18, s.c, who=a, auto=True)                             # 照样能收他的钱，从最早的单核销
        self.assertEqual([x["no"] is None for x in a.get(f"/cash/{pay}")["allocs"]], [True, False])
        self.assertEqual(s.balance(s.c), 0)
        self.refused(403, "只能看自己经手的", a.get, f"/parties/{s.walkin}/statement", **day)

    def test_cost_cannot_be_guessed(self):
        """没有成本权限的人，靠排序、筛选、日志和反复试，也问不出进价和欠供应商多少。"""
        s = self.filled()
        for name, owe in (("小厂", 10), ("大厂", 90000), ("中厂", 3000)):
            s.party("supplier", name, opening=str(owe))
        m, day = s.staff("manager"), {"since": s.today, "until": s.today}
        self.assertEqual([r["name"] for r in m.get("/parties", kind="supplier", owe=True)["rows"]], ["中厂", "大厂", "小厂", "总代"])      # 按建档先后，不按欠款
        self.assertEqual(s.get("/parties", kind="supplier", owe=True)["rows"][0]["name"], "大厂")
        self.refused(403, "成本和利润", m.get, "/docs", type="purchase", pay="paid")
        self.refused(403, "成本和利润", m.get, "/reports/sales", sort="profit", **day)
        s.cash("pay", 100, s.v)
        self.assertEqual([(r["at"], r["no"]) for r in m.get("/funds/moves")["rows"]], [(None, None)])
        logs = s.staff("sales", perms=["log.view"]).get("/logs", size=200)["rows"]
        self.assertFalse([r["detail"] for r in logs if r["action"] == "审核期初欠款" and r["detail"]])
        k, v = s.staff("keeper", perms=["supplier.edit"]), s.get("/parties", kind="supplier", q="中厂")["rows"][0]["id"]
        for guess in ("2999", "3000"):
            self.refused(403, "没有", k.put, f"/parties/{v}", {"kind": "supplier", "name": "中厂", "opening": guess})

    def test_money_taken_on_the_spot(self):
        """开单时当场收付：退款不能比退货金额多；没有收付款权限的人，收款不能比这张单多。"""
        s = self.filled()
        a = s.staff("sales")
        back = [{"product": s.p, "qty": "1", "price": "3"}]
        for who in (a, s):
            self.refused(422, "退的钱不能比这张退货单多", s.doc, "sale_return", back, who=who, party=s.c, paid="60000")
        self.refused(403, "多收的请让有收付款权限的人来记", s.doc, "sale", [(s.p, 1, 3)], who=a, party=s.c, paid="4")
        self.refused(403, "多收的请让有收付款权限的人来记", s.doc, "sale_order", [(s.p, 1, 3)], who=a, party=s.c, paid="4")
        s.doc("sale_return", back, who=a, party=s.c, paid="3")
        s.doc("sale", [(s.p, 1, 3)], who=a, party=s.c, paid="3")
        s.doc("sale", [(s.p, 1, 3)], party=s.c, paid="5")                           # 老板多收的留作余款
        self.assertEqual(s.fund(), 5)
        s.put(f"/funds/{s.funds['支付宝']}", {"name": "支付宝", "active": False})
        self.refused(422, "已停用", s.doc, "sale", [(s.p, 1, 3)], party=s.c, paid="3", paid_fund=s.funds["支付宝"])

    def test_discount_is_a_price_too(self):
        """没有改价权限的人，不能靠整单优惠、赠品或者别的单上的价来绕过去。原单有的优惠可以照给，零头可以抹。"""
        s = self.filled()
        a, m = s.staff("sales", own_only=False), s.staff("manager")
        self.refused(403, "没有给优惠的权限", s.doc, "sale", [(s.p, 10, 3)], who=a, party=s.c, discount="15")
        self.refused(403, "赠品", s.doc, "sale", [{"product": s.p, "qty": "1", "gift": True}], who=a, party=s.c)
        s.doc("sale", [(s.p, "1.5", 3)], who=a, party=s.c, discount="0.5")             # 4.5 抹成 4
        self.refused(409, "对不上", s.doc, "sale", [{"product": s.p, "qty": "1", "price": "2.2", "src_line": 1}], who=a, party=s.c, src=s.buy)
        self.refused(409, "对不上", s.doc, "sale", [{"product": s.p, "qty": "1", "price": "3", "src_line": 1}], who=a, party=s.c, src=s.sale)
        self.refused(409, "优惠以后，可乐 低于最低售价", s.doc, "sale", [(s.p, 10, 3)], who=m, party=s.c, discount="5")
        s.doc("sale", [(s.p, 10, 3)], who=m, party=s.c, discount="2")
        # 老板谈好的订单：低价、优惠和赠品，销售员照着发货没问题，多给不行
        lines = [{"product": s.p, "qty": "10", "price": "2.5"}, {"product": s.p, "qty": "2", "gift": True}]
        o = s.doc("sale_order", lines, party=s.c, discount="5")
        linked = [x | {"src_line": i} for i, x in enumerate(lines, 1)]
        self.refused(403, "没有给优惠的权限", s.doc, "sale", linked, who=a, party=s.c, src=o, discount="7")
        self.refused(403, "没有改价的权限", s.doc, "sale", [linked[0] | {"price": "2.4"}], who=a, party=s.c, src=o)
        d = s.doc("sale", linked, who=a, party=s.c, src=o, discount="5")
        # 退货按当时卖的价，优惠要扣回来
        back = [{"product": s.p, "qty": "10", "price": "2.5", "src_line": 1}]
        self.refused(403, "要扣掉 5.00", s.doc, "sale_return", back, who=a, party=s.c, src=d)
        self.refused(403, "和原单不一样", s.doc, "sale_return", [back[0] | {"price": "3"}], who=a, party=s.c, src=d, discount="5")
        self.refused(403, "不能加其他费用", s.doc, "sale_return", back, who=a, party=s.c, src=d, discount="5", fee="9")
        s.doc("sale_return", back, who=a, party=s.c, src=d, discount="5")
        # 老板存的草稿，销售员改数量，价格和优惠还能保留
        d = s.doc("sale", [(s.p, 10, "2.5")], party=s.c, discount="5", salesman=a.account, approve=False)
        body = {"key": uuid.uuid4().hex, "type": "sale", "warehouse": s.wh, "party": s.c, "lines": [{"product": s.p, "qty": "4", "price": "2.5"}]}
        self.refused(403, "没有给优惠的权限", a.put, f"/docs/{d}", body | {"discount": "5"})
        a.put(f"/docs/{d}", body | {"discount": "2"})

    def test_credit_limit_needs_its_own_right(self):
        """销售员能改客户资料，但不能自己把欠款额度调高。"""
        s = self.filled()
        a = s.staff("sales", own_only=False)
        s.put(f"/parties/{s.c}", {"kind": "customer", "name": "王记", "credit_limit": "100"})
        self.refused(403, "没有改欠款额度的权限", a.put, f"/parties/{s.c}", {"kind": "customer", "name": "王记", "credit_limit": "99999"})
        self.refused(403, "没有改欠款额度的权限", a.put, f"/parties/{s.c}", {"kind": "customer", "name": "王记"})
        self.refused(403, "没有改欠款额度的权限", a.post, "/parties", {"kind": "customer", "name": "新客户", "credit_limit": "5"})
        a.put(f"/parties/{s.c}", {"kind": "customer", "name": "王记", "phone": "0571", "credit_limit": "100"})
        self.assertIn("欠款额度 不限 → 100.00", [r["detail"] for r in s.get("/logs", q="王记")["rows"]])

    def test_price_rules(self):
        """没有改价权限：只能用资料里的价或上次成交价。低于最低售价要另外授权。"""
        s = self.filled()
        a = s.staff("sales")
        self.refused(403, "没有改价的权限", s.doc, "sale", [(s.p, 1, "2.9")], who=a, party=s.c)
        self.refused(403, "没有改价的权限", s.doc, "sale", [{"product": s.p, "qty": "1", "price": "3", "rate": "90"}], who=a, party=s.c)
        s.doc("sale", [(s.p, 1, "2.9")], party=s.c)                                 # 老板给这个客户优惠过
        s.doc("sale", [(s.p, 1, "2.9")], who=a, party=s.c)                          # 以后销售员也能按这个价卖
        m = s.staff("manager")
        self.refused(409, "低于最低售价", s.doc, "sale", [(s.p, 1, "2.5")], who=m, party=s.c)
        s.doc("sale", [(s.p, 1, "2.5")], party=s.c)

    def test_warehouse_scope(self):
        s = self.filled()
        b = s.warehouse("分店")
        s.doc("transfer", [(s.p, 20)], to_warehouse=b)
        k = s.staff("manager", warehouses=[b])
        self.assertEqual([x["name"] for x in k.get("/warehouses")["rows"]], ["分店"])
        self.assertEqual(D(k.get("/stock")["rows"][0]["qty"]), 20)
        self.assertEqual(D(k.get("/products")["rows"][0]["stock"]), 20)
        self.assertEqual(D(k.get(f"/products/{s.p}")["total"]), 20)
        self.refused(403, "不在你的范围内", s.doc, "sale", [(s.p, 1, 3)], who=k, party=s.c)
        self.refused(403, "不在你的范围内", k.get, f"/docs/{s.sale}")
        s.doc("sale", [(s.p, 1, 3)], who=k, party=s.c, warehouse=b)
        self.assertEqual(k.get("/docs", type="sale")["count"], 1)
        self.assertEqual({r["warehouse_name"] for r in k.get("/stock/moves")["rows"]}, {"分店"})
        self.refused(403, "整个企业", s.staff("finance", warehouses=[b]).get, "/reports/profit", since=s.today, until=s.today)
        # 调拨：自己仓的货可以调出去，别人调进来的看得到；不能去别的仓拿货，也不能替别人审核
        t = s.doc("transfer", [(s.p, 5)], to_warehouse=b, approve=False)
        self.assertEqual(k.get("/docs", type="transfer")["count"], 2)
        self.assertFalse(any(k.get(f"/docs/{t}")["can"].values()))
        self.refused(403, "不在你的范围内", s.act, t, "approve", who=k)
        self.refused(403, "不在你的范围内", s.doc, "transfer", [(s.p, 1)], who=k, warehouse=s.wh, to_warehouse=b)
        s.doc("transfer", [(s.p, 1)], who=k, warehouse=b, to_warehouse=s.wh)
        self.assertEqual(D(k.get("/stock")["rows"][0]["qty"]), 18)

    def test_seats(self):
        """买了 5 个账号就只能 5 个人同时在用，停用一个才能再加一个。"""
        s = Shop()
        team = [s.staff("sales") for _ in range(4)]
        self.refused(402, "账号数已用完（共 5 个）", s.staff)
        who = team[0]
        edit = {"name": "小李", "role": "sales", "active": False}
        s.put(f"/members/{who.account}", edit)
        self.refused(403, "已停用", who.get, "/products")                            # 停用后马上进不来
        s.staff("sales")
        self.refused(402, "账号数已用完", s.put, f"/members/{who.account}", edit | {"active": True})

    def test_member_rules(self):
        s = Shop()
        admin = s.staff("admin")
        boss = s.account
        hr = s.staff("sales", perms=["member.edit", "sale.view"])
        self.refused(403, "不能修改这个账号", admin.put, f"/members/{boss}", {"name": "x", "role": "sales"})
        self.refused(403, "不能改自己的权限", hr.put, f"/members/{hr.account}", {"name": "x", "role": "sales"})
        self.refused(403, "只有老板能设管理员", admin.post, "/members", {"phone": "13700000001", "name": "x", "password": "test1234", "role": "admin"})
        self.refused(403, "不能给别人你自己没有的权限", hr.post, "/members", {"phone": "13700000002", "name": "x", "password": "test1234", "role": "manager"})
        self.refused(403, "不能重设", hr.post, f"/members/{boss}/password", {"password": "hacked123"})
        self.refused(403, "管理员工", s.staff("keeper").post, "/members", {"phone": "13700000003", "name": "x", "password": "test1234", "role": "sales"})
        s.post(f"/members/{hr.account}/password", {"password": "newpass12"})
        self.refused(401, "登录已过期", hr.get, "/me")                                # 重设密码后原来的登录失效
        Client().login(hr.phone, "newpass12")
        self.assertEqual(keys(s.staff("sales").get("/members")["rows"]), {"account", "name", "active"})

    def test_one_phone_two_companies(self):
        """同一个人在两家上班：登录后选一家；停了这家不影响那家，这家也改不了他的密码。"""
        a, b = Shop("甲公司"), Shop("乙公司")
        w = a.staff("sales")
        code = b.post("/members", {"phone": w.phone, "name": "兼职", "role": "keeper"})["code"]
        w.post("/join", {"company": b.id, "code": code, "password": "onlyme123"})
        w = Client().login(w.phone, "onlyme123")
        me = w.get("/me")
        self.assertEqual(([c["name"] for c in me["companies"]], me["company"]), (["甲公司", "乙公司"], None))
        self.refused(409, "请先选择企业", w.get, "/products")
        w.post("/choose", {"company": b.id})
        self.assertEqual(w.get("/me")["company"]["member"]["role"], "keeper")
        self.refused(403, "你不在这家企业里", w.post, "/choose", {"company": Shop().id})
        b.put(f"/members/{me['account']['id']}", {"name": "兼职", "role": "keeper", "active": False})
        self.assertIn("已停用", w.get("/me")["blocked"])
        w.post("/choose", {"company": a.id})
        w.get("/products")
        self.refused(409, "只能由本人修改密码", a.post, f"/members/{me['account']['id']}/password", {"password": "newpass12"})

    def test_join_and_member_reset_are_serialized(self):
        a, b = Shop("甲公司"), Shop("乙公司")
        w = a.staff("sales")
        invitation = b.post("/members", {"phone": w.phone, "name": "跨店店员", "role": "keeper"})
        ready = Barrier(2, timeout=10)
        join = (w, "/join", dict(company=b.id, code=invitation["code"], password="onlyme123"))
        reset = (a, f"/members/{w.account}/password", dict(password="newpass12"))

        def apply(args):
            actor, path, data = args
            ready.wait()
            return actor.http.post(path, json=data).status_code

        with ThreadPoolExecutor(max_workers=2) as workers:
            result = tuple(workers.map(apply, (join, reset)))
        # 先接受邀请则原店不能再重设。先重设则旧会话退出，邀请仍待确认。
        self.assertIn(result, ((200, 409), (401, 200)))
        joined = result[0] == 200
        me = Client().login(w.phone, "onlyme123" if joined else "newpass12").get("/me")
        self.assertEqual({row["id"] for row in me["companies"]}, {a.id, b.id} if joined else {a.id})
        self.assertEqual(len(me["invites"]), 0 if joined else 1)

    def test_joining_needs_the_code(self):
        """别人拿我的手机号抢先注册过，也冒充不了我：别家添加这个手机号时，要填那家当面给的加入码才进得去。"""
        thief, b = Shop("抢注的"), Shop("正经公司")
        x = thief.staff("sales")                                                       # 抢注的人知道初始密码
        known = {"phone": x.phone, "name": "小周", "role": "finance"}
        r = b.post("/members", known)
        self.assertEqual(len(r["code"]), 6)
        me = x.get("/me")
        self.assertEqual(([c["name"] for c in me["companies"]], [c["name"] for c in me["invites"]]), (["抢注的"], ["正经公司"]))
        self.refused(403, "你不在这家企业里", x.post, "/choose", {"company": b.id})
        self.assertEqual(next(m["code"] for m in b.get("/members")["rows"] if m["phone"] == x.phone), r["code"])
        self.refused(409, "只能由本人修改密码", b.post, f"/members/{r['account']}/password", {"password": "newpass12"})      # 还没加入，那家也不能改他的密码
        join = lambda code, **k: x.post("/join", {"company": b.id, "code": code, **k})
        self.refused(422, "别人设的", join, r["code"])                                  # 初始密码别人知道，要先换掉
        self.refused(422, "别人设的", join, r["code"], password="test1234")
        join(r["code"].lower() + " ", password="onlyme123")                             # 大小写、空格都不要紧
        self.assertEqual(x.get("/me")["company"]["name"], "正经公司")
        self.refused(401, "手机号或密码不对", Client().login, x.phone)
        self.refused(404, "已经加入", join, r["code"])
        y = thief.staff("sales")
        self.refused(404, "没有邀请你", y.post, "/join", {"company": b.id, "code": "000000"})
        good = b.post("/members", known | {"phone": y.phone})["code"]
        for _ in range(5):
            self.refused(403, "加入码不对", y.post, "/join", {"company": b.id, "code": "000000"})
        self.refused(429, "错误次数太多", y.post, "/join", {"company": b.id, "code": good, "password": "onlyme123"})

    def test_vendor_sets_a_new_password(self):
        """给买家开通时，手机号要是被人抢先注册过，核实后选重设，原来的马上失效。买家忘了密码，我们核实以后重设。"""
        from .support import make_ops_staff
        boss = make_ops_staff(role="admin")
        thief = Shop()
        x = thief.staff("sales")
        new = {"phone": x.phone, "owner": "钱老板", "name": "真买家", "seats": 3, "expires": "2099-01-01"}
        self.refused(422, "密码", boss.post, "/vendor/companies", new)
        self.refused(409, "已经有账号", boss.post, "/vendor/companies", new | {"password": "fromvendor1"})
        self.refused(422, "填写原因", boss.post, "/vendor/companies", new | {"password": "fromvendor1", "existing": "reset", "reason": " "})
        x.get("/me")                                                                    # 没开成，原来的登录不受影响
        self.assertEqual(boss.get("/vendor/companies", q="真买家")["count"], 0)
        boss.post("/vendor/companies", new | {"password": "fromvendor1", "existing": "reset", "reason": "电话核实是本人"})
        self.refused(401, "已过期", x.get, "/me")
        self.refused(401, "手机号或密码不对", Client().login, x.phone)
        real = Client().login(x.phone, "fromvendor1")
        self.assertIn("真买家", [c["name"] for c in real.get("/me")["companies"]])
        self.refused(409, "只能由本人修改密码", thief.post, f"/members/{real.get('/me')['account']['id']}/password", {"password": "newpass12"})
        self.assertEqual(boss.post("/vendor/password", {"phone": x.phone, "password": "again12345", "reason": "客户申请重置"}), {"name": "sales"})
        self.refused(401, "已过期", real.get, "/me")
        Client().login(x.phone, "again12345")
        self.refused(404, "还没有注册", boss.post, "/vendor/password", {"phone": "13711111111", "password": "again12345", "reason": "客户申请重置"})
        self.refused(403, "自己人", boss.post, "/vendor/password", {"phone": boss.phone, "password": "again12345", "reason": "客户申请重置"})
        self.refused(404, "不存在", thief.post, "/vendor/password", {"phone": x.phone, "password": "again12345", "reason": "客户申请重置"})

    def test_member_editor_cannot_climb(self):
        """只有“管理员工”权限的人，不能借别人的账号多看多做，也不能开出比自己范围大的账号。"""
        s = self.filled()
        hr, cashier, seller = s.staff("sales", perms=["member.edit", "sale.view", "sale.edit"], own_only=False), s.staff("finance"), s.staff("sales", perms=["sale.view"])
        self.refused(403, "请让老板来重设", hr.post, f"/members/{cashier.account}/password", {"password": "newpass12"})
        self.refused(403, "请让老板来改", hr.put, f"/members/{cashier.account}", {"name": "x", "role": "sales", "perms": ["sale.view"]})
        hr.post(f"/members/{seller.account}/password", {"password": "newpass12"})
        s.put(f"/members/{hr.account}", {"name": "hr", "role": "sales", "perms": ["member.edit", "sale.view"], "own_only": True, "warehouses": [s.wh]})
        self.refused(403, "请让老板来重设", hr.post, f"/members/{seller.account}/password", {"password": "newpass12"})
        b = s.warehouse("分店")
        new = {"phone": "13700000021", "name": "小吴", "password": "test1234", "role": "sales", "perms": ["sale.view"], "own_only": False}
        self.refused(422, "能用的仓库", hr.post, "/members", new | {"warehouses": [b]})
        got = hr.post("/members", new)["account"]
        m = next(m for m in s.get("/members")["rows"] if m["account"] == got)
        self.assertEqual((m["own_only"], m["warehouses"]), (True, [s.wh]))

    def test_companies_cannot_touch_each_other(self):
        """拿着别家的编号去看、去改、去引用，一律不行。"""
        a, b = self.filled(), self.filled()
        cash = a.cash("receive", 5, a.c, auto=True)
        staff = a.staff("sales").account
        a.post("/categories", {"name": "饮料"})
        cat = a.get("/categories")["rows"][0]["id"]
        for path in (f"/products/{a.p}", f"/parties/{a.c}", f"/docs/{a.sale}", f"/cash/{cash}", "/files/1"):
            self.refused(404, "", b.get, path)
        self.refused(404, "", b.get, f"/parties/{a.c}/statement", since=a.today, until=a.today)
        ok = {"name": "x", "unit": "瓶"}
        for fn, args in ((b.put, (f"/products/{a.p}", ok)), (b.put, (f"/parties/{a.c}", {"kind": "customer", "name": "x"})), (b.put, (f"/warehouses/{a.wh}", {"name": "x"})), (b.put, (f"/funds/{a.funds['现金']}", {"name": "x"})),
                         (b.put, (f"/members/{staff}", {"name": "x", "role": "sales"})), (b.act, (a.sale, "void")), (b.post, (f"/cash/{cash}/void",)), (b.post, (f"/cash/{cash}/settle", {"auto": True}))):
            self.refused(404, "", fn, *args)
        self.refused(422, "商品不存在", b.doc, "sale", [(a.p, 1, 3)], party=b.c)
        self.refused(422, "请选择客户", b.doc, "sale", [(b.p, 1, 3)], party=a.c)
        self.refused(422, "仓库不存在", b.doc, "sale", [(b.p, 1, 3)], party=b.c, warehouse=a.wh)
        self.refused(422, "资金账户不存在", b.cash, "receive", None, b.c, funds=[{"fund": a.funds["现金"], "amount": "1"}])
        self.refused(422, "资金账户不存在", b.doc, "sale", [(b.p, 1, 3)], party=b.c, paid="3", paid_fund=a.funds["现金"])
        self.refused(409, "不存在", b.cash, "receive", 5, b.c, allocs=[{"doc": a.sale, "amount": "5"}])
        self.refused(409, "", b.doc, "sale_return", [{"product": b.p, "qty": "1", "price": "3", "src_line": 1}], party=b.c, src=a.sale)
        self.refused(409, "不存在", b.product, "y", category=cat)
        self.assertEqual(b.get("/docs", type="sale", party=a.c)["count"], 0)
        for s in (a, b):
            check(self, s.id)

    def test_database_itself_blocks_other_companies(self):
        """就算程序写错了漏加条件，数据库也只给当前企业的数据；流水和日志改不了。"""
        a, b = self.filled(), self.filled()

        async def go():
            conn = await asyncpg.connect(DB.url("erp_app", "biz0"))
            with self.assertRaises(asyncpg.PostgresError):
                await conn.fetch("SELECT * FROM doc")                                  # 没说是哪家企业，什么都查不到
            async with conn.transaction():
                await conn.execute("SELECT set_config('app.company', $1, true)", str(a.id))
                for t in ("doc", "doc_line", "product", "party", "stock", "stock_move", "party_move", "member", "log"):
                    self.assertEqual({r["company"] for r in await conn.fetch(f"SELECT company FROM {t}")}, {a.id}, t)
                self.assertEqual([r["id"] for r in await conn.fetch("SELECT id FROM tenant")], [a.id])
                self.assertEqual(await conn.execute("UPDATE party SET note = 'x' WHERE company = $1", b.id), "UPDATE 0")
            for sql in (f"INSERT INTO party(company, kind, name) VALUES ({b.id}, 'customer', 'x')", "UPDATE stock_move SET qty = 1", "DELETE FROM log", "DELETE FROM doc", "ALTER TABLE doc ADD x int", "ALTER TABLE doc DISABLE ROW LEVEL SECURITY"):
                with self.assertRaises(asyncpg.InsufficientPrivilegeError, msg=sql):
                    async with conn.transaction():
                        await conn.execute("SELECT set_config('app.company', $1, true)", str(a.id))
                        await conn.execute(sql)
            await conn.close()
        asyncio.run(go())

    def test_login(self):
        s = Shop()
        self.refused(401, "请先登录", Client().get, "/products")
        for _ in range(5):
            self.refused(401, "手机号或密码不对", Client().login, s.phone, "wrong")
        self.refused(429, "错误次数太多", Client().login, s.phone)                     # 连错 5 次，对的密码也要等 10 分钟
        self.refused(401, "手机号或密码不对", Client().login, "13712345678")
        s.get("/me")                                                                    # 已经登录的人不受影响
        jar = next(c for c in s.http.cookies.jar if c.name == "erp_session")
        self.assertTrue(jar.has_nonstandard_attr("HttpOnly"))
        self.assertEqual(jar.get_nonstandard_attr("SameSite"), "lax")
        self.assertFalse(rows("SELECT 1 FROM session WHERE token = $1", jar.value.encode(), db_name="platform"))
        evil = Client()                                                                 # 别的网站借用户的 Cookie 发请求，没有自定义请求头
        evil.http.cookies, evil.http.headers = s.http.cookies, {}
        self.refused(403, "请求来源不对", evil.put, "/settings", {})
        phone = Client()                                                                # 手机 App 用凭证登录
        phone.http.headers["X-ERP-App"] = "1"
        token = phone.post("/login", {"phone": self.filled().phone, "password": "test1234"})["token"]
        app = Client()
        app.http.headers = {"Authorization": f"Bearer {token}"}
        self.assertEqual(app.get("/products")["count"], 1)
        app.post("/logout")
        self.refused(401, "已过期", app.get, "/products")

    def test_apps_call_from_their_own_address(self):
        """手机 App 的页面不在服务器的地址上：它的预检要放行，带凭证能用；别的网站不放行，谁都不许带 Cookie 跨域。App 太旧就请他升级。"""
        from erp import config          # 要等测试环境设好以后再读配置
        s = self.filled()
        login = httpx.post(f"http://127.0.0.1:{PORT}/api/login", json={"phone": s.phone, "password": "test1234"}, headers={"X-ERP-App": "1"})
        token = login.json()["token"]
        ask = lambda origin: httpx.options(f"http://127.0.0.1:{PORT}/api/docs", headers={"Origin": origin, "Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "authorization,content-type,x-erp-version"})
        for origin in ("capacitor://localhost", "https://localhost"):
            r = ask(origin)
            self.assertEqual((r.status_code, r.headers.get("access-control-allow-origin")), (200, origin))
            self.assertNotIn("access-control-allow-credentials", r.headers)
        self.assertNotIn("access-control-allow-origin", ask("https://evil.example").headers)
        app = httpx.Client(base_url=f"http://127.0.0.1:{PORT}/api", headers={"Authorization": f"Bearer {token}", "Origin": "capacitor://localhost", "X-ERP-Version": "1.0.0"})
        r = app.get("/products")
        self.assertEqual((r.status_code, r.headers.get("access-control-allow-origin"), r.json()["count"]), (200, "capacitor://localhost", 1))
        self.assertIn("content-disposition", r.headers.get("access-control-expose-headers", "").lower())
        old, config.MIN_APP_VERSION = config.MIN_APP_VERSION, "1.2.0"
        try:
            r = app.get("/products")
            self.assertEqual((r.status_code, r.json()["code"], r.json()["need"]), (426, "upgrade", "1.2.0"))
            self.assertEqual(r.headers.get("access-control-allow-origin"), "capacitor://localhost")       # App 读得到这句提示
            app.headers["X-ERP-Version"] = "1.10.0"                                                      # 按段比，1.10 比 1.2 新
            self.assertEqual(app.get("/products").status_code, 200)
            app.headers["X-ERP-Version"] = "dev"                                                          # 看不懂的版本号当最旧
            self.assertEqual(app.get("/products").status_code, 426)
            self.assertEqual(s.get("/products")["count"], 1)                                             # 网页不带版本号，不受影响
        finally:
            config.MIN_APP_VERSION = old
            app.close()

    def test_face_login(self):
        """面容 ID 登录：设备钥匙能换来新的登录；钥匙不对会锁；别人关不掉我的；本人关掉、改了密码以后都作废。"""
        s = self.filled()
        app = lambda: (c := Client(), c.http.headers.update({"X-ERP-App": "1"}), c)[2]
        d = s.post("/devices", {"name": "iPhone"})
        token = app().post("/login/device", {"id": d["id"], "secret": d["secret"]})["token"]
        phone = Client()
        phone.http.headers["Authorization"] = f"Bearer {token}"
        self.assertEqual(phone.get("/products")["count"], 1)                                      # 刷脸进来，直接就在原来的企业里
        self.refused(401, "已经失效", app().post, "/login/device", {"id": d["id"], "secret": "x" * 43})
        self.refused(404, "没有开面容 ID", self.filled().call, "DELETE", f"/devices/{d['id']}")   # 别人关不掉我的
        s.call("DELETE", f"/devices/{d['id']}")
        self.refused(401, "已经失效", app().post, "/login/device", {"id": d["id"], "secret": d["secret"]})
        d = s.post("/devices", {"name": "iPhone"})
        s.post("/password", {"old": "test1234", "new": "better123"})                                # 改了密码，面容 ID 也要重新开
        self.refused(401, "已经失效", app().post, "/login/device", {"id": d["id"], "secret": d["secret"]})
        s.get("/me")                                                                               # 自己这边还登录着
        d = s.post("/devices", {"name": "iPhone"})
        for _ in range(5):
            self.refused(401, "已经失效", app().post, "/login/device", {"id": d["id"], "secret": "y" * 43})
        self.refused(429, "错误次数太多", app().post, "/login/device", {"id": d["id"], "secret": d["secret"]})   # 连错 5 次，对的钥匙也要等
        many = [s.post("/devices", {"name": f"手机{i}"}) for i in range(6)]
        self.refused(401, "已经失效", app().post, "/login/device", {"id": many[0]["id"], "secret": many[0]["secret"]})   # 最多留 5 台，最早的作废
        app().post("/login/device", {"id": many[-1]["id"], "secret": many[-1]["secret"]})

    def test_apple_password_file(self):
        """iPhone 记住密码要用的文件：配置了才给，内容是允许存密码的 App。"""
        from erp import config
        r = httpx.get(f"http://127.0.0.1:{PORT}/.well-known/apple-app-site-association")
        self.assertEqual(r.status_code, 404)
        old, config.APPLE_APP_IDS = config.APPLE_APP_IDS, ["ABCDE12345.com.erp2.app"]
        try:
            r = httpx.get(f"http://127.0.0.1:{PORT}/.well-known/apple-app-site-association")
            self.assertEqual((r.status_code, r.headers["content-type"], r.json()), (200, "application/json", {"webcredentials": {"apps": ["ABCDE12345.com.erp2.app"]}}))
        finally:
            config.APPLE_APP_IDS = old

    def test_change_password(self):
        s = Shop()
        other = Client().login(s.phone)
        self.refused(403, "原密码不对", s.post, "/password", {"old": "xxxxxxxx", "new": "better123"})
        self.refused(422, "至少 8 位", s.post, "/password", {"old": "test1234", "new": "short"})
        s.post("/password", {"old": "test1234", "new": "better123"})
        s.get("/me")
        self.refused(401, "已过期", other.get, "/me")
        Client().login(s.phone, "better123")

    def test_expired_frozen_and_vendor(self):
        """厂商后台开通企业、续费、暂停；买家自己进不了后台。"""
        from .support import make_ops_staff
        s = Shop()
        self.refused(404, "不存在", s.get, "/vendor/companies")
        boss = make_ops_staff(role="admin")
        self.assertGreaterEqual(boss.get("/vendor/companies", q="测试")["count"], 1)
        target = next(r for r in boss.get("/vendor/companies")["rows"] if r["id"] == s.id)
        v = target["version"]
        renew = lambda **k: boss.post(f"/vendor/companies/{s.id}/action", {"action": "renew", "version": v, **k})
        self.refused(422, "不能早于今天", renew, expires="2020-01-01", reason="手误")
        self.refused(422, "操作原因", renew, expires="2099-01-01")
        s.get("/products")                                                              # 被拒的续期不影响客户使用
        rows("UPDATE company SET expires = '2020-01-01' WHERE id = $1", s.id, db_name="platform")
        self.refused(402, "请续费", s.get, "/products")
        self.assertIn("请续费", s.get("/me")["blocked"])
        v = boss.post(f"/vendor/companies/{s.id}/action", {"action": "renew", "version": v, "expires": "2099-01-01", "reason": "已续费"})["version"]
        v = boss.post(f"/vendor/companies/{s.id}/action", {"action": "freeze", "version": v, "reason": "测试冻结"})["version"]
        self.refused(403, "已暂停使用", s.get, "/products")
        v = boss.post(f"/vendor/companies/{s.id}/action", {"action": "unfreeze", "version": v, "reason": "测试恢复"})["version"]
        v = boss.post(f"/vendor/companies/{s.id}/action", {"action": "seats", "version": v, "seats": 1})["version"]
        s.get("/products")
        self.refused(402, "共 1 个", s.staff)
        new = boss.post("/vendor/companies", {"phone": "13600000001", "password": "first123", "owner": "赵老板", "name": "新客户", "seats": 3, "expires": "2099-01-01", "note": "合同 12 号"})["id"]
        c = Client().login("13600000001", "first123")
        self.assertEqual((c.get("/me")["company"]["name"], c.get("/me")["company"]["seats"]), ("新客户", 3))
        self.assertEqual(boss.get(f"/vendor/companies/{new}")["members"], 1)

    def test_signup_finishes_after_a_crash(self):
        """开通到一半断了：平台库登记了、业务库还没开账，老板下次登录自动补上。"""
        s = Shop()
        ref = rows("INSERT INTO company(name, owner, seats, expires) VALUES ('半截', $1, 5, '2099-01-01') RETURNING id", s.account, db_name="platform")[0]["id"]
        rows("INSERT INTO membership VALUES ($1, $2)", s.account, ref, db_name="platform")
        c = Client().login(s.phone)
        c.post("/choose", {"company": ref})
        self.assertEqual(c.get("/warehouses")["rows"][0]["name"], "主仓库")

    def test_files(self):
        a, b = Shop(), Shop()
        png = b"\x89PNG\r\n\x1a\n" + b"0" * 100
        ref = a.call("POST", "/files", content=png)["id"]
        self.assertEqual(a.get(f"/files/{ref}"), png)
        self.refused(404, "图片不存在", b.get, f"/files/{ref}")
        self.refused(415, "只能上传", a.call, "POST", "/files", content=b"<svg onload=alert(1)>")
        self.refused(413, "图片太大", a.call, "POST", "/files", content=b"\xff\xd8\xff" + b"0" * 3_000_000)
        self.refused(403, "管理商品", a.staff("sales").call, "POST", "/files", content=png)


class Keys(unittest.TestCase):
    def test_same_key_in_two_companies(self):
        """两家企业碰巧用了同一个重试编号，各算各的。"""
        key = uuid.uuid4().hex
        for s in (Shop(), Shop()):
            p = s.product(opening=[{"warehouse": s.wh, "qty": "5", "price": "1"}])
            r = s.post("/docs", {"key": key, "type": "sale", "warehouse": s.wh, "party": s.walkin, "approve": True, "lines": [{"product": p, "qty": "1", "price": "2"}]})
            self.assertNotIn("repeated", r)


if __name__ == "__main__":
    unittest.main()
