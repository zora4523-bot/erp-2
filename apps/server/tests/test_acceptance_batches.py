"""验收测试：批次和保质期。

这个文件定义“批次和保质期做完了”是什么样子，仓库主人审过。实现时不能改它；
觉得哪一条不对，停下来说明哪里不对。

接口约定：
- 商品资料：batched=true 表示按批次管理；shelf_days 是保质期天数，可以不填。
  GET /products/{id} 返回 batches：[{warehouse, batch, made, expires, qty}]，
  只列数量不为 0 的批次，到期早的在前。
- 入库的行（进货、其他入库）：batch 批号必填；made 生产日期、expires 到期日。
  只给 made 时，到期日 = made + shelf_days；算不出到期日就不让存。
  有原单的退货不用填，退回原单用的批次。
- 出库的行（销售、其他出库、调拨、进货退货）：batch 可以不填，不填就先出最早到期的，
  一行可以拆到几个批次；填了就只出这一批。GET /docs/{id} 的每一行带 batches：[{batch, qty}]，
  说明这一行实际用了哪些批次。
- 盘点按批次数，每行要写批号。
- 销售不卖过期的批次，过期的货只能用其他出库单出。按批次管理的商品不许负库存。
- GET /stock/expiring?days=N：N 天内到期的和已经过期的、还有货的批次，到期早的在前，
  每行有 product、warehouse、batch、expires、qty。只看得到自己能用的仓库。
- 不按批次管理的商品一切照旧。
"""
import datetime as dt
import threading
import unittest
import uuid

from .support import D, Client, Fail, Shop, check


