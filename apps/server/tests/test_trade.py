"""含税/未税、实际费用、储值、积分和定金。每笔都核对现金、往来与库存。"""

import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal as D

from .support import Client, Fail, Shop, check, rows


class Trade(unittest.TestCase):
    def setUp(self):
        s = self.s = Shop()
        self.c, self.v = s.party(), s.party("supplier")
        self.p = s.product("合金", trade_price=10, buy_price=6)
        self.fee = next(x["id"] for x in s.get("/cash-items")["rows"] if x["kind"] == "expense")
        self.addCleanup(check, self, s.id)
        s.put("/settings", {"wallet_enabled": True, "points_rate": "0.1"})

    def expense(self, amount, name="现金"):
        return dict(item=self.fee, fund=self.s.funds[name], amount=amount)

    def recharge(self, amount=80, bonus=20, **extra):
        return self.s.post(
            "/wallet", dict(key=uuid.uuid4().hex, party=self.c, amount=amount, bonus=bonus, fund=self.s.funds["微信"]) | extra
        )["id"]

    def wallet(self):
        data = self.s.get(f"/wallet/{self.c}")
        return D(data["balance"]), D(data["points"])

    def test_turn_remaining_value_across_three_deliveries_and_returns(self):
        s, p = self.s, self.p
        s.doc("stock_in", [(p, 30, 6)], reason="opening")
        sales = s.staff("sales")
        for typ, to, party in (("sale", "sale_return", self.c), ("purchase", "purchase_return", self.v),
                               ("sale_order", "sale", self.c), ("purchase_order", "purchase", self.v)):
            with self.subTest(typ):
                source = s.doc(typ, [(p, 10, 100)], party=party, discount=100,
                               **({"salesman": sales.account} if typ.startswith("sale") else {}))
                who = sales if typ.startswith("sale") else s
                total = discount = 0
                for remaining, qty in ((10, 4), (6, 3), (3, 3)):
                    info = who.get(f"/docs/{source}/turn", to=to)
                    row = info["lines"][0]
                    self.assertEqual((D(row["max"]), D(row["worth"]), D(info["worth"])),
                                     (remaining, remaining * 100, remaining * 100))
                    cut = D(row["worth"]) * qty / D(row["max"]) / D(info["worth"]) * D(info["discount"])
                    self.assertEqual(cut, qty * 10)
                    out = s.doc(to, [dict(row, qty=qty)], src=source, party=party, discount=str(cut), who=who)
                    detail = who.get(f"/docs/{out}")
                    total += D(detail["total"])
                    discount += D(detail["discount"])
                self.assertEqual((total, discount), (900, 100))

    def test_refund_after_open_balance_including_stale_draft(self):
        s, p = self.s, self.p
        s.doc("stock_in", [(p, 20, 30)], reason="opening")
        for typ, party, settle in [("sale", self.c, "receive"), ("purchase", self.v, "pay")]:
            with self.subTest(typ):
                source = s.doc(typ, [(p, 10, 100)], party=party)
                row = dict(product=p, qty=6, price=100, src_line=1)
                def back(paid, approve=True):
                    return s.doc(typ + "_return", [row], src=source, party=party, paid=paid, approve=approve)
                for amount in (200, 600):
                    with self.assertRaisesRegex(Fail, "先抵"):
                        back(amount)
                pay = s.cash(settle, 600, party, auto=True)
                draft = back(200, approve=False)
                s.post(f"/cash/{pay}/void")
                before = s.fund(), s.balance(party), s.stock(p)
                with self.assertRaisesRegex(Fail, "先抵"):
                    s.act(draft, "approve")
                self.assertEqual((s.fund(), s.balance(party), s.stock(p)), before)
                direct = back(0)
                self.assertEqual([D(s.get(f"/docs/{ref}")["settled"]) for ref in (source, direct)], [600, 600])
                self.assertEqual(s.fund(), 0)
                s.act(direct, "unapprove")
                s.cash(settle, 600, party, auto=True)
                s.act(draft, "approve")
                self.assertEqual(D(s.get(f"/docs/{source}")["settled"]), 1000)
                self.assertEqual(D(s.get(f"/docs/{draft}")["settled"]), 600)
                self.assertEqual(s.fund(), 400 if typ == "sale" else -400)
                s.act(draft, "unapprove")
                s.cash("refund" if typ == "sale" else "pay_back", 600, party)
                self.assertEqual(s.fund(), 0)

    def test_order_unknown_fund_cannot_be_reversed(self):
        s = self.s
        other = s.staff("manager", scopes={"funds": [s.funds["微信"]]})
        for typ, party in (("sale_order", self.c), ("purchase_order", self.v)):
            for fund in (None, s.funds["现金"]):
                d = s.doc(typ, [(self.p, 10, 5)], party=party, paid=21, paid_fund=fund)
                for action in ("unapprove", "void"):
                    with self.assertRaises(Fail):
                        s.act(d, action, who=other)
                    self.assertEqual(D(s.get(f"/docs/{d}")["deposit_left"]), 21)
                    self.assertEqual(s.fund(), 21 if typ == "sale_order" else -21)
                with self.assertRaises(Fail):
                    other.get(f"/docs/{d}")
                s.act(d, "void")
                self.assertEqual(s.fund(), 0)

    def test_partial_order_hidden_fulfillment_blocks_direct_drafts_and_approval(self):
        s = self.s
        staff = s.staff("manager", scopes={"funds": [s.funds["微信"]]})
        s.doc("stock_in", [(self.p, 10, 6)], reason="opening")
        for typ, who in (("sale", self.c), ("purchase", self.v)):
            with self.subTest(typ):
                order = s.doc(typ + "_order", [(self.p, 8, 10)], party=who, discount=8)
                opts = dict(src=order, party=who, discount=2)
                line = dict(product=self.p, qty=2, price=10, src_line=1)
                draft = s.doc(typ, [line], **opts, approve=False, who=staff)
                other = s.doc(typ, [line], **opts, paid=5, paid_fund=s.funds["现金"])
                with self.assertRaises(Fail):
                    staff.get(f"/docs/{other}")
                with self.assertRaisesRegex(Fail, "后续单据"):
                    staff.get(f"/docs/{order}/turn", to=typ)
                with self.assertRaisesRegex(Fail, "后续单据"):
                    s.doc(typ, [line], **opts, approve=False, who=staff)
                with self.assertRaisesRegex(Fail, "后续单据"):
                    s.act(draft, "approve", who=staff)
                self.assertEqual(D(s.get(f"/docs/{order}")["lines"][0]["done"]), 2)
                s.act(other, "unapprove")
                s.act(draft, "approve", who=staff)
                self.assertEqual(D(s.get(f"/docs/{order}")["lines"][0]["done"]), 2)

    def test_discount_floor_is_cumulative(self):
        s, manager = self.s, self.s.staff("manager")
        p = s.product(trade_price=100, min_price=90, buy_price=80)
        s.doc("stock_in", [(p, 10, 80)], reason="opening")
        line = dict(product=p, qty=1, price=100)
        draft = s.doc("sale", [line], party=self.c, discount=10, who=manager, approve=False)
        with self.assertRaisesRegex(Fail, "最低售价"):
            manager.put(f"/docs/{draft}", dict(key=uuid.uuid4().hex, type="sale", party=self.c, warehouse=s.wh,
                                              lines=[line], discount=20, version=1))
        source = s.doc("sale_order", [line], party=self.c, discount=10)
        with self.assertRaisesRegex(Fail, "最低售价"):
            s.doc("sale", [dict(line, src_line=1)], party=self.c, src=source, discount=20, who=manager)
        s.put("/settings", dict(above_buy=True))
        with self.assertRaisesRegex(Fail, "下限"):
            s.doc("sale", [line], party=self.c, discount=21)
        s.doc("sale", [line], party=self.c, discount=20)

    def test_source_warehouse_on_create_and_approve(self):
        s, p = self.s, self.p
        wh = s.warehouse("其他")
        s.doc("stock_in", [(p, 10, 2)], reason="opening")
        person = s.staff("manager", warehouses=[s.wh])
        for primary, line_wh in ((wh, wh), (s.wh, wh)):
            order = s.doc("sale_order", [dict(product=p, qty=2, price=5, warehouse=line_wh)], warehouse=primary, party=self.c)
            row = dict(product=p, qty=1, price=5, src_line=1)
            with self.assertRaises(Fail):
                s.doc("sale", [row], party=self.c, src=order, who=person)
            draft = s.doc("sale", [row], party=self.c, src=order, approve=False)
            with self.assertRaises(Fail):
                s.act(draft, "approve", who=person)
            self.assertEqual(D(s.get(f"/docs/{order}")["lines"][0]["done"]), 0)

    def test_blind_draft_keeps_per_line_price_and_tax(self):
        s, p = self.s, self.p
        s.put("/settings", dict(purchase_tax="net", purchase_rate=13))
        draft = s.doc("purchase", [dict(product=p, qty=2, price=9, tax_rate=13),
                                   dict(product=p, qty=3, price=7, tax_rate=5)], party=self.v, approve=False)
        person = s.staff("manager", see_cost=False, own_only=False)
        before = person.get(f"/docs/{draft}")["lines"]
        self.assertTrue(all("price" not in row for row in before))
        s.put("/settings", dict(purchase_tax="off"))
        head = dict(key=uuid.uuid4().hex, type="purchase", warehouse=s.wh, party=self.v, version=1, approve=False)
        with self.assertRaisesRegex(Fail, "启用税率"):
            s.put(f"/docs/{draft}", dict(head, lines=[dict(product=p, qty=3, price=9, tax_rate=9, previous=1)]))
        person.put(f"/docs/{draft}", dict(head, lines=[dict(product=p, qty=6, previous=2), dict(product=p, qty=7, previous=1)]))
        after = s.get(f"/docs/{draft}")["lines"]
        self.assertEqual([(D(x["price"]), D(x["qty"]), D(x["tax_rate"])) for x in after], [(7, 6, 5), (9, 7, 13)])

    def test_only_close_confirmed_orders(self):
        s = self.s
        draft = s.doc("sale_order", [(self.p, 3, 15)], party=self.c, approve=False)
        for action in ("close", "reopen"):
            with self.assertRaisesRegex(Fail, "已审核的订单"):
                s.act(draft, action)
        s.act(draft, "approve")
        s.act(draft, "close")
        s.act(draft, "close")
        self.assertTrue(s.get(f"/docs/{draft}")["closed"])
        s.act(draft, "reopen")
        self.assertFalse(s.get(f"/docs/{draft}")["closed"])

    def test_middle_return_rounding(self):
        s, p, c = self.s, self.p, self.c
        s.doc("stock_in", [(p, 3, "0.3333")], reason="opening")
        sale = s.doc("sale", [(p, 3, "3.3333")], party=c, expenses=[self.expense(1)])

        def back(q):
            return s.doc("sale_return", [dict(product=p, qty=q, price="3.3333", src_line=1)], src=sale, party=c)

        first = back(1)
        back(1)
        s.act(first, "unapprove")
        back(2)
        self.assertEqual((s.stock(p)[:2], self.wallet()[1]), ((3, 1), 0))

    def test_full_example_and_linked_undo(self):
        s, p, c = self.s, self.p, self.c
        s.doc("stock_in", [(p, 100, 6)], reason="opening")
        pre = s.doc("sale_order", [(p, 100, 10)], fee=40, paid=200, party=c)
        recharge = self.recharge()
        self.assertEqual(s.fund("微信"), 80)
        self.assertEqual(s.balance(c), -200)
        line = dict(product=p, qty=100, price=10, src_line=1)
        fields = dict(fee=40, party=c, src=pre, deposit=200, redeem=100, expenses=[self.expense(20), self.expense(5, "微信")])
        with self.assertRaises(Fail):
            s.doc("sale", [line], paid="740.01", **fields)
        sale = s.doc("sale", [line], paid=740, **fields)
        self.assertEqual((s.balance(c), s.fund(), s.fund("微信")), (0, 920, 75))
        self.assertEqual(self.wallet(), (0, 104))
        bill = s.get(f"/docs/{sale}")
        self.assertEqual((D(bill["cost"]), D(bill["settled"]), D(bill["total"])), (625, 1040, 1040))
        self.assertEqual(D(s.get("/reports/profit", since=s.today, until=s.today)["net"]), 415)
        with self.assertRaises(Fail):
            s.post(f"/wallet/{recharge}/void")
        back = s.doc("sale_return", [line | dict(qty=25)], src=sale, party=c)
        self.assertEqual((s.stock(p)[:2], self.wallet()), ((25, 150), (0, 78)))
        s.act(back, "unapprove")
        s.act(sale, "unapprove")
        self.assertEqual((s.fund(), s.fund("微信"), self.wallet(), s.stock(p)[:2]), (200, 80, (100, 0), (100, 600)))
        s.post(f"/wallet/{recharge}/void")
        s.post(f"/wallet/{recharge}/void")
        self.assertEqual(self.wallet(), (0, 0))
        self.assertEqual(s.fund("微信"), 0)
        self.assertEqual(s.get(f"/wallet/{c}")["count"], 6)
        with self.assertRaises(Fail):
            s.doc("sale_order", [(p, 1, 10)], party=c, paid=11)

    def test_inclusive_exclusive(self):
        s, p, v = self.s, self.p, self.v
        s.put("/settings", dict(sale_tax="gross", purchase_tax="net", sale_rate="13", purchase_rate="13"))
        ref = s.doc("purchase", [(p, 2, 100)], party=v, expenses=[self.expense(4)])
        bill = s.get(f"/docs/{ref}")
        self.assertEqual((D(bill["total"]), D(bill["tax"]), s.balance(v), s.fund(), s.stock(p)[:2]), (226, 26, 226, -4, (2, 230)))
        sale = s.doc("sale", [(p, 2, 226)], party=self.c, discount="22.6")
        out = s.get(f"/docs/{sale}")
        self.assertEqual((D(out["tax"]), D(out["total"])), (D("49.4"), D("429.4")))
        self.assertEqual(D(out["lines"][0]["tax_rate"]), 13)
        s.act(sale, "void")
        ret = s.doc("purchase_return", [dict(product=p, price=100, qty=1, src_line=1)], party=v, src=ref)
        self.assertEqual((s.balance(v), s.stock(p)[:2]), (113, (1, 115)))
        s.act(ret, "void")
        s.act(ref, "unapprove")
        self.assertEqual(s.fund(), 0)
        self.assertEqual(s.stock(p)[:2], (0, 0))

    def test_legacy_recharge_void_retries(self):
        s = self.s
        ref = self.recharge(amount=90, bonus=12)
        # 模拟储值凭证引入前的充值，资金单与储值流水直接关联。
        rows("UPDATE cash SET voucher=NULL WHERE company=$1 AND id=$2", s.id, ref)
        link = f"/wallet/{ref}/void"
        with self.assertRaises(Fail) as denied:
            s.staff("manager").post(link)
        self.assertEqual(denied.exception.status, 403)
        self.assertEqual(self.wallet(), (102, 0))
        with ThreadPoolExecutor(2) as pool:
            self.assertTrue(all(r["ok"] for r in pool.map(lambda who: who.post(link), [s, Client().login(s.phone)])))
        self.assertEqual((self.wallet(), s.fund("微信")), ((0, 0), 0))
        self.assertEqual([(r["delta"],r["bonus"]) for r in rows(
            "SELECT delta,bonus FROM wallet_move WHERE company=$1 AND cash=$2 AND undo",s.id,ref)], [(-102,-12)])

    def test_race_and_permissions(self):
        s, p, c = self.s, self.p, self.c
        s.doc("stock_in", [(p, 20, 5)], reason="opening")
        body = dict(key=uuid.uuid4().hex, party=c, amount=50, bonus=50, fund=s.funds["现金"])
        users = [s, Client().login(s.phone)]
        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(len(set(pool.map(lambda u: u.post("/wallet", body)["id"], users))), 1)

            def sale(u):
                try:
                    return s.doc("sale", [(p, 10, 10)], party=c, who=u, redeem=100)
                except Fail as e:
                    return e.status

            self.assertEqual(list(pool.map(sale, users)).count(409), 1)
        self.assertEqual((s.fund(), self.wallet(), s.stock(p)[0]), (50, (0, 10), 10))
        self.assertEqual(len(rows("SELECT * FROM wallet_move WHERE company=$1", s.id)), 2)
        who = s.staff("keeper")
        with self.assertRaises(Fail):
            who.post("/wallet", body | {"key": uuid.uuid4().hex})
        with self.assertRaises(Fail):
            who.get(f"/wallet/{c}")
        self.assertNotIn("wallet", who.get(f"/parties/{c}"))
        with self.assertRaises(Fail):
            s.doc("sale", [(p, 1, 10)], party=c, who=s.staff(), expenses=[self.expense(5)])
        with self.assertRaises(Fail):
            self.recharge(0)
        with self.assertRaises(Fail):
            self.recharge(party=Shop().party())
        s.put("/settings", dict(points_rate="0", wallet_enabled=False))
        s.doc("sale", [(p, 1, 10)], party=c)
        self.assertEqual(self.wallet(), (0, 10))
        with self.assertRaises(Fail):
            s.doc("sale", [(p, 1, 10)], party=c, redeem=1)

    def test_report_totals(self):
        s, p, c = self.s, self.p, self.c
        p2 = s.product("电池", attributes={"规格": "M"}, brand="红", secondary_unit="盒")
        rep = s.post("/salespeople", dict(name="代理"))["id"]
        receipt = s.doc(
            "purchase", [(p, 10, 3), dict(product=p2, qty=8, price=2, secondary=4)], party=self.v, expenses=[self.expense(1)]
        )
        ref = s.doc(
            "sale",
            [
                dict(product=p, qty=1, price=9, bundle="随身包"),
                dict(product=p2, qty=3, price=6, secondary=2, bundle="随身包"),
                dict(product=p2, qty=1, gift=True),
            ],
            party=c,
            salesman=rep,
            price_level="retail",
            expenses=[self.expense(2)],
            paid=10,
        )
        s.cash("receive", 2, c, auto=True)
        period = dict(since=s.today, until=s.today)
        for group in (
            "doc",
            "party",
            "party_group",
            "bundle",
            "product",
            "salesman",
            "employee",
            "warehouse",
            "attribute",
            "brand",
            "business",
        ):
            r = s.get("/reports/sales", group=group, **period)
            self.assertEqual(
                [D(r[k]) for k in ("amount", "paid", "settled", "outstanding", "expense", "gift_qty", "secondary")],
                [27, 10, 12, 15, 2, 1, 2],
                group,
            )
            if group == "doc":
                self.assertEqual((r["rows"][0]["key"], r["rows"][0]["docs"]), (ref, 1))
            if group == "employee":
                self.assertEqual(r["rows"][0]["key"], s.account)
            self.assertEqual(sum(D(x["paid"]) for x in r["rows"]), 10)
            self.assertEqual(D(r["inventory_cost"]) + 2, D(r["cost"]))
        drill = s.get("/reports/sales", within="doc", bucket=str(ref), group="bundle", **period)
        self.assertEqual(drill["count"], 2)
        self.assertEqual(drill["rows"][0]["name"], "随身包")
        self.assertEqual(D(drill["rows"][0]["amount"]), 27)
        self.assertEqual(s.get("/reports/sales", within="bundle", bucket="随身包", group="product", **period)["count"], 2)
        out = s.get("/reports/sales", group="warehouse", page=90, **period)
        self.assertEqual((out["rows"], D(out["amount"])), ([], 27))
        self.assertEqual(s.get("/reports/sales", gift="only", attribute="M", **period)["count"], 1)
        s.doc("purchase_return", [dict(product=p, qty=2, price=3, src_line=1)], party=self.v, src=receipt)
        r = s.get("/reports/purchases", **period, product=p, group="product")
        self.assertEqual((D(r["qty"]), D(r["return_rate"]), D(r["avg_price"])), (8, 20, 3))
        staff = s.staff("sales", own_only=False, perms=["report.view", "sale.view"])
        slim = staff.get("/reports/sales", group="doc", **period)["rows"][0]
        self.assertFalse(set(slim) & {"cost", "profit", "inventory_cost", "margin", "expense", "gross"})

    def test_sales_net_discounts(self):
        """有留存预收、退货抵欠款时，优惠只按已核销净额分摊。跨单、跨行取整后仍可回勾。"""
        s, c = self.s, self.c
        p, q = s.product("山茶"), s.product("咸饼")
        s.doc("stock_in", [(p, 8, 30), (q, 4, 40)], reason="opening")
        a = s.doc("sale", [(p, 2, 100), (q, 1, 100)], party=c)
        b = s.doc("sale", [(p, 3, 100)], party=c)
        ret = s.doc("sale_return", [(p, 1, 50)], party=c)
        cash = s.cash("receive", 460, c, discount=40, allocs=[dict(doc=a, amount=300), dict(doc=b, amount=120)])
        period = dict(since=s.today, until=s.today)
        report = lambda **kw: s.get("/reports/sales", **period, **kw)
        for group in (
            "product",
            "doc",
            "party",
            "business",
            "warehouse",
            "salesman",
            "brand",
            "bundle",
            "employee",
            "attribute",
            "month",
            "day",
            "category",
            "party_group",
        ):
            data = report(group=group)
            self.assertEqual(D(data["receipt_discount"]), D("33.60"))
            self.assertEqual(sum(D(r["net_profit"]) for r in data["rows"]), D(data["profit"]) - D("33.60"))
        self.assertEqual(D(report(within="doc", bucket=a)["receipt_discount"]), 24)
        self.assertEqual(D(report(product=q)["receipt_discount"]), 8)
        s.post(f"/cash/{cash}/settle", dict(allocs=[dict(doc=b, amount=130), dict(doc=ret, amount=50)]))
        self.assertEqual(D(report()["receipt_discount"]), 40)
        self.assertEqual(D(report(business="return")["receipt_discount"]), 0)
        self.assertNotIn("net_profit", s.staff("finance", scopes={"funds": [s.funds["现金"]]}).get("/reports/sales", **period))
        s.post(f"/cash/{cash}/void")
        self.assertEqual(D(report()["receipt_discount"]), 0)
