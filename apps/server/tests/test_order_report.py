"""销售和进货订单履约统计报表回归测试（X10/X11）。"""
import asyncio
import datetime as dt
import unittest

import asyncpg

from .support import DB, D, Fail, Shop, check

SECRET = {"cost", "buy_price", "profit", "gross", "stock_value", "all_value", "last"}


def keys(x) -> set[str]:
    if isinstance(x, dict):
        return set(x) | {k for v in x.values() for k in keys(v)}
    return {k for v in x for k in keys(v)} if isinstance(x, list) else set()


class OrderReport(unittest.TestCase):
    def refused(self, status, words, fn, *a, **k):
        with self.assertRaises(Fail) as e:
            fn(*a, **k)
        self.assertEqual(e.exception.status, status, e.exception)
        self.assertIn(words, e.exception.body["error"])

    def test_sales_5_done_2_open_3_and_purchase_9_done_3_open_6(self):
        """销售订5出2剩3，进货订9到3剩6；基本单位换算、当前库存不等于下单时库存、明细可查原单。"""
        s = Shop("履约基线")
        day1 = (dt.date.fromisoformat(s.today) - dt.timedelta(days=2)).isoformat()
        day2 = (dt.date.fromisoformat(s.today) - dt.timedelta(days=1)).isoformat()
        p_sale = s.product("矿泉水", buy_price="3", trade_price="10", units=[{"name": "箱", "factor": "12"}])
        p_buy = s.product("苏打水", buy_price="4", trade_price="9")
        p_box = s.product("果汁", buy_price="2", trade_price="5", units=[{"name": "箱", "factor": "12"}])
        cus = s.party("customer", "华联超市")
        sup = s.party("supplier", "总代理")

        # day1 下单时两件商品库存均为 0；day2 才进货，验证报表返回当前库存而不是下单时库存
        so = s.doc("sale_order", [(p_sale, 5, 10)], party=cus, date=day1)
        so_box = s.doc("sale_order", [{"product": p_box, "unit": "箱", "qty": "1", "price": "60"}], party=cus, date=day1)
        po = s.doc("purchase_order", [(p_buy, 9, 4)], party=sup, date=day1)

        s.doc("purchase", [(p_sale, 20, 3), (p_box, 15, 2)], party=sup, date=day2)
        s.doc("sale", [{"product": p_sale, "qty": "2", "price": "10", "src_line": 1}], party=cus, src=so, date=day2)
        s.doc("sale", [{"product": p_box, "qty": "5", "price": "5", "src_line": 1}], party=cus, src=so_box, date=day2)
        s.doc("purchase", [{"product": p_buy, "qty": "3", "price": "4", "src_line": 1}], party=sup, src=po, date=day2)

        # 当前库存：p_sale = 20 - 2 = 18，p_box = 15 - 5 = 10，p_buy = 3
        self.assertEqual(s.stock(p_sale)[0], D(18))
        self.assertEqual(s.stock(p_box)[0], D(10))
        self.assertEqual(s.stock(p_buy)[0], D(3))

        # 按订单日期查 day1（交货在 day2）：订单按 day1 命中，已转和当前库存均为最新
        for group in ("product", "party", "detail"):
            r = s.get("/reports/orders", side="sales", group=group, since=day1, until=day1)
            self.assertEqual((r["side"], r["group"], r["docs"]), ("sales", group, 2))
            self.assertEqual(D(r["order_qty"]), D(17))
            self.assertEqual(D(r["done_qty"]), D(7))
            self.assertEqual(D(r["open_qty"]), D(10))
            self.assertEqual(D(r["closed_qty"]), D(0))
            self.assertEqual(D(r["order_amount"]), D(110))
            self.assertEqual(D(r["done_amount"]), D(45))
            self.assertEqual(D(r["open_amount"]), D(65))
            self.assertEqual(D(r["closed_amount"]), D(0))
            self.assertEqual(D(r["stock"]), D(28))
            self.assertFalse(keys(r) & SECRET)

        by_prod = {x["product"]: x for x in s.get("/reports/orders", side="sales", group="product", since=day1, until=day1)["rows"]}
        self.assertEqual(
            [D(by_prod[p_sale][k]) for k in ("order_qty", "done_qty", "open_qty", "closed_qty", "order_amount", "done_amount", "open_amount", "closed_amount", "stock")],
            [D(5), D(2), D(3), D(0), D(50), D(20), D(30), D(0), D(18)],
        )
        # 1 箱 = 12 瓶，已出 5 瓶，剩 7 瓶；按基本单位显示
        self.assertEqual(by_prod[p_box]["unit"], "瓶")
        self.assertEqual(
            [D(by_prod[p_box][k]) for k in ("order_qty", "done_qty", "open_qty", "order_amount", "done_amount", "open_amount", "stock")],
            [D(12), D(5), D(7), D(60), D(25), D(35), D(10)],
        )

        # 明细可定位原单
        det = s.get("/reports/orders", side="sales", group="detail", since=day1, until=day1)["rows"]
        row_so = next(x for x in det if x["doc"] == so)
        orig = s.get(f"/docs/{row_so['doc']}")
        self.assertEqual((row_so["no"], row_so["date"], row_so["n"], row_so["closed"]), (orig["no"], day1, 1, False))
        self.assertEqual((row_so["party"], row_so["party_name"], row_so["warehouse"], row_so["unit"]), (cus, "华联超市", s.wh, "瓶"))

        # 进货订 9 到 3 剩 6
        for group in ("product", "party", "detail"):
            rp = s.get("/reports/orders", side="purchases", group=group, since=day1, until=day1)
            self.assertEqual((rp["side"], rp["group"], rp["docs"], rp["count"]), ("purchases", group, 1, 1))
            self.assertEqual(
                [D(rp[k]) for k in ("order_qty", "done_qty", "open_qty", "closed_qty", "order_amount", "done_amount", "open_amount", "closed_amount", "stock")],
                [D(9), D(3), D(6), D(0), D(36), D(12), D(24), D(0), D(3)],
            )
            row = rp["rows"][0]
            self.assertEqual([D(row[k]) for k in ("order_qty", "done_qty", "open_qty", "stock")], [D(9), D(3), D(6), D(3)])
            if group == "detail":
                self.assertEqual((row["doc"], row["no"]), (po, s.get(f"/docs/{po}")["no"]))

        # 只查 day2 时，day1 的订单不在范围内
        empty = s.get("/reports/orders", side="sales", since=day2, until=day2)
        self.assertEqual((empty["count"], empty["docs"], D(empty["order_qty"]), D(empty["stock"])), (0, 0, D(0), D(0)))
        check(self, s.id)

    def test_draft_void_unapprove_close_reopen_and_open_only(self):
        """排除草稿、作废和反审退回草稿的订单；反审下游单恢复待履约；终止订单单列终止并可筛选仅待履约。"""
        s = Shop("状态流转")
        p = s.product("红茶", buy_price="3", trade_price="10")
        cus, sup = s.party("customer", "甲客户"), s.party("supplier", "甲供商")
        s.doc("purchase", [(p, 50, 3)], party=sup)

        # 草稿、作废订单都应排除
        s.doc("sale_order", [(p, 10, 10)], party=cus, approve=False)
        void_draft = s.doc("sale_order", [(p, 8, 10)], party=cus, approve=False)
        s.act(void_draft, "void")
        void_done = s.doc("sale_order", [(p, 6, 10)], party=cus)
        s.act(void_done, "void")

        # 反审订单回到草稿后排除
        unap_order = s.doc("sale_order", [(p, 7, 10)], party=cus)
        self.assertEqual(D(s.get("/reports/orders", side="sales")["order_qty"]), D(7))
        s.act(unap_order, "unapprove")
        self.assertEqual(s.get("/reports/orders", side="sales")["count"], 0)

        # 正常订单：订 5 出 2 剩 3；反审出库单后回到订 5 出 0 剩 5；再出 2 并终止
        o1 = s.doc("sale_order", [(p, 5, 10)], party=cus)
        out1 = s.doc("sale", [{"product": p, "qty": "2", "price": "10", "src_line": 1}], party=cus, src=o1)
        self.assertEqual((D(s.get("/reports/orders", side="sales")["done_qty"]), D(s.get("/reports/orders", side="sales")["open_qty"])), (D(2), D(3)))
        s.act(out1, "unapprove")
        self.assertEqual((D(s.get("/reports/orders", side="sales")["done_qty"]), D(s.get("/reports/orders", side="sales")["open_qty"])), (D(0), D(5)))
        s.act(out1, "approve")

        # 再建一张已完成订单（订 4 出 4）和一张未完订单（订 6 出 1 剩 5）
        o_done = s.doc("sale_order", [(p, 4, 10)], party=cus)
        s.doc("sale", [{"product": p, "qty": "4", "price": "10", "src_line": 1}], party=cus, src=o_done)
        o_open = s.doc("sale_order", [(p, 6, 10)], party=cus)
        s.doc("sale", [{"product": p, "qty": "1", "price": "10", "src_line": 1}], party=cus, src=o_open)

        # 终止 o1：原订 5、已转 2、待交 0、终止 3
        s.act(o1, "close")
        for group in ("product", "party", "detail"):
            all_r = s.get("/reports/orders", side="sales", group=group)
            self.assertEqual(all_r["docs"], 3)
            self.assertEqual(
                [D(all_r[k]) for k in ("order_qty", "done_qty", "open_qty", "closed_qty", "order_amount", "done_amount", "open_amount", "closed_amount")],
                [D(15), D(7), D(5), D(3), D(150), D(70), D(50), D(30)],
            )
            only_r = s.get("/reports/orders", side="sales", group=group, open_only="true")
            self.assertEqual(only_r["docs"], 1)
            self.assertEqual(
                [D(only_r[k]) for k in ("order_qty", "done_qty", "open_qty", "closed_qty", "order_amount", "done_amount", "open_amount", "closed_amount")],
                [D(6), D(1), D(5), D(0), D(60), D(10), D(50), D(0)],
            )

        # 校验明细行里已终止行的字段
        det_all = {x["doc"]: x for x in s.get("/reports/orders", side="sales", group="detail")["rows"]}
        self.assertTrue(det_all[o1]["closed"])
        self.assertEqual(
            [D(det_all[o1][k]) for k in ("order_qty", "done_qty", "open_qty", "closed_qty", "order_amount", "done_amount", "open_amount", "closed_amount")],
            [D(5), D(2), D(0), D(3), D(50), D(20), D(0), D(30)],
        )

        # 恢复 o1 后重新进入待履约
        s.act(o1, "reopen")
        only_after = s.get("/reports/orders", side="sales", group="detail", open_only="true")
        self.assertEqual({x["doc"] for x in only_after["rows"]}, {o1, o_open})
        self.assertEqual((D(only_after["open_qty"]), D(only_after["closed_qty"])), (D(8), D(0)))
        check(self, s.id)

    def test_discount_fee_and_cent_proration(self):
        """行折扣、整单优惠、运费、赠品以 doc_line.net 为准；按比例分摊已转金额到分，其余归剩余或终止金额。"""
        s = Shop("折扣分摊")
        p1, p2, p3 = s.product("商品A"), s.product("商品B"), s.product("商品C")
        cus, sup = s.party("customer", "折扣客户"), s.party("supplier", "折扣供商")
        s.doc("purchase", [(p1, 50, 2), (p2, 50, 2), (p3, 50, 2)], party=sup)

        # 行 1: 3 * 10 * 90% = 27；行 2: 2 * 10 = 20；行 3: 赠品 1；整单优惠 17、运费 0 -> 合计 30
        # 27 和 20 按比例分摊 -17 -> 用原单 net 核对，不手工假设
        o = s.doc(
            "sale_order",
            [
                {"product": p1, "qty": "3", "price": "10", "rate": "90"},
                {"product": p2, "qty": "2", "price": "10"},
                {"product": p3, "qty": "1", "price": "0", "gift": True},
            ],
            party=cus,
            discount="17",
        )
        # 再做一单精确 10.00 / 3 和 10.01 / 2 验证分摊到分
        o_third = s.doc("sale_order", [{"product": p1, "qty": "3", "price": "4"}], party=cus, discount="2")  # net = 10.00
        o_half = s.doc("sale_order", [{"product": p2, "qty": "2", "price": "5.005"}], party=cus)             # amount = net = 10.01

        s.doc("sale", [{"product": p1, "qty": "1", "price": "4", "src_line": 1}], party=cus, src=o_third)
        s.doc("sale", [{"product": p2, "qty": "1", "price": "5.005", "src_line": 1}], party=cus, src=o_half)

        det = {(x["doc"], x["n"]): x for x in s.get("/reports/orders", side="sales", group="detail")["rows"]}
        # 10.00 * 1 / 3 = 3.333... -> done_amount 3.33, open_amount 6.67
        self.assertEqual(
            [D(det[(o_third, 1)][k]) for k in ("order_amount", "done_amount", "open_amount", "closed_amount")],
            [D("10"), D("3.33"), D("6.67"), D("0")],
        )
        # 10.01 * 1 / 2 = 5.005 -> 四舍五入 done_amount 5.01, open_amount 5.00
        self.assertEqual(
            [D(det[(o_half, 1)][k]) for k in ("order_amount", "done_amount", "open_amount", "closed_amount")],
            [D("10.01"), D("5.01"), D("5"), D("0")],
        )

        # 核对带行折扣+整单优惠+赠品的订单，每行 order_amount 精确等于 doc_line.net
        orig_lines = {x["n"]: x for x in s.get(f"/docs/{o}")["lines"]}
        for n in (1, 2, 3):
            self.assertEqual(D(det[(o, n)]["order_amount"]), D(orig_lines[n]["net"]))
        self.assertEqual(D(det[(o, 3)]["order_amount"]), D(0))

        # o_third 再出 1 件（累计出 2 / 3），并终止：done_amount = 6.67, open_amount = 0, closed_amount = 3.33
        s.doc("sale", [{"product": p1, "qty": "1", "price": "4", "src_line": 1}], party=cus, src=o_third)
        s.act(o_third, "close")
        det2 = {(x["doc"], x["n"]): x for x in s.get("/reports/orders", side="sales", group="detail")["rows"]}
        self.assertEqual(
            [D(det2[(o_third, 1)][k]) for k in ("order_amount", "done_amount", "open_amount", "closed_amount")],
            [D("10"), D("6.67"), D("0"), D("3.33")],
        )
        check(self, s.id)

    def test_multi_orders_same_product_party_dedup_and_pagination(self):
        """同品多单、跨客户共享商品、跨页查询：客户维度同品去重，总计库存绝不因多单/多页/多客户重复相加。"""
        s = Shop("去重与分页")
        p1, p2, p3 = s.product("可乐"), s.product("雪碧"), s.product("芬达")
        c1, c2, c3 = s.party("customer", "一店"), s.party("customer", "二店"), s.party("customer", "三店")
        sup = s.party("supplier", "总供")
        # 当前库存：p1 = 10, p2 = 20, p3 = 30，三件去重总库存 = 60
        s.doc("purchase", [(p1, 10, 2), (p2, 20, 2), (p3, 30, 2)], party=sup)

        # c1 下两张单都含 p1（且第一单里 p1 有两行），再含 p2
        s.doc("sale_order", [(p1, 3, 10), {"product": p1, "qty": "1", "price": "0", "gift": True}], party=c1)
        s.doc("sale_order", [(p1, 2, 10), (p2, 4, 10)], party=c1)
        # c2 也订 p1 和 p3
        s.doc("sale_order", [(p1, 5, 10), (p3, 2, 10)], party=c2)
        # c3 订 p2
        s.doc("sale_order", [(p2, 1, 10)], party=c3)

        # 1) 按客户汇总 + 分页（size=2 -> 2 页）：
        # c1 涉及 {p1, p2} -> stock = 30（p1 不因 3 行/2 单重复计算）
        # c2 涉及 {p1, p3} -> stock = 40
        # c3 涉及 {p2}     -> stock = 20
        # 三行相加是 90，但整个查询去重总计必须是 60！
        pg1 = s.get("/reports/orders", side="sales", group="party", page=1, size=2)
        pg2 = s.get("/reports/orders", side="sales", group="party", page=2, size=2)
        pg3 = s.get("/reports/orders", side="sales", group="party", page=3, size=2)
        self.assertEqual((len(pg1["rows"]), len(pg2["rows"]), len(pg3["rows"])), (2, 1, 0))
        self.assertEqual((pg1["count"], pg2["count"], pg3["count"]), (3, 3, 3))
        for pg in (pg1, pg2, pg3):
            self.assertEqual((pg["docs"], D(pg["order_qty"]), D(pg["order_amount"]), D(pg["stock"])), (4, D(18), D(170), D(60)))
        by_party = {x["party"]: x for x in pg1["rows"] + pg2["rows"]}
        self.assertEqual(set(by_party), {c1, c2, c3})
        self.assertEqual((D(by_party[c1]["stock"]), by_party[c1]["docs"], by_party[c1]["products"]), (D(30), 2, 2))
        self.assertEqual((D(by_party[c2]["stock"]), by_party[c2]["docs"], by_party[c2]["products"]), (D(40), 1, 2))
        self.assertEqual((D(by_party[c3]["stock"]), by_party[c3]["docs"], by_party[c3]["products"]), (D(20), 1, 1))

        # 2) 按商品汇总 + 分页（size=2 -> 2 页）
        gp1 = s.get("/reports/orders", side="sales", group="product", page=1, size=2)
        gp2 = s.get("/reports/orders", side="sales", group="product", page=2, size=2)
        self.assertEqual((len(gp1["rows"]), len(gp2["rows"]), gp1["count"]), (2, 1, 3))
        self.assertEqual((D(gp1["stock"]), D(gp2["stock"])), (D(60), D(60)))
        by_prod = {x["product"]: x for x in gp1["rows"] + gp2["rows"]}
        self.assertEqual((by_prod[p1]["docs"], by_prod[p1]["parties"], D(by_prod[p1]["order_qty"]), D(by_prod[p1]["stock"])), (3, 2, D(11), D(10)))
        self.assertEqual((by_prod[p2]["docs"], by_prod[p2]["parties"], D(by_prod[p2]["order_qty"]), D(by_prod[p2]["stock"])), (2, 2, D(5), D(20)))
        self.assertEqual((by_prod[p3]["docs"], by_prod[p3]["parties"], D(by_prod[p3]["order_qty"]), D(by_prod[p3]["stock"])), (1, 1, D(2), D(30)))

        # 3) 按单行明细 + 分页（共 7 行，size=3 -> 3+3+1）
        all_det = []
        for p in (1, 2, 3):
            dp = s.get("/reports/orders", side="sales", group="detail", page=p, size=3)
            self.assertEqual((dp["count"], dp["docs"], D(dp["order_qty"]), D(dp["stock"])), (7, 4, D(18), D(60)))
            all_det.extend(dp["rows"])
        self.assertEqual(len(all_det), 7)
        self.assertEqual(len({x["key"] for x in all_det}), 7)
        self.assertEqual(sum((D(x["order_amount"]) for x in all_det), D(0)), D(170))
        check(self, s.id)

    def test_filters_and_validation(self):
        """仓库、往来、商品、关键字 q（含特殊字符）筛选和非法参数拦截。"""
        s = Shop("筛选校验")
        wh2 = s.warehouse("分仓")
        p1, p2 = s.product("青苹果", code="AP01"), s.product("甜橘子", code="OR02")
        c1, c2 = s.party("customer", "东风商店"), s.party("customer", "西湖便利")
        sup = s.party("supplier", "果园直供")
        s.doc("purchase", [(p1, 10, 2), (p2, 15, 2)], party=sup, warehouse=s.wh)
        s.doc("purchase", [(p1, 25, 2)], party=sup, warehouse=wh2)

        o1 = s.doc("sale_order", [(p1, 5, 10)], party=c1, warehouse=s.wh, note="急单加急")
        s.doc("sale_order", [(p2, 4, 8)], party=c2, warehouse=wh2, note="普通单")

        # 选主仓时只含主仓订单和主仓库存 (10)，不选仓库时库存为两仓之和 (10+25+15=50)
        self.assertEqual(D(s.get("/reports/orders", side="sales")["stock"]), D(50))
        r_wh1 = s.get("/reports/orders", side="sales", warehouse=s.wh)
        self.assertEqual((r_wh1["count"], D(r_wh1["order_qty"]), D(r_wh1["stock"])), (1, D(5), D(10)))
        r_wh2 = s.get("/reports/orders", side="sales", warehouse=wh2)
        self.assertEqual((r_wh2["count"], D(r_wh2["order_qty"]), D(r_wh2["stock"])), (1, D(4), D(0)))

        # 往来、商品、关键字筛选（单号、商品拼音、客户名、备注、特殊字符）
        self.assertEqual(D(s.get("/reports/orders", side="sales", party=c1)["order_qty"]), D(5))
        self.assertEqual(D(s.get("/reports/orders", side="sales", product=p2)["order_qty"]), D(4))
        no1 = s.get(f"/docs/{o1}")["no"]
        for kw in (no1, "QPG", "AP01", "东风", "急单加急"):
            rq = s.get("/reports/orders", side="sales", q=kw)
            self.assertEqual((rq["count"], D(rq["order_qty"])), (1, D(5)), f"q={kw}")
        self.assertEqual(s.get("/reports/orders", side="sales", q="%_'\\")["count"], 0)

        # 非法 side / group 返回 422
        with self.assertRaises(Fail) as e1:
            s.get("/reports/orders", side="other")
        self.assertEqual(e1.exception.status, 422)
        with self.assertRaises(Fail) as e2:
            s.get("/reports/orders", side="sales", group="day")
        self.assertEqual(e2.exception.status, 422)

    def test_permissions_cost_stock_own_and_warehouses(self):
        """无报表权、缺 sale/buy 权、禁成本、无 stock.view、仅本人 mine(w,d)、异仓与空仓库列表权限。"""
        s = Shop("权限矩阵")
        wh2 = s.warehouse("二仓")
        p1, p2 = s.product("一号商品", buy_price="3", trade_price="10"), s.product("二号商品", buy_price="4", trade_price="12")
        c1 = s.party("customer", "公共客户")
        sup = s.party("supplier", "主供应商")
        s.doc("purchase", [(p1, 10, 3), (p2, 20, 4)], party=sup, warehouse=s.wh)
        s.doc("purchase", [(p1, 40, 3)], party=sup, warehouse=wh2)

        # 老板开的主仓/二仓销售与进货订单
        s.doc("sale_order", [(p1, 5, 10)], party=c1, warehouse=s.wh)
        s.doc("sale_order", [(p1, 6, 10)], party=c1, warehouse=wh2)
        s.doc("purchase_order", [(p1, 8, 3)], party=sup, warehouse=s.wh)
        s.doc("purchase_order", [(p2, 9, 4)], party=sup, warehouse=wh2)

        # 1) 无 report.view：销售和进货都拒绝
        no_rep = s.staff("sales", perms=["sale.view", "buy.view", "stock.view"], see_cost=True, own_only=False)
        self.refused(403, "查看报表", no_rep.get, "/reports/orders", side="sales")
        self.refused(403, "查看报表", no_rep.get, "/reports/orders", side="purchases")

        # 2) 有 report.view + buy.view + cost，无 sale.view：只能看进货，不能看销售
        buy_only = s.staff("buyer", perms=["report.view", "buy.view", "stock.view"], see_cost=True, own_only=False)
        self.refused(403, "查看销售单", buy_only.get, "/reports/orders", side="sales")
        self.assertEqual(buy_only.get("/reports/orders", side="purchases")["docs"], 2)

        # 3) 有 report.view + sale.view + cost，无 buy.view：只能看销售，不能看进货
        sale_only = s.staff("sales", perms=["report.view", "sale.view"], see_cost=True, own_only=False)
        self.refused(403, "查看进货单", sale_only.get, "/reports/orders", side="purchases")
        r_no_stock = sale_only.get("/reports/orders", side="sales")
        self.assertEqual(r_no_stock["docs"], 2)
        # 没有 stock.view：不能返回 stock 字段（汇总与明细都不含）
        for group in ("product", "party", "detail"):
            rg = sale_only.get("/reports/orders", side="sales", group=group)
            self.assertNotIn("stock", keys(rg))
            self.assertEqual(D(rg["order_qty"]), D(11))

        # 4) 有 report.view + buy.view 但禁成本：进货必须拒绝，销售允许且无成本字段
        no_cost = s.staff("manager", perms=["report.view", "sale.view", "buy.view"], see_cost=False, own_only=False)
        self.refused(403, "成本和利润", no_cost.get, "/reports/orders", side="purchases")
        rs_nc = no_cost.get("/reports/orders", side="sales")
        self.assertEqual(rs_nc["docs"], 2)
        self.assertFalse(keys(rs_nc) & (SECRET | {"stock"}))

        # 有成本、无 stock.view 看进货：允许且不返回 stock（调整 buy_only 去掉 stock.view 避免超 5 席位）
        s.put(f"/members/{buy_only.account}", {"name": "buyer", "role": "buyer", "perms": ["report.view", "buy.view"], "see_cost": True, "own_only": False})
        for group in ("product", "party", "detail"):
            rp_ns = buy_only.get("/reports/orders", side="purchases", group=group)
            self.assertNotIn("stock", keys(rp_ns))
            self.assertEqual(rp_ns["docs"], 2)

    def test_permissions_own_only_and_warehouses(self):
        """仅本人 mine(w,d)、限仓与空仓库列表 [] 权限隔离。"""
        s = Shop("本人与限仓")
        wh2 = s.warehouse("二仓")
        p1, p2 = s.product("一号商品", buy_price="3", trade_price="10"), s.product("二号商品", buy_price="4", trade_price="12")
        c1 = s.party("customer", "公共客户")
        sup = s.party("supplier", "主供应商")
        s.doc("purchase", [(p1, 10, 3), (p2, 20, 4)], party=sup, warehouse=s.wh)
        s.doc("purchase", [(p1, 40, 3)], party=sup, warehouse=wh2)

        s.doc("sale_order", [(p1, 5, 10)], party=c1, warehouse=s.wh)
        s.doc("sale_order", [(p1, 6, 10)], party=c1, warehouse=wh2)
        s.doc("purchase_order", [(p1, 8, 3)], party=sup, warehouse=s.wh)
        s.doc("purchase_order", [(p2, 9, 4)], party=sup, warehouse=wh2)

        # 仅本人 own_only 匹配 mine(w, d)（maker 或 salesman）
        me_staff = s.staff("sales", perms=["report.view", "sale.view", "sale.edit", "buy.view", "buy.edit", "stock.view"], see_cost=True, own_only=True)
        own_so1 = s.doc("sale_order", [(p2, 3, 12)], who=me_staff, party=c1, warehouse=s.wh)
        own_so2 = s.doc("sale_order", [(p2, 2, 12)], party=c1, warehouse=s.wh, salesman=me_staff.account)
        own_po = s.doc("purchase_order", [(p2, 4, 4)], who=me_staff, party=sup, warehouse=s.wh)
        r_own_s = me_staff.get("/reports/orders", side="sales", group="detail")
        self.assertEqual({x["doc"] for x in r_own_s["rows"]}, {own_so1, own_so2})
        self.assertEqual((D(r_own_s["order_qty"]), D(r_own_s["stock"])), (D(5), D(20)))
        r_own_p = me_staff.get("/reports/orders", side="purchases", group="detail")
        self.assertEqual({x["doc"] for x in r_own_p["rows"]}, {own_po})
        self.assertEqual((D(r_own_p["order_qty"]), D(r_own_p["stock"])), (D(4), D(20)))

        # 限仓：只能看二仓的员工，订单和库存都只看二仓；传入主仓过滤返回 0
        wh2_staff = s.staff("finance", perms=["report.view", "sale.view", "buy.view", "stock.view"], see_cost=True, own_only=False, warehouses=[wh2])
        r_wh2_s = wh2_staff.get("/reports/orders", side="sales")
        self.assertEqual((r_wh2_s["docs"], D(r_wh2_s["order_qty"]), D(r_wh2_s["stock"])), (1, D(6), D(40)))
        r_wh2_forbid = wh2_staff.get("/reports/orders", side="sales", warehouse=s.wh)
        self.assertEqual((r_wh2_forbid["count"], r_wh2_forbid["docs"], D(r_wh2_forbid["order_qty"]), D(r_wh2_forbid["stock"])), (0, 0, D(0), D(0)))

        # 空仓库列表 [] 与 None 不同：warehouses=[] 时必须返回 0 单 0 库存（而非全部仓库）
        empty_wh = s.staff("finance", perms=["report.view", "sale.view", "buy.view", "stock.view"], see_cost=True, own_only=False, warehouses=[])
        r_empty_wh = empty_wh.get("/reports/orders", side="sales")
        self.assertEqual((r_empty_wh["count"], r_empty_wh["docs"], D(r_empty_wh["order_qty"]), D(r_empty_wh["stock"])), (0, 0, D(0), D(0)))

    def test_split_stock_warehouses_and_empty_vs_none(self):
        """订单限仓按 w.warehouses，查库存按 getattr(w, 'stock_warehouses', w.warehouses)，空列表与 None 严格区分。"""
        from erp import db, order_report

        s = Shop("异仓库存权限")
        wh2 = s.warehouse("分仓")
        p = s.product("矿泉水", buy_price="2", trade_price="6")
        cus, sup = s.party("customer", "客户"), s.party("supplier", "供商")
        s.doc("purchase", [(p, 10, 2)], party=sup, warehouse=s.wh)
        s.doc("purchase", [(p, 35, 2)], party=sup, warehouse=wh2)
        s.doc("sale_order", [(p, 5, 6)], party=cus, warehouse=s.wh)
        s.doc("sale_order", [(p, 7, 6)], party=cus, warehouse=wh2)

        async def run():
            conn = await asyncpg.connect(DB.url("erp_app", "biz0"))
            await db._prepare(conn)
            try:
                async with conn.transaction():
                    me = dict(await conn.fetchrow("SELECT * FROM enter($1, $2)", s.id, s.account))
                    w = db.Work(conn, s.id, s.account, me)

                    # 订单限主仓 [s.wh]，库存限分仓 [wh2]：不选仓时看分仓库存 35，选主仓时主仓不在库存授权内故库存为 0
                    w.warehouses = [s.wh]
                    w.stock_warehouses = [wh2]
                    r1 = await order_report.orders(w, side="sales", group="product")
                    self.assertEqual((r1["docs"], r1["order_qty"], r1["stock"]), (1, D(5), D(35)))
                    r1_wh = await order_report.orders(w, side="sales", group="product", warehouse=s.wh)
                    self.assertEqual((r1_wh["docs"], r1_wh["order_qty"], r1_wh["stock"]), (1, D(5), D(0)))

                    # 订单限主仓 [s.wh]，库存限空列表 [] -> 库存必须为 0，不能退回全部仓库
                    w.stock_warehouses = []
                    r2 = await order_report.orders(w, side="sales", group="product")
                    self.assertEqual((r2["docs"], r2["order_qty"], r2["stock"]), (1, D(5), D(0)))
                    self.assertEqual(r2["rows"][0]["stock"], D(0))

                    # 订单限主仓 [s.wh]，库存不限 None -> 库存为主仓 + 分仓 = 45
                    w.stock_warehouses = None
                    r3 = await order_report.orders(w, side="sales", group="party")
                    self.assertEqual((r3["docs"], r3["order_qty"], r3["stock"]), (1, D(5), D(45)))

                    # 订单限空列表 []，库存不限 None -> 0 单 0 库存
                    w.warehouses = []
                    w.stock_warehouses = None
                    r4 = await order_report.orders(w, side="sales", group="detail")
                    self.assertEqual((r4["count"], r4["docs"], r4["order_qty"], r4["stock"]), (0, 0, D(0), D(0)))
            finally:
                await conn.close()

        asyncio.run(run())

    def test_cross_company_isolation(self):
        """跨企业隔离：甲企业无论怎样筛选或带乙企业 ID，都查不到乙企业的订单和库存。"""
        a, b = Shop("甲企业"), Shop("乙企业")
        pa, pb = a.product("甲商品"), b.product("乙专属商品")
        ca, cb = a.party("customer", "甲客户"), b.party("customer", "乙专属客户")
        sa, sb = a.party("supplier", "甲供商"), b.party("supplier", "乙供商")

        a.doc("purchase", [(pa, 12, 2)], party=sa)
        b.doc("purchase", [(pb, 99, 2)], party=sb)
        a.doc("sale_order", [(pa, 5, 10)], party=ca)
        b.doc("sale_order", [(pb, 11, 10)], party=cb)
        ob = b.doc("sale_order", [(pb, 88, 10)], party=cb)
        b_no = b.get(f"/docs/{ob}")["no"]

        ra = a.get("/reports/orders", side="sales", group="detail")
        self.assertEqual((ra["count"], D(ra["order_qty"]), D(ra["stock"])), (1, D(5), D(12)))
        self.assertNotIn("乙专属", str(ra))

        # 甲企业传入乙企业的商品/客户/仓库 ID 或单号都查不到任何记录
        for params in ({"product": pb}, {"party": cb}, {"warehouse": b.wh}, {"q": b_no}, {"q": "乙专属"}):
            got = a.get("/reports/orders", side="sales", **params)
            self.assertEqual((got["count"], D(got["order_qty"]), D(got["stock"])), (0, D(0), D(0)), params)


    def test_purchase_close_unapprove_multiline_open_only_and_negative_stock(self):
        """进货订单终止/反审/折扣分摊、同单部分行完结时的仅待履约筛选，以及负库存准确呈现。"""
        s = Shop("进货与多行边界")
        s.put("/settings", {"allow_negative": True})
        p1, p2 = s.product("豆奶", buy_price="3", trade_price="8"), s.product("燕麦奶", buy_price="5", trade_price="10")
        cus, sup = s.party("customer", "零售店"), s.party("supplier", "饮品厂")
        # 制造 p1 负库存 -2，p2 从未入库（stock 表无记录 -> 0）
        s.doc("sale", [(p1, 2, 8)], party=cus)
        self.assertEqual(s.stock(p1)[0], D(-2))

        # 一张进货订单两行：p1 订 9（折扣后按 net 分摊），p2 订 4
        po = s.doc(
            "purchase_order",
            [{"product": p1, "qty": "9", "price": "4"}, {"product": p2, "qty": "4", "price": "5"}],
            party=sup,
            discount="6",
        )
        # 转进货单：p2 全部到齐 (4/4)，p1 到 3/9
        in1 = s.doc(
            "purchase",
            [
                {"product": p1, "qty": "3", "price": "4", "src_line": 1},
                {"product": p2, "qty": "4", "price": "5", "src_line": 2},
            ],
            party=sup,
            src=po,
        )
        # 此时当前库存：p1 = -2 + 3 = 1，p2 = 4；先再卖 4 瓶 p1 使 p1 = -3
        s.doc("sale", [(p1, 4, 8)], party=cus)
        self.assertEqual(s.stock(p1)[0], D(-3))

        # 仅待履约：只应返回 p1（剩 6），p2（已完结）被过滤
        open_det = s.get("/reports/orders", side="purchases", group="detail", open_only="true")
        self.assertEqual((open_det["count"], open_det["docs"]), (1, 1))
        self.assertEqual((open_det["rows"][0]["product"], D(open_det["rows"][0]["open_qty"]), D(open_det["rows"][0]["stock"])), (p1, D(6), D(-3)))
        self.assertEqual(D(open_det["stock"]), D(-3))

        # 全部：两行都在，总库存 = -3 + 4 = 1，金额恒等式成立
        all_p = s.get("/reports/orders", side="purchases", group="party")
        self.assertEqual(D(all_p["stock"]), D(1))
        self.assertEqual(D(all_p["order_amount"]), D(all_p["done_amount"]) + D(all_p["open_amount"]) + D(all_p["closed_amount"]))

        # 终止进货订单：p1 剩 6 归入 closed_qty，open_qty 归零
        s.act(po, "close")
        closed_p = s.get("/reports/orders", side="purchases", group="product")
        by_p = {x["product"]: x for x in closed_p["rows"]}
        self.assertEqual((D(by_p[p1]["done_qty"]), D(by_p[p1]["open_qty"]), D(by_p[p1]["closed_qty"])), (D(3), D(0), D(6)))
        self.assertEqual(D(by_p[p1]["order_amount"]), D(by_p[p1]["done_amount"]) + D(by_p[p1]["closed_amount"]))
        self.assertEqual(s.get("/reports/orders", side="purchases", open_only="true")["count"], 0)

        # 恢复并反审核入库单 in1：p1 回到订 9 到 0 剩 9，p2 回到订 4 到 0 剩 4
        s.act(po, "reopen")
        s.act(in1, "unapprove")
        after_un = s.get("/reports/orders", side="purchases", group="detail", open_only="true")
        self.assertEqual((after_un["count"], D(after_un["done_qty"]), D(after_un["open_qty"])), (2, D(0), D(13)))
        check(self, s.id)


if __name__ == "__main__":
    unittest.main()