class Batches(unittest.TestCase):
    def setUp(self):
        s = self.s = Shop()
        self.p = s.product("矿泉水", batched=True, shelf_days=180)
        self.supplier, self.customer = s.party("supplier"), s.party()

    def tearDown(self):
        check(self, self.s.id)
        self.adds_up(self.p)

    # ---- 小工具

    def day(self, n):
        return (dt.date.fromisoformat(self.s.today) + dt.timedelta(days=n)).isoformat()

    def line(self, qty, price=5, product=None, **kw):
        return {"product": product or self.p, "qty": str(qty), "price": str(price), **kw}

    def buy(self, batch, qty, expires):
        return self.s.doc("purchase", [self.line(qty, batch=batch, expires=expires)], party=self.supplier)

    def sell(self, qty, who=None, **kw):
        return self.s.doc("sale", [self.line(qty, 10, **kw)], party=self.customer, who=who)

    def lots(self, warehouse=None):
        """还有货的批次 {批号: 数量}；不给仓库就几个仓库加在一起。"""
        out = {}
        for b in self.s.get(f"/products/{self.p}")["batches"]:
            if warehouse in (None, b["warehouse"]) and D(b["qty"]):
                out[b["batch"]] = out.get(b["batch"], D(0)) + D(b["qty"])
        return out

    def used(self, doc):
        """这张单第一行实际用了哪些批次 {批号: 数量}。"""
        return {b["batch"]: D(b["qty"]) for b in self.s.get(f"/docs/{doc}")["lines"][0]["batches"]}

    def adds_up(self, product):
        """每个仓库里，各批次加起来等于这个仓库的库存。"""
        p = self.s.get(f"/products/{product}")
        for st in p["stocks"]:
            in_lots = sum((D(b["qty"]) for b in p["batches"] if b["warehouse"] == st["warehouse"]), D(0))
            self.assertEqual(in_lots, D(st["qty"]), f"{p['name']} 在仓库 {st['warehouse']}：各批次合计 {in_lots}，库存 {st['qty']}")

    def refused(self, status, words, fn, *a, **k):
        with self.assertRaises(Fail) as e:
            fn(*a, **k)
        if status:
            self.assertEqual(e.exception.status, status, e.exception)
        self.assertIn(words, e.exception.body["error"])

    # ---- 入库

    def test_expiry_from_production_date(self):
        """进货填生产日期，到期日按保质期算；直接填到期日的，照填的算。"""
        s = self.s
        s.doc("purchase", [self.line(10, batch="A", made=self.day(-10))], party=self.supplier)
        self.buy("B", 5, expires=self.day(30))
        got = [(b["batch"], b["made"], b["expires"], D(b["qty"])) for b in s.get(f"/products/{self.p}")["batches"]]
        self.assertEqual(got, [("B", None, self.day(30), 5), ("A", self.day(-10), self.day(170), 10)])

    def test_batch_and_expiry_are_required(self):
        """按批次管理的商品，入库不写批号、算不出到期日，都不让存。"""
        s = self.s
        self.refused(422, "批号", s.doc, "purchase", [self.line(1, expires=self.day(30))], party=self.supplier)
        q = s.product("散装饼干", batched=True)                      # 没填保质期
        self.refused(422, "到期日", s.doc, "purchase", [self.line(1, product=q, batch="X", made=self.day(-1))], party=self.supplier)
        self.refused(422, "到期日", s.doc, "stock_in", [self.line(1, product=q, batch="X")], reason="opening")
        self.assertEqual(s.get("/docs", type="purchase")["count"], 0)

    def test_plain_products_work_as_before(self):
        """不按批次管理的商品，不用填批号，也不会冒出批次。"""
        s = self.s
        q = s.product("购物袋")
        s.doc("purchase", [(q, 10, 1)], party=self.supplier)
        s.doc("sale", [(q, 3, 2)], party=self.customer)
        self.assertEqual(s.stock(q)[0], 7)
        self.assertEqual(s.get(f"/products/{q}")["batches"], [])

    # ---- 出库

    def test_sale_takes_the_earliest_expiry_first(self):
        """不指定批次就先出最早到期的，不够再从下一批拿，一行拆到两个批次。"""
        self.buy("LATE", 20, expires=self.day(200))
        self.buy("EARLY", 10, expires=self.day(30))                   # 后进的反而先到期
        self.assertEqual(self.used(self.sell(12)), {"EARLY": 10, "LATE": 2})
        self.assertEqual(self.lots(), {"LATE": 18})

    def test_sale_of_a_named_batch(self):
        """指定了批次就只出这一批；这一批不够，或者没有这一批，整张单都不存。"""
        s = self.s
        self.buy("LATE", 20, expires=self.day(200))
        self.buy("EARLY", 10, expires=self.day(30))
        self.assertEqual(self.used(self.sell(5, batch="LATE")), {"LATE": 5})
        self.refused(409, "只有 15", self.sell, 16, batch="LATE")
        self.refused(None, "NOPE", self.sell, 1, batch="NOPE")
        self.assertEqual(s.get("/docs", type="sale")["count"], 1)
        self.assertEqual(self.lots(), {"LATE": 15, "EARLY": 10})

    def test_void_and_unapprove_put_batches_back(self):
        """反审核、作废销售单，货回到原来的批次。"""
        s = self.s
        self.buy("LATE", 20, expires=self.day(200))
        self.buy("EARLY", 10, expires=self.day(30))
        d = self.sell(12)
        s.act(d, "unapprove")
        self.assertEqual(self.lots(), {"LATE": 20, "EARLY": 10})
        s.act(d, "approve")
        self.assertEqual(self.lots(), {"LATE": 18})
        s.act(d, "void")
        self.assertEqual(self.lots(), {"LATE": 20, "EARLY": 10})

    def test_returns_go_back_to_their_batch(self):
        """有原单的销售退货，退回原单出的那一批；有原单的进货退货，从原单进的那一批退。"""
        s = self.s
        self.buy("LATE", 20, expires=self.day(200))
        self.buy("EARLY", 10, expires=self.day(30))
        d = self.sell(5, batch="LATE")
        r = s.doc("sale_return", [{"product": self.p, "qty": "2", "price": "10", "src_line": 1}], party=self.customer, src=d)
        self.assertEqual(self.used(r), {"LATE": 2})
        self.assertEqual(self.lots(), {"LATE": 17, "EARLY": 10})
        b = self.buy("C", 5, expires=self.day(300))
        s.doc("purchase_return", [{"product": self.p, "qty": "2", "price": "5", "src_line": 1}], party=self.supplier, src=b)
        self.assertEqual(self.lots(), {"LATE": 17, "EARLY": 10, "C": 3})

    def test_transfer_keeps_batch_and_expiry(self):
        """调拨把批次原样带到另一个仓库，到期日不变，也是先调最早到期的。"""
        s = self.s
        van = s.warehouse("送货车")
        self.buy("EARLY", 10, expires=self.day(30))
        self.buy("LATE", 20, expires=self.day(200))
        s.doc("transfer", [self.line(12, price=0)], to_warehouse=van)
        self.assertEqual(self.lots(warehouse=van), {"EARLY": 10, "LATE": 2})
        self.assertEqual(self.lots(warehouse=s.wh), {"LATE": 18})
        on_van = {b["batch"]: b["expires"] for b in s.get(f"/products/{self.p}")["batches"] if b["warehouse"] == van}
        self.assertEqual(on_van, {"EARLY": self.day(30), "LATE": self.day(200)})

    def test_count_by_batch(self):
        """盘点按批次数：只调整数过的那一批；不写批号不让存。"""
        s = self.s
        self.buy("EARLY", 10, expires=self.day(30))
        self.buy("LATE", 20, expires=self.day(200))
        s.doc("count", [{"product": self.p, "qty": "8", "batch": "EARLY"}])
        self.assertEqual(self.lots(), {"EARLY": 8, "LATE": 20})
        self.refused(422, "批号", s.doc, "count", [{"product": self.p, "qty": "8"}])

    def test_expired_goods_are_not_sold(self):
        """过期的批次：自动挑的时候跳过，指名也不让卖；只能用其他出库单报损。"""
        s = self.s
        s.doc("stock_in", [self.line(5, batch="OLD", expires=self.day(-1))], reason="opening")
        self.buy("NEW", 10, expires=self.day(60))
        self.assertEqual(self.used(self.sell(3)), {"NEW": 3})
        self.refused(409, "过期", self.sell, 1, batch="OLD")
        self.refused(409, "只有 7", self.sell, 8)                     # 能卖的只剩 NEW 的 7 件
        s.doc("stock_out", [self.line(5, price=0, batch="OLD")], reason="loss")
        self.assertEqual(self.lots(), {"NEW": 7})

    def test_no_negative_stock_for_batched_goods(self):
        """就算打开了“允许负库存”，按批次管理的商品也不能卖超：卖超的那部分说不清是哪一批。"""
        s = self.s
        s.put("/settings", {"allow_negative": True})
        self.buy("A", 2, expires=self.day(30))
        self.refused(409, "只有 2", self.sell, 3)
        self.assertEqual(self.lots(), {"A": 2})

    # ---- 临期列表

    def test_expiring_list(self):
        """临期列表：N 天内到期的和已经过期的、还有货的批次，到期早的在前；卖完的不列。"""
        s = self.s
        s.doc("stock_in", [self.line(5, batch="OLD", expires=self.day(-1))], reason="opening")
        self.buy("SOON", 10, expires=self.day(10))
        self.buy("LATER", 10, expires=self.day(100))
        self.buy("GONE", 3, expires=self.day(5))
        self.sell(3, batch="GONE")
        rows = s.get("/stock/expiring", days=30)["rows"]
        self.assertEqual([(r["batch"], r["expires"], D(r["qty"]), r["product"], r["warehouse"]) for r in rows],
                         [("OLD", self.day(-1), 5, self.p, s.wh), ("SOON", self.day(10), 10, self.p, s.wh)])

    def test_only_my_company_and_my_warehouses(self):
        """别家企业看不到这些批次；只管一个仓库的员工，只看到那个仓库的。"""
        s = self.s
        van = s.warehouse("送货车")
        self.buy("EARLY", 10, expires=self.day(3))
        s.doc("transfer", [self.line(4, price=0)], to_warehouse=van)
        driver = s.staff("sales", warehouses=[van])
        self.assertEqual([(r["batch"], D(r["qty"])) for r in driver.get("/stock/expiring", days=30)["rows"]], [("EARLY", 4)])
        other = Shop("别家")
        self.assertEqual(other.get("/stock/expiring", days=30)["rows"], [])
        with self.assertRaises(Fail):
            other.get(f"/products/{self.p}")

    # ---- 重试和同时操作

    def test_resubmit_does_not_take_twice(self):
        """网络重试，同一张单交两次，批次只扣一次。"""
        s = self.s
        self.buy("A", 10, expires=self.day(30))
        body = {"key": uuid.uuid4().hex, "type": "sale", "warehouse": s.wh, "party": self.customer, "approve": True, "lines": [self.line(4, 10)]}
        self.assertEqual(s.post("/docs", body)["id"], s.post("/docs", body)["id"])
        self.assertEqual(self.lots(), {"A": 6})

    def test_two_sales_at_once_cannot_oversell_a_batch(self):
        """两个人同时卖同一批最后的货：只有一张成功，批次不会变成负数。"""
        s = self.s
        self.buy("ONLY", 5, expires=self.day(30))
        results = []

        def sell(who):
            try:
                self.sell(3, who=who)
                results.append("ok")
            except Fail as e:
                results.append(e.status)

        people = [threading.Thread(target=sell, args=(who,)) for who in (s, Client().login(s.phone))]
        for t in people:
            t.start()
        for t in people:
            t.join()
        self.assertEqual(sorted(map(str, results)), ["409", "ok"])
        self.assertEqual(self.lots(), {"ONLY": 2})


if __name__ == "__main__":
    unittest.main()
