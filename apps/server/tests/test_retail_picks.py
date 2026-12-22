"""收银台快捷选品（热销、客户常购、全部商品）只读接口验收测试。"""
import datetime as dt
import unittest
import uuid

from .support import D, Fail, Shop, check, rows

SECRET = {"cost", "buy_price", "profit", "gross", "stock_value", "all_value", "last"}


def keys(x) -> set[str]:
    if isinstance(x, dict):
        return set(x) | {k for v in x.values() for k in keys(v)}
    return {k for v in x for k in keys(v)} if isinstance(x, list) else set()


class RetailPicks(unittest.TestCase):
    def setUp(self):
        self.s = s = Shop("快捷选品测试")
        self.wh2 = s.warehouse("分店仓")
        self.cat_drink = s.post("/categories", {"name": "饮料"})["id"]
        self.cat_snack = s.post("/categories", {"name": "零食"})["id"]
        self.c1 = s.party("customer", "张三", phone="13800001111", level="retail")
        self.c2 = s.party("customer", "李四", phone="13800002222", level="retail")

        self.p1 = s.product(
            "农夫山泉", code="NF001", barcode="6901111111111", spec="550ml",
            category=self.cat_drink, brand="农夫",
            buy_price="1.00", trade_price="1.80", retail_price="2.50", min_price="2.00",
            units=[{"name": "箱", "factor": "12", "barcode": "6901111111124", "buy_price": "11.00", "retail_price": "28.00"}],
            opening=[{"warehouse": s.wh, "qty": "100", "price": "1"}, {"warehouse": self.wh2, "qty": "40", "price": "1"}],
        )
        self.p2 = s.product(
            "康师傅绿茶", code="LC002", barcode="6902222222222", spec="500ml",
            category=self.cat_drink, brand="康师傅",
            buy_price="1.50", trade_price="2.40", retail_price="3.50", min_price="2.50",
            opening=[{"warehouse": s.wh, "qty": "80", "price": "1.5"}, {"warehouse": self.wh2, "qty": "30", "price": "1.5"}],
        )
        self.p3 = s.product(
            "乐事薯片", code="SP003", barcode="6903333333333", spec="70g",
            category=self.cat_snack, brand="乐事",
            buy_price="3.00", trade_price="5.00", retail_price="6.50", min_price="4.50",
            opening=[{"warehouse": s.wh, "qty": "60", "price": "3"}, {"warehouse": self.wh2, "qty": "20", "price": "3"}],
        )
        self.p4 = s.product(
            "旺旺雪饼", code="XB004", barcode="6904444444444", spec="84g",
            category=self.cat_snack, brand="旺旺",
            buy_price="2.20", trade_price="4.00", retail_price="5.00", min_price="3.50",
            opening=[{"warehouse": s.wh, "qty": "50", "price": "2.2"}],
        )
        self.p5 = s.product(
            "可口可乐", code="KL005", barcode="6905555555555", spec="330ml",
            category=self.cat_drink, brand="可口",
            buy_price="1.60", trade_price="2.20", retail_price="3.00", min_price="2.00",
            opening=[{"warehouse": s.wh, "qty": "70", "price": "1.6"}],
        )

    def day_offset(self, days: int) -> str:
        return (dt.date.fromisoformat(self.s.today) + dt.timedelta(days=days)).isoformat()

    def checkout(self, who=None, **kw):
        s = self.s
        body = dict(
            key=uuid.uuid4().hex, type="sale", party=self.c1, warehouse=s.wh,
            lines=[dict(product=self.p1, qty="1", price="2.50")],
            discount="0", paid="2.50", paid_fund=s.funds["现金"],
        ) | kw
        return (who or s).post("/retail/checkout", body)

    def return_sale(self, src, lines, who=None):
        c = who or self.s
        body = dict(key=uuid.uuid4().hex, src=src, lines=lines, paid_fund=self.s.funds["现金"])
        q = c.post("/retail/return/preview", body)
        body["paid"] = q["paid"]
        return c.post("/retail/return", body)

    def test_hot_and_customer_ranking_returns_and_recency(self):
        """热销与客户常购只统计已审零售小票，扣除已退，优先最近常购，标清口径，不泄露成本。"""
        s = self.s

        # 干扰单：普通批发销售、草稿销售、作废零售小票、积分兑换小票，绝不能计入统计
        s.put("/settings", {"points_rate": "0.5"})
        s.doc("sale", [(self.p5, 20, "2.20")], party=self.c1)
        s.doc("sale", [(self.p4, 15, "4.00")], party=self.c1, approve=False)
        void_t = self.checkout(party=self.c1, lines=[dict(product=self.p4, qty="10", price="5.00")], paid="50.00")
        s.act(void_t["id"], "void")
        s.exchange(self.c1, self.p5, qty=5)

        # 45 天前的历史大单（超近 30 天窗口）：p4 卖 20 个（2 张小票）
        old_day = self.day_offset(-45)
        self.checkout(date=old_day, party=self.c1, lines=[dict(product=self.p4, qty="10", price="5.00")], paid="50.00")
        self.checkout(date=old_day, party=self.c1, lines=[dict(product=self.p4, qty="10", price="5.00")], paid="50.00")

        # 近 30 天内：
        # p1：2 张小票（前天 1 瓶 + 今天 1 瓶），共 2 瓶
        t_p1_a = self.checkout(date=self.day_offset(-2), party=self.c1, lines=[dict(product=self.p1, qty="1", price="2.50")], paid="2.50")
        self.checkout(date=self.s.today, party=self.c1, lines=[dict(product=self.p1, qty="1", price="2.50")], paid="2.50")
        # p2：1 张小票（昨天 6 瓶），后退 4 瓶 -> 净售 2 瓶、1 张小票
        t_p2 = self.checkout(date=self.day_offset(-1), party=self.c1, lines=[dict(product=self.p2, qty="6", price="3.50")], paid="21.00")
        self.return_sale(t_p2["id"], [dict(src_line=1, qty="4")])
        # p3：1 张小票（今天 5 瓶），先全退 -> 净售 0，不得出现
        t_p3 = self.checkout(date=self.s.today, party=self.c1, lines=[dict(product=self.p3, qty="5", price="6.50")], paid="32.50")
        r_p3 = self.return_sale(t_p3["id"], [dict(src_line=1, qty="5")])

        # 1) 热销排行：近 30 天内 p1(净2, 2单) > p2(净2, 1单) > 历史 p4(近30天0, 累计20)；p3 全退不出现；p5 仅批发/兑换不出现
        hot = s.get("/retail/picks", mode="hot", warehouse=s.wh, party=self.c1)
        self.assertEqual([r["id"] for r in hot["rows"]], [self.p1, self.p2, self.p4])
        self.assertEqual(hot["count"], 3)
        self.assertEqual(hot["mode"], "hot")
        self.assertEqual(hot["recent_days"], 30)
        self.assertIn("已审零售销售小票", hot["basis"])
        self.assertIn("已扣退货", hot["basis"])
        self.assertFalse(keys(hot) & SECRET)

        by_id = {r["id"]: r for r in hot["rows"]}
        self.assertEqual((D(by_id[self.p1]["pick"]["sold_qty"]), by_id[self.p1]["pick"]["tickets"]), (D("2"), 2))
        self.assertEqual((D(by_id[self.p2]["pick"]["sold_qty"]), by_id[self.p2]["pick"]["tickets"]), (D("2"), 1))
        self.assertEqual((D(by_id[self.p4]["pick"]["recent_qty"]), D(by_id[self.p4]["pick"]["sold_qty"])), (D("0"), D("20")))

        # 2) 客户常购：同样排除全退的 p3 与干扰单；近 30 天内 p1(2次) > p2(1次) > 历史 p4(45天前2次)
        cust = s.get("/retail/picks", mode="customer", warehouse=s.wh, party=self.c1)
        self.assertEqual([r["id"] for r in cust["rows"]], [self.p1, self.p2, self.p4])
        self.assertTrue(cust["customer_ready"])
        self.assertFalse(cust["walkin"])
        self.assertFalse(keys(cust) & SECRET)

        # 3) 作废 p3 的退货单后，p3 净售 5 瓶恢复：
        #    热销按近 30 天净销量优先 -> p3(5) > p1(2, 2单) > p2(2, 1单) > p4(历史20)
        #    客户常购按近 30 天频次优先 -> p1(2次) > p3(1次, 5瓶) > p2(1次, 2瓶) > p4(历史2次)
        s.act(r_p3["id"], "void")
        hot2 = s.get("/retail/picks", mode="hot", warehouse=s.wh)
        self.assertEqual([r["id"] for r in hot2["rows"]], [self.p3, self.p1, self.p2, self.p4])
        cust2 = s.get("/retail/picks", mode="customer", warehouse=s.wh, party=self.c1)
        self.assertEqual([r["id"] for r in cust2["rows"]], [self.p1, self.p3, self.p2, self.p4])

        # 4) 退掉 p1 的其中 1 张小票（全退该行）后，p1 净小票数降为 1，排到 p3(今天5瓶) 之后
        self.return_sale(t_p1_a["id"], [dict(src_line=1, qty="1")])
        cust3 = s.get("/retail/picks", mode="customer", warehouse=s.wh, party=self.c1)
        self.assertEqual([r["id"] for r in cust3["rows"]], [self.p3, self.p2, self.p1, self.p4])
        p1_pick = next(r["pick"] for r in cust3["rows"] if r["id"] == self.p1)
        self.assertEqual((D(p1_pick["sold_qty"]), p1_pick["tickets"]), (D("1"), 1))

        # 5) 同一张小票多行同商品（1 箱 = 12 瓶 + 2 瓶）：按基本单位合计净销量 14，且只计 1 张小票
        self.checkout(
            party=self.c2,
            lines=[
                dict(product=self.p1, unit="箱", qty="1", price="28.00"),
                dict(product=self.p1, unit="瓶", qty="2", price="2.50"),
            ],
            paid="33.00",
        )
        hot3 = s.get("/retail/picks", mode="hot", warehouse=s.wh)
        self.assertEqual(hot3["rows"][0]["id"], self.p1)
        self.assertEqual((D(hot3["rows"][0]["pick"]["sold_qty"]), hot3["rows"][0]["pick"]["tickets"]), (D("15"), 2))
        c2_pick = s.get("/retail/picks", mode="customer", warehouse=s.wh, party=self.c2)["rows"][0]["pick"]
        self.assertEqual((D(c2_pick["sold_qty"]), c2_pick["tickets"]), (D("14"), 1))
        check(self, s.id)

    def test_switch_customer_walkin_and_pricing_context(self):
        """切换客户时常购与等级价同步切换；散客不可看其他顾客常购；库存按所选仓返回；不改变通用商品查询。"""
        s = self.s
        # 给 c1 分配直降等级价，给 c2 分配折后等级价
        t_a = s.post("/customer-prices/tiers", {"name": "VIP直降"})["id"]
        t_b = s.post("/customer-prices/tiers", {"name": "会员折扣"})["id"]
        s.put(f"/customer-prices/customers/{self.c1}", {"tier": t_a})
        s.put(f"/customer-prices/customers/{self.c2}", {"tier": t_b})
        s.put(f"/customer-prices/tiers/{t_a}/items", {"items": [{"product": self.p1, "price": "2.10", "mode": "price"}]})
        s.put(f"/customer-prices/tiers/{t_b}/items", {"items": [{"product": self.p1, "price": "2.25", "mode": "discounted"}]})

        # c1 买 p1，c2 买 p2，散客买 p3
        self.checkout(party=self.c1, lines=[dict(product=self.p1, qty="2", price="2.10")], paid="4.20")
        self.checkout(party=self.c2, lines=[dict(product=self.p2, qty="3", price="3.50")], paid="10.50")
        self.checkout(party=s.walkin, lines=[dict(product=self.p3, qty="4", price="6.50")], paid="26.00")

        # 切换客户：c1 只看 p1 且带 VIP 直降价；c2 只看 p2
        c1_picks = s.get("/retail/picks", mode="customer", warehouse=s.wh, party=self.c1)
        self.assertEqual([r["id"] for r in c1_picks["rows"]], [self.p1])
        self.assertEqual(D(c1_picks["rows"][0]["tier_price"]["瓶"]["price"]), D("2.10"))
        self.assertEqual(D(c1_picks["rows"][0]["tier_price"]["瓶"]["rate"]), D("100"))
        self.assertEqual(D(c1_picks["rows"][0]["stock"]), D("98"))

        c2_picks = s.get("/retail/picks", mode="customer", warehouse=s.wh, party=self.c2)
        self.assertEqual([r["id"] for r in c2_picks["rows"]], [self.p2])
        self.assertEqual(D(c2_picks["rows"][0]["stock"]), D("77"))

        # 同商品在热销与全部商品下随客户切换返回对应等级价，随仓库切换返回对应库存
        hot_c2 = {r["id"]: r for r in s.get("/retail/picks", mode="hot", warehouse=self.wh2, party=self.c2)["rows"]}
        self.assertEqual(D(hot_c2[self.p1]["stock"]), D("40"))
        self.assertEqual(D(hot_c2[self.p1]["tier_price"]["瓶"]["net"]), D("2.25"))
        self.assertLess(D(hot_c2[self.p1]["tier_price"]["瓶"]["rate"]), D("100"))

        # 散客模式：客户常购返回空，绝不泄露散客自己或其他顾客的常购；热销与全部商品中不带他人成交记忆
        wk_cust = s.get("/retail/picks", mode="customer", warehouse=s.wh, party=s.walkin)
        self.assertEqual((wk_cust["rows"], wk_cust["count"], wk_cust["walkin"], wk_cust["customer_ready"]), ([], 0, True, False))
        self.assertIn("散客", wk_cust["basis"])

        none_cust = s.get("/retail/picks", mode="customer", warehouse=s.wh)
        self.assertEqual((none_cust["rows"], none_cust["count"], none_cust["walkin"], none_cust["customer_ready"]), ([], 0, False, False))

        wk_hot = s.get("/retail/picks", mode="hot", warehouse=s.wh, party=s.walkin)
        self.assertEqual([r["id"] for r in wk_hot["rows"]], [self.p3, self.p2, self.p1])
        self.assertTrue(all(r["last_price"] == {} for r in wk_hot["rows"]))
        self.assertFalse(keys(wk_hot) & SECRET)

        # 全部商品模式：返回全部 5 个在售商品、无成本字段，且通用 /api/products 对老板仍保留原样（含 buy_price）
        all_wk = s.get("/retail/picks", mode="all", warehouse=s.wh, party=s.walkin)
        self.assertEqual(all_wk["count"], 5)
        self.assertFalse(keys(all_wk) & SECRET)
        self.assertTrue(all(r["last_price"] == {} for r in all_wk["rows"]))
        raw_catalog = s.get("/products", warehouse=s.wh, party=self.c1, kind="sale")
        self.assertIn("buy_price", raw_catalog["rows"][0])
        check(self, s.id)

    def test_permissions_scope_own_warehouse_and_no_cost_leak(self):
        """无 sale.view、空仓、越仓、仅本人与跨客户越权均被拦截，且任何岗位均不泄露成本。"""
        s = self.s
        rows("UPDATE company SET seats = 20 WHERE id = $1", s.id, db_name="platform")

        cashier_a = s.staff("sales", perms=["sale.view", "sale.edit", "stock.view", "customer.edit"], own_only=True)
        cashier_b = s.staff("sales", perms=["sale.view", "sale.edit", "stock.view", "customer.edit"], own_only=True)
        priv_a = cashier_a.post("/parties", {"kind": "customer", "name": "A专属客"})["id"]
        priv_b = cashier_b.post("/parties", {"kind": "customer", "name": "B专属客"})["id"]

        # 老板在主仓卖 p1，在分店仓卖 p2；cashier_a 对公共客户 c1 和专属客 priv_a 卖 p3
        self.checkout(party=self.c1, warehouse=s.wh, lines=[dict(product=self.p1, qty="5", price="2.50")], paid="12.50")
        self.checkout(party=self.c1, warehouse=self.wh2, lines=[dict(product=self.p2, qty="4", price="3.50")], paid="14.00")
        self.checkout(who=cashier_a, party=self.c1, warehouse=s.wh, lines=[dict(product=self.p3, qty="2", price="6.50")], paid="13.00")
        self.checkout(who=cashier_a, party=priv_a, warehouse=s.wh, lines=[dict(product=self.p4, qty="3", price="5.00")], paid="15.00")
        self.checkout(who=cashier_b, party=priv_b, warehouse=s.wh, lines=[dict(product=self.p5, qty="6", price="3.00")], paid="18.00")

        # 1) 无 sale.view 拒绝
        buyer = s.staff("buyer")
        for mode in ("hot", "customer", "all"):
            with self.assertRaises(Fail) as e:
                buyer.get("/retail/picks", mode=mode, warehouse=s.wh)
            self.assertEqual(e.exception.status, 403)

        # 2) 空仓库列表拒绝
        empty_wh = s.staff("manager", warehouses=[])
        for mode in ("hot", "customer", "all"):
            with self.assertRaises(Fail) as e:
                empty_wh.get("/retail/picks", mode=mode)
            self.assertEqual(e.exception.status, 403)

        # 3) 单仓授权：只看分店仓小票与分店仓库存，传未授权主仓返回 403
        branch = s.staff("manager", warehouses=[self.wh2])
        self.assertEqual([r["id"] for r in branch.get("/retail/picks", mode="hot")["rows"]], [self.p2])
        self.assertEqual([r["id"] for r in branch.get("/retail/picks", mode="customer", party=self.c1)["rows"]], [self.p2])
        branch_all = {r["id"]: r for r in branch.get("/retail/picks", mode="all", warehouse=self.wh2)["rows"]}
        self.assertEqual(D(branch_all[self.p1]["stock"]), D("40"))
        self.assertEqual(D(branch_all[self.p2]["stock"]), D("26"))
        self.assertFalse(keys(branch_all) & SECRET)
        for mode in ("hot", "customer", "all"):
            with self.assertRaises(Fail) as e:
                branch.get("/retail/picks", mode=mode, warehouse=s.wh, party=self.c1)
            self.assertEqual(e.exception.status, 403)

        # 4) own_only 隔离：cashier_a 只看到自己经手的小票（哪怕对共享客户 c1 也看不到老板的 p1/p2）
        self.assertEqual([r["id"] for r in cashier_a.get("/retail/picks", mode="hot", warehouse=s.wh)["rows"]], [self.p4, self.p3])
        self.assertEqual([r["id"] for r in cashier_a.get("/retail/picks", mode="customer", warehouse=s.wh, party=self.c1)["rows"]], [self.p3])
        self.assertEqual([r["id"] for r in cashier_a.get("/retail/picks", mode="customer", warehouse=s.wh, party=priv_a)["rows"]], [self.p4])
        # cashier_a 越权查 cashier_b 的专属客户 -> 403
        for mode in ("hot", "customer", "all"):
            with self.assertRaises(Fail) as e:
                cashier_a.get("/retail/picks", mode=mode, warehouse=s.wh, party=priv_b)
            self.assertEqual(e.exception.status, 403)

        # 5) 财务（有看成本权限）与仓管（无看成本权限）均不返回成本字段
        for who in (s, s.staff("finance"), s.staff("keeper"), cashier_a):
            for mode in ("hot", "all"):
                res = who.get("/retail/picks", mode=mode, warehouse=s.wh)
                self.assertFalse(keys(res) & SECRET)
        check(self, s.id)

    def test_inactive_products_customers_and_warehouses(self):
        """停用商品退出热销/常购/全部选品；停用客户和停用仓库返回 409。"""
        s = self.s
        # p4 在主仓有 50，先卖 2 再全盘清零后停用
        self.checkout(party=self.c1, lines=[dict(product=self.p4, qty="2", price="5.00")], paid="10.00")
        self.checkout(party=self.c1, lines=[dict(product=self.p1, qty="1", price="2.50")], paid="2.50")
        self.assertEqual([r["id"] for r in s.get("/retail/picks", mode="hot")["rows"]], [self.p4, self.p1])

        s.doc("count", [(self.p4, 0)], warehouse=s.wh)
        s.put(f"/products/{self.p4}", {"name": "旺旺雪饼", "unit": "瓶", "active": False})

        # 停用后 p4 在三种模式下均不再出现
        self.assertEqual([r["id"] for r in s.get("/retail/picks", mode="hot")["rows"]], [self.p1])
        self.assertEqual([r["id"] for r in s.get("/retail/picks", mode="customer", party=self.c1)["rows"]], [self.p1])
        all_ids = {r["id"] for r in s.get("/retail/picks", mode="all")["rows"]}
        self.assertNotIn(self.p4, all_ids)
        self.assertEqual(len(all_ids), 4)

        # 停用客户 -> 409
        ic = s.party("customer", "停用客")
        s.put(f"/parties/{ic}", {"kind": "customer", "name": "停用客", "active": False})
        for mode in ("hot", "customer", "all"):
            with self.assertRaises(Fail) as e:
                s.get("/retail/picks", mode=mode, party=ic)
            self.assertEqual(e.exception.status, 409)

        # 停用仓库 -> 409
        iwh = s.warehouse("临时仓")
        s.put(f"/warehouses/{iwh}", {"name": "临时仓", "active": False})
        with self.assertRaises(Fail) as e:
            s.get("/retail/picks", mode="hot", warehouse=iwh)
        self.assertEqual(e.exception.status, 409)
        check(self, s.id)

    def test_category_search_and_pagination(self):
        """三种模式均支持分类、名称/拼音/编码/主条码/大单位条码检索、特殊字符安全与稳定分页。"""
        s = self.s
        # c1 依次购买 5 个商品，数量递增以便校验确定排序
        for pid, qty, price in (
            (self.p5, "5", "3.00"),
            (self.p4, "4", "5.00"),
            (self.p3, "3", "6.50"),
            (self.p2, "2", "3.50"),
            (self.p1, "1", "2.50"),
        ):
            self.checkout(party=self.c1, lines=[dict(product=pid, qty=qty, price=price)], paid=str(D(qty) * D(price)))

        expected = [self.p5, self.p4, self.p3, self.p2, self.p1]

        # 三种模式分页不重不漏，超页返回空但保留总 count
        for mode in ("hot", "customer", "all"):
            p1 = s.get("/retail/picks", mode=mode, warehouse=s.wh, party=self.c1, page=1, size=2)
            p2 = s.get("/retail/picks", mode=mode, warehouse=s.wh, party=self.c1, page=2, size=2)
            p3 = s.get("/retail/picks", mode=mode, warehouse=s.wh, party=self.c1, page=3, size=2)
            p9 = s.get("/retail/picks", mode=mode, warehouse=s.wh, party=self.c1, page=9, size=2)
            self.assertEqual((p1["count"], p2["count"], p3["count"], p9["count"]), (5, 5, 5, 5))
            self.assertEqual((len(p1["rows"]), len(p2["rows"]), len(p3["rows"]), len(p9["rows"])), (2, 2, 1, 0))
            got_ids = [r["id"] for r in p1["rows"] + p2["rows"] + p3["rows"]]
            self.assertEqual(len(set(got_ids)), 5)
            if mode in ("hot", "customer"):
                self.assertEqual(got_ids, expected)

        # 分类筛选（饮料 3 个，零食 2 个）
        for mode in ("hot", "customer", "all"):
            drinks = s.get("/retail/picks", mode=mode, warehouse=s.wh, party=self.c1, category=self.cat_drink)
            snacks = s.get("/retail/picks", mode=mode, warehouse=s.wh, party=self.c1, category=self.cat_snack)
            self.assertEqual({r["id"] for r in drinks["rows"]}, {self.p1, self.p2, self.p5})
            self.assertEqual({r["id"] for r in snacks["rows"]}, {self.p3, self.p4})

        # 关键词检索：名称、拼音、编号、主条码、大单位条码、特殊字符
        for mode in ("hot", "customer", "all"):
            self.assertEqual([r["id"] for r in s.get("/retail/picks", mode=mode, party=self.c1, q="山泉")["rows"]], [self.p1])
            self.assertEqual([r["id"] for r in s.get("/retail/picks", mode=mode, party=self.c1, q="NFSQ")["rows"]], [self.p1])
            self.assertEqual([r["id"] for r in s.get("/retail/picks", mode=mode, party=self.c1, q="LC002")["rows"]], [self.p2])
            self.assertEqual([r["id"] for r in s.get("/retail/picks", mode=mode, party=self.c1, q="6903333333333")["rows"]], [self.p3])
            self.assertEqual([r["id"] for r in s.get("/retail/picks", mode=mode, party=self.c1, q="6901111111124")["rows"]], [self.p1])
            self.assertEqual(s.get("/retail/picks", mode=mode, party=self.c1, q="%_'\\")["count"], 0)
        check(self, s.id)

    def test_cross_company_and_edition_isolation(self):
        """跨企业严格隔离；不同账套（edition）的零售小票互相不可见；供应商与非法 mode 拒绝。"""
        s1, s2 = self.s, Shop("另一家店")
        self.checkout(party=self.c1, lines=[dict(product=self.p1, qty="3", price="2.50")], paid="7.50")

        # 跨企业查不到 s1 的热销/常购/分类；传入 s1 的客户或仓库返回 404
        self.assertEqual(s2.get("/retail/picks", mode="hot")["count"], 0)
        self.assertEqual(s2.get("/retail/picks", mode="hot", category=self.cat_drink)["count"], 0)
        with self.assertRaises(Fail) as e:
            s2.get("/retail/picks", mode="customer", party=self.c1)
        self.assertEqual(e.exception.status, 404)
        with self.assertRaises(Fail) as e:
            s2.get("/retail/picks", mode="hot", warehouse=s1.wh)
        self.assertEqual(e.exception.status, 404)

        # 传入供应商 -> 404；非法 mode -> 422
        sup = s1.party("supplier", "总代")
        with self.assertRaises(Fail) as e:
            s1.get("/retail/picks", mode="customer", party=sup)
        self.assertEqual(e.exception.status, 404)
        with self.assertRaises(Fail) as e:
            s1.get("/retail/picks", mode="unknown")
        self.assertEqual(e.exception.status, 422)

        # 不同账套（edition=99）的 retail_ticket 不得进入当前账套（edition=0）统计
        other_book_doc = s1.doc("sale", [(self.p5, 9, "3.00")], party=self.c2)
        # 账套复合外键要求小票、客户和货单属于同一账套。故意复用当前账套的两个编号。
        rows("INSERT INTO party(company,edition,id,kind,name) VALUES($1,99,$2,'customer','历史客户')",
             s1.id, self.c2)
        rows("""INSERT INTO doc(company,edition,id,type,no,key,date,party,maker)
                VALUES($1,99,$2,'sale','XS99','book-99-doc',current_date,$3,$4)""",
             s1.id, other_book_doc, self.c2, s1.account)
        rows(
            "INSERT INTO retail_ticket(company, edition, doc, party, kind, points, line_points, native, hash) "
            "VALUES ($1, 99, $2, $3, 'sale', 0, '{}', true, 'book-99')",
            s1.id, other_book_doc, self.c2,
        )
        self.assertNotIn(self.p5, [r["id"] for r in s1.get("/retail/picks", mode="hot")["rows"]])
        self.assertEqual(s1.get("/retail/picks", mode="customer", party=self.c2)["count"], 0)
        check(self, s1.id)
        check(self, s2.id)


if __name__ == "__main__":
    unittest.main()
