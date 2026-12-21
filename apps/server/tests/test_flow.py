"""业务流程：数量、成本、欠款、资金每一步都和手工算的对。"""
import datetime as dt
import time
import unittest
import uuid

from .support import D, Fail, Shop, check, rows


class Flow(unittest.TestCase):
    def setUp(self):
        self.s = Shop()

    def tearDown(self):
        check(self, self.s.id)

    def refused(self, status, words, fn, *a, **k):
        with self.assertRaises(Fail) as e:
            fn(*a, **k)
        self.assertEqual(e.exception.status, status, e.exception)
        self.assertIn(words, e.exception.body["error"])
        return e.exception.body

    def test_average_cost_sample(self):
        """两个仓各进 10 件（5 元、9 元），卖 3 件（12 元），再进 3 件（27 元），退回 1 件。"""
        s = self.s
        p, c, v, wh2 = s.product(), s.party(), s.party("supplier"), s.warehouse("二仓")
        s.doc("purchase", [(p, 10, 5)], party=v)
        s.doc("purchase", [(p, 10, 9)], party=v, warehouse=wh2)
        sale = s.doc("sale", [(p, 3, 12)], party=c)
        s.doc("purchase", [(p, 3, 27)], party=v)
        s.doc("sale_return", [{"product": p, "qty": "1", "price": "12", "src_line": 1}], party=c, src=sale)
        self.assertEqual(s.stock(p), (D(21), D(207), {s.wh: D(11), wh2: D(10)}))
        r = s.get("/reports/profit", since=s.today, until=s.today)
        self.assertEqual((D(r["revenue"]), D(r["cost"]), D(r["gross"])), (24, 14, 10))
        self.assertEqual(s.balance(c), 24)
        self.assertEqual(s.balance(v), 50 + 90 + 81)

    def test_units_and_prices(self):
        """按箱进、按瓶卖，库存都折成瓶。"""
        s = self.s
        p = s.product(buy_price="1", trade_price="1.5", retail_price="2", units=[{"name": "箱", "factor": "24", "trade_price": "33"}])
        v, c = s.party("supplier"), s.party()
        s.doc("purchase", [{"product": p, "unit": "箱", "qty": "2", "price": "24"}], party=v)
        self.assertEqual(s.stock(p)[:2], (48, 48))
        d = s.doc("sale", [{"product": p, "unit": "箱", "qty": "1", "price": "33"}, {"product": p, "qty": "3", "price": "1.5"}], party=c)
        self.assertEqual(s.stock(p)[:2], (21, 21))
        self.assertEqual(D(s.get(f"/docs/{d}")["total"]), D("37.5"))
        self.refused(422, "没有“包”这个单位", s.doc, "sale", [{"product": p, "unit": "包", "qty": "1", "price": "1"}], party=c)
        last = s.get("/products", party=c, kind="sale")["rows"][0]["last_price"]
        self.assertEqual({k: D(x) for k, x in last.items()}, {"箱": 33, "瓶": D("1.5")})

    def test_discount_fee_and_pay_now(self):
        """整单优惠和运费按金额摊到每一行，分到分；当场收的钱进账户并结清。"""
        s = self.s
        a, b, c = s.product("甲"), s.product("乙"), s.party()
        s.doc("stock_in", [(a, 10, 1), (b, 10, 2)], reason="other")
        d = s.get(f"/docs/{s.doc('sale', [(a, 1, '10'), (b, 2, '10')], party=c, discount='1', fee='5', paid='20', paid_fund=s.funds['微信'])}")
        self.assertEqual((D(d["goods"]), D(d["total"]), D(d["settled"]), D(d["open"])), (30, 34, 20, 14))
        self.assertEqual([D(x["net"]) for x in d["lines"]], [D("11.33"), D("22.67")])
        self.assertEqual((s.balance(c), s.fund("微信"), s.fund()), (14, 20, 0))
        self.refused(422, "优惠不能比货款还多", s.doc, "sale", [(a, 1, 10)], party=c, discount="11")
        # 九五折
        d = s.get(f"/docs/{s.doc('sale', [{'product': a, 'qty': '3', 'price': '9.99', 'rate': '95'}], party=c)}")
        self.assertEqual(D(d["total"]), D("28.47"))

    def test_receive_oldest_first_discount_and_prepaid(self):
        """收款先还最早的，抹零算优惠，多收的留着，下次开单自动抵。"""
        s = self.s
        p, c = s.product(), s.party()
        s.doc("stock_in", [(p, 100, 1)], reason="opening")
        one, two, three = (s.doc("sale", [(p, q, 10)], party=c) for q in (10, 20, 5))
        k = s.cash("receive", None, c, funds=[{"fund": s.funds["现金"], "amount": "100"}, {"fund": s.funds["微信"], "amount": "95"}], discount="5", auto=True)
        self.assertEqual([D(s.get(f"/docs/{x}")["settled"]) for x in (one, two, three)], [100, 100, 0])
        self.assertEqual((s.balance(c), s.fund(), s.fund("微信")), (150, 100, 95))
        s.cash("receive", 180, c, auto=True)
        self.assertEqual(s.balance(c), -30)
        four = s.doc("sale", [(p, 5, 10)], party=c)
        self.assertEqual(D(s.get(f"/docs/{four}")["settled"]), 30)
        self.assertEqual(s.balance(c), 20)
        # 作废第一笔收款：原来结清的单重新变成没结清
        s.post(f"/cash/{k}/void")
        self.assertEqual([D(s.get(f"/docs/{x}")["settled"]) for x in (one, two, three, four)], [0, 100, 50, 30])
        self.assertEqual((s.balance(c), s.fund(), s.fund("微信")), (220, 180, 0))
        s.post(f"/cash/{k}/void")        # 再点一次也没有影响
        self.assertEqual(s.balance(c), 220)

    def test_manual_settle(self):
        s = self.s
        p, c = s.product(), s.party()
        s.doc("stock_in", [(p, 100, 1)], reason="opening")
        one, two = s.doc("sale", [(p, 10, 10)], party=c), s.doc("sale", [(p, 10, 10)], party=c)
        self.refused(409, "只剩 100.00 没结清", s.cash, "receive", 150, c, allocs=[{"doc": one, "amount": "150"}])
        self.refused(409, "超过了这笔钱", s.cash, "receive", 50, c, allocs=[{"doc": one, "amount": "60"}])
        k = s.cash("receive", 120, c, allocs=[{"doc": two, "amount": "100"}])
        self.assertEqual(D(s.get(f"/cash/{k}")["spare"]), 20)
        s.post(f"/cash/{k}/settle", {"allocs": [{"doc": one, "amount": "20"}]})
        self.assertEqual((D(s.get(f"/docs/{one}")["open"]), D(s.get(f"/cash/{k}")["spare"])), (80, 0))
        s.post(f"/cash/{k}/release")
        self.assertEqual((D(s.get(f"/docs/{one}")["open"]), D(s.get(f"/docs/{two}")["open"]), s.balance(c)), (100, 100, 80))
        other = s.party()
        self.refused(409, "不存在", s.cash, "receive", 10, other, allocs=[{"doc": one, "amount": "10"}])
        self.assertEqual(s.balance(other), 0)

    def test_order_to_sale(self):
        """订单分两次发货，不能超发；发完就转不了。"""
        s = self.s
        p, c = s.product(), s.party()
        s.doc("stock_in", [(p, 100, 1)], reason="opening")
        o = s.doc("sale_order", [(p, 10, 8)], party=c, paid="20")
        self.assertEqual((s.stock(p)[0], s.balance(c)), (100, -20))          # 订单不动库存，定金先记预收
        t = s.get(f"/docs/{o}/turn", to="sale")
        self.assertEqual((D(t["lines"][0]["qty"]), D(t["lines"][0]["price"])), (10, 8))
        line = lambda q: [{"product": p, "qty": str(q), "price": "8", "src_line": 1}]
        one = s.doc("sale", line(4), party=c, src=o)
        self.assertEqual(D(s.get(f"/docs/{one}")["settled"]), 20)            # 定金自动抵到第一张销售单
        self.refused(409, "只剩 6", s.doc, "sale", line(7), party=c, src=o)
        self.assertEqual(s.get("/docs", type="sale_order", progress="open")["count"], 1)
        self.refused(409, "后续的销售单", s.act, o, "unapprove")
        two = s.doc("sale", line(6), party=c, src=o)
        self.assertEqual(s.get("/docs", type="sale_order", progress="open")["count"], 0)
        self.refused(409, "已经全部处理完", s.get, f"/docs/{o}/turn", to="sale")
        s.act(two, "unapprove")
        self.assertEqual(D(s.get(f"/docs/{o}/turn", to="sale")["lines"][0]["qty"]), 6)
        s.act(o, "close")
        self.refused(409, "已终止", s.act, two, "approve")
        s.act(o, "reopen")
        s.act(two, "approve")
        self.assertEqual(s.stock(p)[0], 90)

    def test_return_and_refund(self):
        """卖过的才能退，不能退多；已经收了钱的退货变成客户的余款，可以退现金。"""
        s = self.s
        p, c = s.product(), s.party()
        s.doc("purchase", [(p, 10, 6)], party=s.party("supplier"))
        d = s.doc("sale", [(p, 5, 10)], party=c, paid="50")
        line = lambda q: [{"product": p, "qty": str(q), "price": "10", "src_line": 1}]
        self.refused(409, "只剩 5", s.doc, "sale_return", line(6), party=c, src=d)
        r = s.doc("sale_return", line(2), party=c, src=d)
        self.assertEqual((s.balance(c), s.stock(p)[:2]), (-20, (7, 42)))
        self.refused(409, "后续的销售退货单", s.act, d, "unapprove")
        s.cash("refund", 20, c, auto=True)
        self.assertEqual((s.balance(c), s.fund(), D(s.get(f"/docs/{r}")["open"])), (0, 30, 0))
        # 当场退钱的退货单
        r2 = s.doc("sale_return", line(1), party=c, src=d, paid="10")
        self.assertEqual((s.balance(c), s.fund()), (0, 20))
        s.act(r2, "unapprove")
        self.assertEqual((s.balance(c), s.fund(), s.stock(p)[0]), (0, 30, 7))

    def test_return_offsets_sale(self):
        """收款时可以把退货单一起算：欠 100、退 30，只收 70 就两清。"""
        s = self.s
        p, c = s.product(), s.party()
        s.doc("stock_in", [(p, 100, 1)], reason="opening")
        d, r = s.doc("sale", [(p, 10, 10)], party=c), s.doc("sale_return", [(p, 3, 10)], party=c)
        self.assertEqual(s.balance(c), 70)
        k = s.cash("receive", 70, c, auto=True)
        self.assertEqual((s.balance(c), D(s.get(f"/docs/{d}")["open"]), D(s.get(f"/docs/{r}")["open"])), (0, 0, 0))
        s.act(r, "unapprove")                # 退货单反审核：这笔收款的核销整个重来
        self.assertEqual((s.balance(c), D(s.get(f"/docs/{d}")["open"]), D(s.get(f"/cash/{k}")["spare"])), (30, 100, 70))

    def test_unapprove_sale_puts_everything_back(self):
        s = self.s
        p, c = s.product(), s.party()
        s.doc("purchase", [(p, 10, "3.33")], party=s.party("supplier"))
        before = s.stock(p), s.balance(c), s.fund()
        d = s.doc("sale", [(p, 7, 9)], party=c, paid="30")
        s.cash("receive", 33, c, auto=True)
        s.act(d, "unapprove")
        self.assertEqual((s.stock(p), s.balance(c), s.fund()), (before[0], -33, 33))
        s.act(d, "approve")                  # 重新审核：当场收的钱再记一次，之前那 33 自动抵上
        self.assertEqual((s.stock(p)[0], s.balance(c), s.fund(), D(s.get(f"/docs/{d}")["open"])), (3, 0, 63, 0))
        s.act(d, "void")
        self.assertEqual((s.stock(p), s.balance(c), s.fund()), (before[0], -33, 33))
        self.refused(409, "已作废", s.act, d, "approve")

    def test_unapprove_purchase(self):
        """进的货已经卖掉就不能反审核；没卖掉就能，成本也退回去。"""
        s = self.s
        p, v = s.product(), s.party("supplier")
        one = s.doc("purchase", [(p, 10, 5)], party=v, paid="20")
        two = s.doc("purchase", [(p, 10, 7)], party=v)
        sale = s.doc("sale", [(p, 15, 10)], party=s.party())
        self.refused(409, "库存不够", s.act, two, "unapprove")
        s.act(sale, "unapprove")
        s.act(two, "unapprove")
        self.assertEqual((s.stock(p)[:2], s.balance(v), s.fund()), ((10, 50), 30, -20))
        s.act(one, "void")
        self.assertEqual((s.stock(p)[:2], s.balance(v), s.fund()), ((0, 0), 0, 0))

    def test_purchase_return_and_pay(self):
        s = self.s
        p, v = s.product(), s.party("supplier")
        d = s.doc("purchase", [(p, 10, 5)], party=v)
        s.doc("purchase_return", [{"product": p, "qty": "2", "price": "5", "src_line": 1}], party=v, src=d)
        self.assertEqual((s.stock(p)[:2], s.balance(v)), ((8, 40), 40))
        s.cash("pay", 38, v, discount="2", auto=True)
        self.assertEqual((s.balance(v), s.fund()), (0, -38))
        s.doc("purchase_return", [{"product": p, "qty": "8", "price": "5", "src_line": 1}], party=v, src=d, paid="40")
        self.assertEqual((s.stock(p)[:2], s.balance(v), s.fund()), ((0, 0), 0, 2))

    def test_return_at_other_price_keeps_books_sane(self):
        """按比成本高的价退货，剩下的货账面金额不会变成负数。"""
        s = self.s
        p, v = s.product(), s.party("supplier")
        s.doc("purchase", [(p, 10, 5)], party=v)
        s.doc("purchase_return", [(p, 9, 8)], party=v)
        qty, value, _ = s.stock(p)
        self.assertEqual((qty, value), (1, 5))
        r = s.get("/reports/profit", since=s.today, until=s.today)
        self.assertEqual(D(r["fix"]), 27)         # 退货多拿的钱，作为成本调整进利润

    def profit(self):
        return self.s.get("/reports/profit", since=self.s.today, until=self.s.today)

    def test_negative_stock(self):
        """先卖后补：补进来剩下的货按这次的进价算，前面卖掉那几件的成本差单独调整。反审核以后调整也退掉。"""
        s = self.s
        p, c = s.product(buy_price="4"), s.party()
        body = self.refused(409, "只有 0，要出 1", s.doc, "sale", [(p, 1, 10)], party=c)
        self.assertEqual((body["code"], body["products"]), ("short", [p]))
        self.assertEqual(s.get("/docs", type="sale")["count"], 0)           # 整张单都没留下
        s.put("/settings", {"allow_negative": True})
        s.doc("sale", [(p, 3, 10)], party=c)
        self.assertEqual(s.stock(p)[:2], (-3, -12))                          # 没有库存时按资料里的进价估成本
        buy = s.doc("purchase", [(p, 10, 5)], party=s.party("supplier"))
        self.assertEqual(s.stock(p)[:2], (7, 35))
        self.assertEqual((D(self.profit()["gross"]), D(self.profit()["fix"])), (30 - 12, -3))      # 卖的 3 件估 4 元，实际 5 元
        s.act(buy, "unapprove")
        self.assertEqual((s.stock(p)[:2], D(self.profit()["fix"])), ((-3, -12), 0))
        s.act(buy, "approve")
        s.doc("sale", [(p, 7, 10)], party=c)
        self.assertEqual((s.stock(p)[:2], D(self.profit()["net"])), ((0, 0), 100 - 50))            # 卖了 100 元，进货花了 50 元

    def test_transfer_count_in_out(self):
        s = self.s
        p, b = s.product(), s.warehouse("车上")
        s.doc("stock_in", [(p, 10, 6)], reason="opening")
        t = s.doc("transfer", [(p, 4)], to_warehouse=b)
        self.assertEqual(s.stock(p), (D(10), D(60), {s.wh: D(6), b: D(4)}))
        self.refused(422, "两个不同的仓库", s.doc, "transfer", [(p, 1)], to_warehouse=s.wh)
        self.refused(409, "只有 4", s.doc, "transfer", [(p, 5)], warehouse=b, to_warehouse=s.wh)
        s.act(t, "unapprove")
        self.assertEqual(s.stock(p)[2], {s.wh: 10, b: 0})
        # 盘点：账面 10，实际 8
        n = s.doc("count", [{"product": p, "qty": "8"}])
        self.assertEqual(s.stock(p)[:2], (8, 48))
        self.assertEqual(D(s.get(f"/docs/{n}")["lines"][0]["book"]), 10)
        s.act(n, "unapprove")
        s.act(n, "unapprove")                # 重复点也没有影响
        s.doc("count", [(p, 11)])
        self.assertEqual(s.stock(p)[:2], (11, 66))
        s.doc("stock_out", [(p, 1)], reason="loss")
        s.doc("stock_in", [(p, 2, 0)], reason="gift")                        # 赠送的货不花钱，摊低成本
        self.assertEqual(s.stock(p)[:2], (12, 60))
        r = s.get("/reports/profit", since=s.today, until=s.today)
        self.assertEqual((D(r["counted"]), D(r["stock_out"]), D(r["net"])), (6, 6, 0))
        self.refused(422, "出入库类型", s.doc, "stock_out", [(p, 1)], reason="乱写")

    def test_count_while_selling(self):
        """一边卖一边盘：按数的那一刻的账面算差异，数之前、数之后卖掉的都不会再扣一次。"""
        s = self.s
        p, c = s.product(), s.party()
        s.doc("stock_in", [(p, 20, 1)], reason="opening")
        n = s.doc("count", [(p, 19)], approve=False)                     # 数完 19 件（丢了 1 件）才卖 2 件
        s.doc("sale", [(p, 2, 5)], party=c)
        s.act(n, "approve")
        self.assertEqual(s.stock(p)[0], 17)
        s.doc("sale", [(p, 2, 5)], party=c)                              # 先卖 2 件再数，架上就是 15 件
        self.assertEqual(D(s.get(f"/docs/{s.doc('count', [(p, 15)])}")["lines"][0]["book"]), 15)
        self.assertEqual(s.stock(p)[0], 15)
        t = time.time()                                                  # 数完没马上保存，中间又卖了 3 件
        time.sleep(0.05)
        s.doc("sale", [(p, 3, 5)], party=c)
        n = s.doc("count", [{"product": p, "qty": "14", "ago": time.time() - t}], approve=False)
        self.assertEqual(D(s.get(f"/docs/{n}")["lines"][0]["book"]), 15)
        self.assertGreater(s.get(f"/docs/{n}")["lines"][0]["ago"], 0.05)
        s.act(n, "approve")
        self.assertEqual(s.stock(p)[0], 11)

    def test_two_people_count_one_shelf(self):
        """两个人先后数同一个货架，都数到 8 件，只调整一次。错盘的作废以后，也不影响另一张。"""
        s = self.s
        p = s.product()
        s.doc("stock_in", [(p, 10, 1)], reason="opening")
        a, b = s.doc("count", [(p, 8)], approve=False), s.doc("count", [(p, 8)], approve=False)
        s.act(a, "approve")
        s.act(b, "approve")
        self.assertEqual((s.stock(p)[0], D(s.get(f"/docs/{b}")["lines"][0]["book"])), (8, 8))
        wrong = s.doc("count", [(p, 1)])
        c = s.doc("count", [(p, 7)], approve=False)
        s.act(wrong, "void")
        s.act(c, "approve")
        self.assertEqual(s.stock(p)[0], 7)

    def test_refunded_deposit_is_gone(self):
        """定金退给客户以后，就不能再拿来抵下一张单。"""
        s = self.s
        p, c = s.product(), s.party()
        s.doc("stock_in", [(p, 100, 1)], reason="opening")
        k = s.cash("receive", 100, c)
        s.cash("refund", 70, c)
        self.assertEqual((s.balance(c), D(s.get(f"/parties/{c}")["spare"]), D(s.get(f"/cash/{k}")["spare"])), (-30, 30, 30))
        d = s.doc("sale", [(p, 10, 5)], party=c)
        self.assertEqual((s.balance(c), D(s.get(f"/docs/{d}")["open"])), (20, 20))
        self.refused(409, "超过了这笔钱", s.post, f"/cash/{k}/settle", {"allocs": [{"doc": d, "amount": "20"}]})
        s.cash("receive", 20, c, auto=True)
        self.assertEqual((s.balance(c), D(s.get(f"/docs/{d}")["open"])), (0, 0))

    def test_walkin_deposit_stays_with_its_order(self):
        """散客是很多人合用的：甲付的定金只抵甲的订单，不会抵到乙的单上。"""
        s = self.s
        p = s.product()
        s.doc("stock_in", [(p, 100, 1)], reason="opening")
        o = s.doc("sale_order", [(p, 10, 5)], party=s.walkin, paid="20")
        other = s.doc("sale", [(p, 1, 5)], party=s.walkin)
        self.assertEqual(D(s.get(f"/docs/{other}")["open"]), 5)
        d = s.doc("sale", [{"product": p, "qty": "10", "price": "5", "src_line": 1}], party=s.walkin, src=o, paid="30")
        self.assertEqual(D(s.get(f"/docs/{d}")["open"]), 0)

    def test_order_deposit_goes_to_its_own_sale(self):
        """客户以前还有余款时，订单转销售先用这张订单自己的定金。"""
        s = self.s
        p, c = s.product(), s.party()
        s.doc("stock_in", [(p, 100, 1)], reason="opening")
        old = s.cash("receive", 40, c)
        o = s.doc("sale_order", [(p, 10, 5)], party=c, paid="50")
        s.doc("sale", [{"product": p, "qty": "10", "price": "5", "src_line": 1}], party=c, src=o)
        self.assertEqual((D(s.get(f"/cash/{old}")["spare"]), s.balance(c)), (40, -40))

    def test_turning_shows_the_unused_deposit(self):
        """订单转销售单时要告诉开单的人：这张订单的定金还有多少没用。"""
        s = self.s
        p = s.product()
        s.doc("stock_in", [(p, 100, 1)], reason="opening")
        o, left = s.doc("sale_order", [(p, 10, 5)], party=s.walkin, paid="20"), lambda: D(s.get(f"/docs/{o}/turn", to="sale")["deposit"])
        self.assertEqual(left(), 20)
        part = lambda q: s.doc("sale", [{"product": p, "qty": str(q), "price": "5", "src_line": 1}], party=s.walkin, src=o)
        part(3)
        self.assertEqual(left(), 5)
        d = part(2)
        self.assertEqual((left(), D(s.get(f"/docs/{d}")["open"])), (0, 5))

    def test_return_settles_its_own_sale(self):
        """赊账卖的货退回来，原单欠的钱跟着减，不用等收款；反审核退货单就恢复。"""
        s = self.s
        p, c = s.product(), s.party()
        s.doc("stock_in", [(p, 100, 1)], reason="opening")
        line = lambda q: [{"product": p, "qty": str(q), "price": "10", "src_line": 1}]
        d = s.doc("sale", [(p, 10, 10)], party=c, paid="80")
        r = s.doc("sale_return", line(3), party=c, src=d)
        got = s.get(f"/docs/{d}"), s.get(f"/docs/{r}")
        self.assertEqual([D(x["open"]) for x in got], [0, 10])                  # 欠 20，退 30：抵掉 20，还要退 10
        self.assertEqual([m["type_name"] for m in got[0]["money"]], ["收款单", "退货抵欠款"])
        self.assertEqual((s.balance(c), s.get("/cash")["count"]), (-10, 1))      # 没有真的收钱，不出现在收付款列表里
        s.act(r, "unapprove")
        self.assertEqual((D(s.get(f"/docs/{d}")["open"]), s.balance(c)), (20, 20))
        s.act(r, "approve")
        s.cash("refund", 10, c, auto=True)
        self.assertEqual((D(s.get(f"/docs/{r}")["open"]), s.balance(c), s.fund()), (0, 0, 70))
        v = s.party("supplier")
        b = s.doc("purchase", [(p, 10, 5)], party=v)
        s.doc("purchase_return", [{"product": p, "qty": "4", "price": "5", "src_line": 1}], party=v, src=b)
        self.assertEqual((D(s.get(f"/docs/{b}")["open"]), s.balance(v)), (30, 30))

    def test_use_rest_of_a_receipt(self):
        """用掉一部分的收款，剩下的还能自动核销。"""
        s = self.s
        p, c = s.product(), s.party()
        s.doc("stock_in", [(p, 100, 1)], reason="opening")
        one = s.doc("sale", [(p, 6, 10)], party=c)
        k = s.cash("receive", 100, c, allocs=[{"doc": one, "amount": "60"}])
        two = s.doc("sale", [(p, 9, 10)], party=c)                                # 剩下的 40 自动抵到新单上
        self.assertEqual((D(s.get(f"/docs/{two}")["open"]), D(s.get(f"/cash/{k}")["spare"])), (50, 0))
        s.post(f"/cash/{k}/release")
        s.post(f"/cash/{k}/settle", {"allocs": [{"doc": one, "amount": "60"}]})
        s.post(f"/cash/{k}/settle", {"auto": True})
        self.assertEqual((D(s.get(f"/docs/{two}")["open"]), D(s.get(f"/cash/{k}")["spare"])), (50, 0))

    def test_turn_carries_discount_and_freight(self):
        """订单的整单优惠和运费跟着货走：发几成货带几成优惠，最后一次带完。退货按实际付的钱退，运费不退。"""
        s = self.s
        p, c = s.product(), s.party()
        s.doc("stock_in", [(p, 100, 1)], reason="opening")
        line = lambda q: [{"product": p, "qty": str(q), "price": "10", "src_line": 1}]
        o = s.doc("sale_order", [(p, 10, 10)], party=c, discount="10", fee="5")
        t = s.get(f"/docs/{o}/turn", to="sale")
        self.assertEqual([D(t[k]) for k in ("discount", "fee", "worth")] + [D(t["lines"][0]["worth"])], [10, 5, 100, 100])
        s.doc("sale", line(4), party=c, src=o, discount="4", fee="5")
        t = s.get(f"/docs/{o}/turn", to="sale")
        self.assertEqual([D(t[k]) for k in ("discount", "fee", "worth")], [6, 0, 60])
        d = s.doc("sale", line(6), party=c, src=o, discount="6")
        self.assertEqual(s.balance(c), 95)                                        # 和订单合计一样
        t = s.get(f"/docs/{d}/turn", to="sale_return")
        self.assertEqual([D(t[k]) for k in ("discount", "fee", "open")], [6, 0, 54])
        s.doc("sale_return", line(6), party=c, src=d, discount="6")
        self.assertEqual((D(s.get(f"/docs/{d}")["open"]), s.balance(c)), (0, 41))

    def test_linked_return_takes_only_that_sale(self):
        """有原单的退货单只能退原单里的货：不带原单行的会被拦下，不然同一件货能退两次。"""
        s = self.s
        p, q, c = s.product("甲"), s.product("乙"), s.party()
        s.doc("stock_in", [(p, 10, 1), (q, 10, 1)], reason="opening")
        d = s.doc("sale", [(p, 2, 10)], party=c)
        self.refused(409, "不是原单", s.doc, "sale_return", [(p, 2, 10)], party=c, src=d)
        self.refused(409, "不是原单", s.doc, "sale_return", [{"product": p, "qty": "2", "price": "10", "src_line": 1}, (q, 1, 10)], party=c, src=d)
        self.refused(409, "对不上", s.doc, "sale_return", [{"product": q, "qty": "1", "price": "10", "src_line": 1}], party=c, src=d)
        self.refused(409, "对不上", s.doc, "sale_return", [{"product": p, "qty": "1", "price": "10", "src_line": 1}], party=s.party(), src=d)
        self.refused(409, "对不上", s.doc, "stock_in", [(p, 1, 1)], reason="other", src=d)

    def test_return_in_pieces_gives_back_exact_cost(self):
        s = self.s
        p, c = s.product(), s.party()
        s.doc("stock_in", [(p, 3, "3.3333")], reason="opening")
        d = s.doc("sale", [(p, 3, 5)], party=c)
        for _ in range(3):
            s.doc("sale_return", [{"product": p, "qty": "1", "price": "5", "src_line": 1}], party=c, src=d)
        self.assertEqual((s.stock(p)[:2], D(self.profit()["gross"])), ((3, 10), 0))

    def test_pack_size_changed_after_the_order(self):
        """下单时 1 箱 12 瓶，后来改成 24 瓶：转销售还按下单时的 12 瓶，上次成交价也不再参考。"""
        s = self.s
        unit = lambda n: {"name": "可乐", "unit": "瓶", "code": "C1", "trade_price": "2", "units": [{"name": "箱", "factor": str(n)}]}
        p, c = s.post("/products", unit(12))["id"], s.party()
        s.doc("stock_in", [(p, 100, 1)], reason="opening")
        o = s.doc("sale_order", [{"product": p, "unit": "箱", "qty": "2", "price": "24"}], party=c)
        s.doc("sale", [{"product": p, "unit": "箱", "qty": "1", "price": "23"}], party=c)
        s.put(f"/products/{p}", unit(24))
        self.assertEqual(s.get("/products", party=c, kind="sale")["rows"][0]["last_price"], {})
        t = s.get(f"/docs/{o}/turn", to="sale")["lines"][0]
        self.assertEqual((t["unit"], D(t["qty"]), D(t["factor"])), ("箱", 2, 12))
        s.doc("sale", [{"product": p, "unit": "箱", "qty": "2", "price": "24", "src_line": 1}], party=c, src=o)
        self.assertEqual(s.stock(p)[0], 100 - 12 - 24)
        s.doc("sale", [{"product": p, "unit": "箱", "qty": "1", "price": "48"}], party=c)
        self.assertEqual(s.stock(p)[0], 100 - 12 - 24 - 24)

    def test_wrong_purchase_price_leaves_no_trace(self):
        """进价多打一个 0，作废以后：成本、利润、估成本用的最近进价都回到原来。"""
        s = self.s
        p, c, v = s.product(buy_price="5"), s.party(), s.party("supplier")
        s.put("/settings", {"allow_negative": True})
        s.act(s.doc("purchase", [(p, 10, 50)], party=v), "void")
        s.doc("sale", [(p, 1, 10)], party=c)
        self.assertEqual(s.stock(p)[:2], (-1, -5))
        s.doc("purchase", [(p, 1, 6)], party=v)
        s.act(s.doc("purchase", [(p, 10, 60)], party=v), "void")
        s.doc("sale", [(p, 1, 10)], party=c)
        self.assertEqual(s.stock(p)[:2], (-1, -6))                                # 退回到上一次进货的 6 元
        self.assertEqual(D(self.profit()["fix"]), -1)
        q = s.product()                                                            # 一开始没填进价，后来补上
        s.put(f"/products/{q}", {"name": "商品", "unit": "瓶", "buy_price": "3"})
        s.doc("sale", [(q, 2, 10)], party=c)
        self.assertEqual(s.stock(q)[:2], (-2, -6))

    def test_changed_content_is_not_called_saved(self):
        """保存时网络断了，改了数量再点保存：不能告诉他已经存好。内容没改才算重试。"""
        s = self.s
        p, c = s.product(), s.party()
        s.doc("stock_in", [(p, 10, 1)], reason="opening")
        body = {"key": uuid.uuid4().hex, "type": "sale", "warehouse": s.wh, "party": c, "approve": True, "lines": [{"product": p, "qty": "2", "price": "9"}]}
        d = s.post("/docs", body)
        self.assertEqual(s.post("/docs", body), d | {"repeated": True})
        got = self.refused(409, "没有存进去", s.post, "/docs", body | {"lines": [{"product": p, "qty": "3", "price": "9"}]})
        self.assertEqual((got["code"], got["id"], got["no"]), ("repeated", d["id"], d["no"]))
        self.assertEqual(s.stock(p)[0], 8)
        pay = {"key": uuid.uuid4().hex, "type": "receive", "party": c, "funds": [{"fund": s.funds["现金"], "amount": "5"}]}
        k = s.post("/cash", pay)
        self.assertEqual((s.post("/cash", pay)["id"], s.fund()), (k["id"], 5))
        self.assertEqual(self.refused(409, "没有存进去", s.post, "/cash", pay | {"funds": [{"fund": s.funds["现金"], "amount": "6"}]})["id"], k["id"])

    def test_totals_count_only_what_happened(self):
        """合计只算已审核的；反审核、作废和自己账户之间互转，都不会让收支和进出变大。"""
        s = self.s
        p, c = s.product(), s.party()
        s.doc("stock_in", [(p, 10, 1)], reason="opening")
        s.doc("sale", [(p, 1, 10)], party=c, paid="10")
        s.doc("sale", [(p, 1, 99)], party=c, approve=False)
        s.act(s.doc("sale", [(p, 5, 10)], party=c, paid="50"), "void")
        s.cash("move", None, funds=[{"fund": s.funds["现金"], "amount": "4"}, {"fund": s.funds["微信"], "amount": "4"}])
        r = s.get("/docs", type="sale")
        self.assertEqual((r["count"], D(r["total"]), D(s.get("/docs", type="sale", status="draft")["total"])), (2, 10, 99))
        r = s.get("/funds/moves")
        self.assertEqual((D(r["income"]), D(r["outgo"])), (10, 0))
        r = s.get("/funds/moves", fund=s.funds["现金"])
        self.assertEqual((D(r["income"]), D(r["outgo"])), (10, 4))
        r = s.get("/stock/moves", product=p)
        self.assertEqual((D(r["came"]), D(r["went"])), (10, 1))

    def test_switched_off_things_come_back(self):
        """停用以后又有了欠款、库存或余额，自动恢复使用，不会从列表里消失。"""
        s = self.s
        p, c = s.product("甲", code="A"), s.party(name="老张")
        s.doc("stock_in", [(p, 5, 1)], reason="opening")
        d, k = s.doc("sale", [(p, 5, 10)], party=c), s.cash("receive", 50, c, fund="微信", auto=True)
        s.cash("move", None, funds=[{"fund": s.funds["微信"], "amount": "50"}, {"fund": s.funds["现金"], "amount": "50"}])
        s.put(f"/products/{p}", {"name": "甲", "unit": "瓶", "code": "A", "active": False})
        s.put(f"/parties/{c}", {"kind": "customer", "name": "老张", "active": False})
        s.put(f"/funds/{s.funds['微信']}", {"name": "微信", "active": False})
        self.assertNotIn("老张", str(s.get("/parties", kind="customer")))
        s.post(f"/cash/{k}/void")
        self.assertIn("老张", str(s.get("/parties", kind="customer")))
        self.assertEqual(next((D(f["balance"]), f["active"]) for f in s.get("/funds")["rows"] if f["name"] == "微信"), (-50, True))
        s.act(d, "unapprove")
        self.assertEqual(D(s.get("/stock")["rows"][0]["qty"]), 5)

    def test_usual_goods_come_first(self):
        """开单挑商品、挑客户：这个客户常买的最前，其次是店里常卖的，没卖过的按新建的顺序。"""
        s = self.s
        a, b, c = (s.product(n, opening=[{"warehouse": s.wh, "qty": "100", "price": "1"}]) for n in ("甲", "乙", "丙"))
        x, y = s.party(name="老张", salesman=s.account), s.party(name="老李")
        for _ in range(3):
            s.doc("sale", [(b, 1, 2)], party=y)
        s.doc("sale", [(c, 1, 2)], party=x)
        names = lambda **f: [r["name"] for r in s.get("/products", hot="true", kind="sale", **f)["rows"]]
        self.assertEqual((names(party=x), names(party=y), names()), (["丙", "乙", "甲"], ["乙", "丙", "甲"], ["乙", "丙", "甲"]))
        self.assertEqual([r["name"] for r in s.get("/parties", kind="customer", hot="true")["rows"]][:3], ["散客", "老李", "老张"])
        man = s.staff(own_only=True, perms=["sale.view", "sale.edit", "customer.edit"])
        self.assertEqual([r["name"] for r in man.get("/products", hot="true", kind="sale", party=x)["rows"]], ["乙", "丙", "甲"])      # 老板名下的客户买过什么，不给只看自己的人看

    def test_two_people_edit_the_same_thing(self):
        """两个人同时打开同一个商品或客户，后保存的不能把先保存的悄悄改回去。"""
        s = self.s
        p, c = s.product("甲", code="A", trade_price="5"), s.party(name="老张")
        seen, who = s.get(f"/products/{p}")["version"], s.get(f"/parties/{c}")["version"]
        item, man = {"name": "甲", "unit": "瓶", "code": "A", "trade_price": "6"}, {"kind": "customer", "name": "老张", "phone": "1"}
        s.put(f"/products/{p}", item | {"version": seen})
        s.put(f"/parties/{c}", man | {"version": who})
        self.refused(409, "刚刚改过", s.put, f"/products/{p}", item | {"trade_price": "5", "note": "晚了一步", "version": seen})
        self.refused(409, "刚刚改过", s.put, f"/parties/{c}", man | {"phone": "2", "version": who})
        self.assertEqual((D(s.get(f"/products/{p}")["trade_price"]), s.get(f"/parties/{c}")["phone"]), (6, "1"))
        s.doc("sale_order", [(p, 1, 6)], party=c)                                # 开单、收款不算改资料
        s.put(f"/products/{p}", item | {"note": "重新打开再改", "version": seen + 1})
        s.put(f"/parties/{c}", man | {"phone": "2", "version": who + 1})

    def test_correcting_opening_keeps_its_date(self):
        """期初欠款改了数，日期还是当初那天，以前打给客户的对账单才对得上。"""
        s = self.s
        c = s.party(name="老客户", opening="500")
        day = (dt.date.fromisoformat(s.today) - dt.timedelta(days=40)).isoformat()
        for t in ("doc", "party_move"):
            rows(f"UPDATE {t} SET date = $2 WHERE company = $1", s.id, dt.date.fromisoformat(day))
        s.put(f"/parties/{c}", {"kind": "customer", "name": "老客户", "opening": "300"})
        st = s.get(f"/parties/{c}/statement", since=s.today, until=s.today)
        self.assertEqual((D(st["start"]), st["rows"]), (300, []))

    def test_gift_line(self):
        s = self.s
        p, c = s.product(), s.party()
        s.doc("stock_in", [(p, 10, 2)], reason="opening")
        d = s.get(f"/docs/{s.doc('sale', [(p, 5, 10), {'product': p, 'qty': '1', 'price': '10', 'gift': True}], party=c)}")
        self.assertEqual((D(d["total"]), D(d["cost"]), s.stock(p)[0]), (50, 12, 4))

    def test_money(self):
        """日常收支、互转、余额调整。"""
        s = self.s
        items = {i["name"]: i["id"] for i in s.get("/cash-items")["rows"]}
        s.cash("income", 100, item=items["其他收入"])
        e = s.cash("expense", 30, item=items["房租"], note="三月")
        s.cash("move", None, funds=[{"fund": s.funds["现金"], "amount": "50"}, {"fund": s.funds["银行卡"], "amount": "50"}])
        self.assertEqual((s.fund(), s.fund("银行卡")), (20, 50))
        s.post(f"/funds/{s.funds['银行卡']}/adjust", {"balance": "48.5", "note": "手续费"})
        self.assertEqual(s.fund("银行卡"), D("48.5"))
        self.refused(422, "收支项目", s.cash, "expense", 1, item=items["其他收入"])
        self.refused(422, "金额要大于 0", s.cash, "expense", 0, item=items["房租"])
        self.refused(409, "先转走再停用", s.put, f"/funds/{s.funds['银行卡']}", {"name": "银行卡", "active": False})
        r = s.get("/reports/profit", since=s.today, until=s.today)
        self.assertEqual((D(r["net"]), r["items"][1]["name"]), (70, "房租"))
        s.post(f"/cash/{e}/void")
        self.assertEqual((s.fund(), D(s.get("/reports/profit", since=s.today, until=s.today)["net"])), (50, 100))
        self.assertEqual(s.get("/cash", type="expense")["count"], 0)
        self.assertEqual(s.get("/cash", type="expense", status="void")["count"], 1)

    def test_cash_of_a_doc_cannot_be_voided_alone(self):
        s = self.s
        p, c = s.product(), s.party()
        s.doc("stock_in", [(p, 10, 2)], reason="opening")
        s.doc("sale", [(p, 1, 10)], party=c, paid="10")
        k = s.get("/cash", type="receive")["rows"][0]["id"]
        self.refused(409, "请对那张单反审核", s.post, f"/cash/{k}/void")
        self.refused(409, "请对那张单反审核", s.post, f"/cash/{k}/release")

    def test_opening_and_statement(self):
        """启用前的欠款能收、能对账。"""
        s = self.s
        p = s.product(opening=[{"warehouse": s.wh, "qty": "20", "price": "3"}])
        self.assertEqual(s.stock(p)[:2], (20, 60))
        c, pre, v = s.party(opening="500"), s.party(opening="-80"), s.party("supplier", opening="300")
        self.assertEqual((s.balance(c), s.balance(pre), s.balance(v)), (500, -80, 300))
        s.cash("receive", 200, c, auto=True)
        s.doc("sale", [(p, 10, 5)], party=c)
        st = s.get(f"/parties/{c}/statement", since=s.today, until=s.today)
        self.assertEqual((D(st["start"]), D(st["end"]), [D(r["after"]) for r in st["rows"]]), (0, 350, [500, 300, 350]))
        later = s.get(f"/parties/{c}/statement", since="2099-01-01", until="2099-12-31")
        self.assertEqual((D(later["start"]), D(later["end"]), later["rows"]), (350, 350, []))

    def test_opening_can_be_corrected(self):
        """期初填错了能改：旧的作废重做，已经收到的钱自动接着抵；多付的以后开单自动用掉。"""
        s = self.s
        p, c = s.product(opening=[{"warehouse": s.wh, "qty": "50", "price": "3"}]), s.party(name="老客户", opening="5000")
        s.cash("receive", 200, c, auto=True)
        body = {"kind": "customer", "name": "老客户"}
        s.put(f"/parties/{c}", body)                                             # 不传期初就不动它
        self.assertEqual((s.balance(c), D(s.get(f"/parties/{c}")["opening"])), (4800, 5000))
        s.put(f"/parties/{c}", body | {"opening": "500"})
        got = s.get(f"/parties/{c}")
        self.assertEqual((D(got["balance"]), D(got["opening"]), [(x["type"], D(x["open"])) for x in got["open"]], D(got["spare"])), (300, 500, [("debt", 300)], 0))
        s.put(f"/parties/{c}", body | {"opening": "-80"})
        got = s.get(f"/parties/{c}")
        self.assertEqual((D(got["balance"]), D(got["opening"]), got["open"], D(got["spare"])), (-280, -80, [], 280))
        d = s.doc("sale", [(p, 30, 10)], party=c)
        self.assertEqual((s.balance(c), D(s.get(f"/docs/{d}")["open"])), (20, 20))
        self.assertEqual((s.fund(), s.get("/cash", type="pre_in")["count"]), (200, 1))      # 期初多付的钱不动账户
        s.put(f"/parties/{c}", body | {"opening": "0"})
        self.assertEqual((s.balance(c), D(s.get(f"/docs/{d}")["open"])), (100, 100))
        s.put(f"/parties/{c}", body | {"opening": "-80"})                        # 已经有没结清的单，多付的马上抵上去
        self.assertEqual((s.balance(c), D(s.get(f"/docs/{d}")["open"])), (20, 20))
        v = s.party("supplier", name="厂家", opening="-60")
        s.doc("purchase", [(p, 1, 100)], party=v)
        self.assertEqual((s.balance(v), D(s.get(f"/parties/{v}")["open"][0]["open"])), (40, 40))
        self.refused(422, "没有这种收付款单", s.cash, "pre_in", 5, c)
        s.put("/settings", {"lock_date": s.today})
        self.refused(409, "已经结账", s.put, f"/parties/{c}", body | {"opening": "9"})
        self.assertIn("5,000.00 → 500.00", [r["detail"][5:] for r in s.get("/logs", q="老客户")["rows"]])

    def test_credit_limit(self):
        s = self.s
        p, c = s.product(), s.party(credit_limit="100")
        s.doc("stock_in", [(p, 100, 1)], reason="opening")
        seller = s.staff("sales")
        s.put(f"/parties/{c}", {"kind": "customer", "name": "限额客户", "credit_limit": "100"})
        s.doc("sale", [(p, 10, 10)], party=c, who=seller)
        self.refused(409, "超过额度", s.doc, "sale", [(p, 1, 10)], party=c, who=seller)
        s.doc("sale", [(p, 1, 10)], party=c, who=seller, paid="10")          # 当场付清就可以
        s.doc("sale", [(p, 1, 10)], party=c)                                  # 老板可以放行

    def test_lock_date(self):
        s = self.s
        p, c = s.product(), s.party()
        s.doc("stock_in", [(p, 10, 2)], reason="opening")
        d = s.doc("sale", [(p, 1, 10)], party=c)
        k = s.cash("receive", 3, c, auto=True)
        s.put("/settings", {"lock_date": s.today})
        for fn, a in ((s.act, (d, "unapprove")), (s.act, (d, "void")), (s.post, (f"/cash/{k}/void",)), (s.cash, ("receive", 1, c))):
            self.refused(409, "已经结账", fn, *a)
        self.refused(409, "已经结账", s.doc, "sale", [(p, 1, 10)], party=c)
        s.put("/settings", {"lock_date": ""})
        s.act(d, "unapprove")

    def test_draft_and_versions(self):
        """没审核的单可以改，两个人同时改时后保存的会被拦下。"""
        s = self.s
        p, c = s.product(), s.party()
        s.doc("stock_in", [(p, 10, 2)], reason="opening")
        d = s.doc("sale", [(p, 1, 10)], party=c, approve=False)
        self.assertEqual((s.stock(p)[0], s.balance(c)), (10, 0))
        body = {"key": uuid.uuid4().hex, "type": "sale", "warehouse": s.wh, "party": c, "version": 1, "lines": [{"product": p, "qty": "2", "price": "9"}]}
        s.put(f"/docs/{d}", body)
        self.assertTrue(s.put(f"/docs/{d}", body)["repeated"])                 # 没收到回复又发一次，不算冲突
        self.refused(409, "刚被别人改过", s.put, f"/docs/{d}", body | {"note": "别人改的"})
        s.put(f"/docs/{d}", body | {"version": 2, "approve": True})
        self.assertTrue(s.put(f"/docs/{d}", body | {"version": 2, "approve": True})["repeated"])
        self.assertEqual((s.stock(p)[0], s.balance(c)), (8, 18))
        self.refused(409, "要先反审核", s.put, f"/docs/{d}", body | {"version": 4})
        s.act(d, "approve")                                                    # 重复审核没有影响
        self.assertEqual(s.stock(p)[0], 8)

    def test_bad_input_is_explained(self):
        s = self.s
        p, c = s.product(), s.party()
        self.refused(422, "第 1 行数量", s.doc, "sale", [(p, "-1", 10)], party=c)
        self.refused(422, "第 1 行单价", s.doc, "sale", [(p, 1, "1.23456")], party=c)
        self.refused(422, "数量要大于 0", s.doc, "sale", [(p, 0, 1)], party=c)
        self.refused(422, "请选择客户", s.doc, "sale", [(p, 1, 1)])
        self.refused(422, "请选择客户", s.doc, "sale", [(p, 1, 1)], party=s.party("supplier"))
        self.refused(422, "不能是将来", s.doc, "sale", [(p, 1, 1)], party=c, date="2099-01-01")
        self.refused(422, "没有这种单据", s.doc, "debt", [(p, 1, 1)], party=c)
        self.refused(409, "编号已经有了", lambda: (s.product(code="A1"), s.product(code="A1")))
        n = s.product(code="B1", opening=[{"warehouse": s.wh, "qty": "1", "price": "1"}])
        self.refused(409, "还有库存", s.put, f"/products/{n}", {"code": "B1", "name": "x", "unit": "瓶", "active": False})
        self.refused(409, "条码已经用在", lambda: (s.product(barcode="69"), s.product(units=[{"name": "箱", "factor": "2", "barcode": "69"}])))
        self.refused(422, "散客收的钱不能比这张单多", s.doc, "sale", [(p, 1, 1)], party=s.walkin, paid="5")

    def test_flow_report(self):
        s = self.s
        p, c = s.product("甲"), s.party()
        s.doc("purchase", [(p, 10, 5)], party=s.party("supplier"))
        s.doc("sale", [(p, 4, 8)], party=c)
        s.doc("stock_out", [(p, 1)], reason="loss")
        r = s.get("/reports/flow", since=s.today, until=s.today)["rows"][0]
        self.assertEqual([D(r[k]) for k in ("start", "bought", "sold", "other", "left")], [0, 10, 4, -1, 5])
        self.assertEqual(s.get("/stock/moves", product=p)["count"], 3)

    def test_turn_off_auto_approve(self):
        """关掉“保存就生效”以后，普通员工只能存草稿，等店长审核。"""
        s = self.s
        p, c = s.product(), s.party()
        s.doc("stock_in", [(p, 10, 2)], reason="opening")
        seller, boss = s.staff("sales"), s.staff("manager")
        s.put("/settings", {"auto_approve": False})
        self.refused(403, "没有审核的权限", s.doc, "sale", [(p, 1, 10)], party=c, who=seller)
        d = s.doc("sale", [(p, 1, 10)], party=c, who=seller, approve=False)
        self.assertFalse(seller.get(f"/docs/{d}")["can"]["approve"])
        self.refused(403, "审核销售单", s.act, d, "approve", who=seller)
        s.act(d, "approve", who=boss)
        self.refused(403, "审核销售单", s.act, d, "unapprove", who=seller)
        self.assertEqual(s.stock(p)[0], 9)


if __name__ == "__main__":
    unittest.main()
