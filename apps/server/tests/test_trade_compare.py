"""进销对比分析：同屏对比进货与销售、优惠分摊、边界场景、多单去重、分页与权限隔离。"""
import datetime as dt
import unittest
from concurrent.futures import ThreadPoolExecutor

from .support import Client, D, Fail, Shop, check


def by_key(res):
    return {r["key"]: r for r in res["rows"]}


class TradeCompare(unittest.TestCase):
    def refused(self, status, words, fn, *a, **k):
        with self.assertRaises(Fail) as e:
            fn(*a, **k)
        self.assertEqual(e.exception.status, status, e.exception)
        self.assertIn(words, e.exception.body["error"])

    def test_compare_scenarios_and_discounts_and_base_units(self):
        """覆盖双方交易、只进未销、只销未进、仅退货、大单位换算、行折+整单优惠与费用分摊。"""
        s = Shop("进销对比主测试")
        day1 = (dt.date.fromisoformat(s.today) - dt.timedelta(days=2)).isoformat()
        day2 = (dt.date.fromisoformat(s.today) - dt.timedelta(days=1)).isoformat()
        day3 = s.today

        cat_drink = s.post("/categories", {"name": "饮料"})["id"]
        cat_snack = s.post("/categories", {"name": "零食"})["id"]

        # 1. 双边商品：含大单位（1 箱 = 12 瓶）、折扣、整单优惠与费用、退货
        p_both = s.product("可乐", code="KL01", spec="500ml", category=cat_drink, unit="瓶",
                           units=[{"name": "箱", "factor": "12"}])
        # 2. 只进未销
        p_buy_only = s.product("苏打水", code="SD02", spec="330ml", category=cat_drink, unit="瓶")
        # 3. 只销未进（期间内无进货，期初库存支持销售）
        p_sale_only = s.product("薯片", code="SP03", spec="100g", category=cat_snack, unit="袋")
        # 4. 仅退货（day1 进+销，查 day3 单日时只有退货）
        p_ret_only = s.product("饼干", code="BG04", spec="200g", category=cat_snack, unit="盒")

        cust, sup = s.party("customer", "华联"), s.party("supplier", "大厂")

        # 期初库存（非进货，不应计入进货对比）
        s.doc("stock_in", [(p_sale_only, 20, 4)], reason="opening", date=day1)

        # day1：给 p_ret_only 进货 10@5、销售 6@10，留到 day3 做仅退货场景
        s.doc("purchase", [(p_ret_only, 10, 5)], party=sup, date=day1)
        ret_sale_doc = s.doc("sale", [(p_ret_only, 6, 10)], party=cust, date=day1)

        # day2：双边商品与只进未销同单进货，测试整单优惠与运费按金额比例分摊且不重复扣减
        # p_both: 2 箱 (=24瓶) @ 36元/箱 = 72；p_buy_only: 10 瓶 @ 2.8 = 28；goods=100, discount=10, fee=20 -> total=110 (+10)
        # spread(+10, [72, 28]) -> [+7.20, +2.80] => p_both net=79.20, p_buy_only net=30.80
        # p_both 均价 = 79.20 / 24 = 3.30；p_buy_only 均价 = 30.80 / 10 = 3.08
        s.doc("purchase", [
            {"product": p_both, "unit": "箱", "qty": "2", "price": "36"},
            {"product": p_buy_only, "qty": "10", "price": "2.8"},
        ], party=sup, discount="10", fee="20", date=day2)
        # p_both 进货退货 4 瓶 @ 3.30 -> net=13.20
        s.doc("purchase_return", [(p_both, 4, "3.3")], party=sup, date=day2)

        # day2：销售单含行折扣、整单优惠与费用
        # p_both: 10 瓶 @ 10, rate=80 -> amount=80；p_sale_only: 5 袋 @ 4 -> amount=20；goods=100, discount=15, fee=5 -> total=90 (-10)
        # spread(-10, [80, 20]) -> [-8, -2] => p_both net=72.00 (cost=33.00), p_sale_only net=18.00 (cost=20.00)
        sale_mix = s.doc("sale", [
            {"product": p_both, "qty": "10", "price": "10", "rate": "80"},
            {"product": p_sale_only, "qty": "5", "price": "4"},
        ], party=cust, discount="15", fee="5", date=day2)
        # p_both 退货 2 瓶（按原单退：2*10*0.8=16，带走原单优惠 15*(16/100)=2.40 -> net=13.60，cost=6.60）
        s.doc("sale_return", [
            {"product": p_both, "qty": "2", "price": "10", "rate": "80", "src_line": 1},
        ], party=cust, src=sale_mix, discount="2.4", date=day2)

        # day3：p_ret_only 仅发生销售退货 2 盒 @ 10 (net=20, cost=10) 和进货退货 3 盒 @ 5 (net=15)
        s.doc("sale_return", [
            {"product": p_ret_only, "qty": "2", "price": "10", "src_line": 1},
        ], party=cust, src=ret_sale_doc, date=day3)
        s.doc("purchase_return", [(p_ret_only, 3, 5)], party=sup, date=day3)

        # 非进销单据（订单、其他入库、其他出库、盘点）不得混入进销对比
        s.doc("sale_order", [(p_both, 5, 10)], party=cust, date=day2)
        s.doc("purchase_order", [(p_both, 5, 3)], party=sup, date=day2)
        s.doc("stock_in", [(p_both, 3, 3)], reason="other", date=day2)
        s.doc("stock_out", [(p_both, 1)], reason="loss", date=day2)

        # --- 查询 day2 ~ day3（涵盖全部 4 种场景） ---
        res = s.get("/reports/compare", since=day2, until=day3, group="product")
        self.assertEqual(res["group"], "product")
        self.assertEqual(res["count"], 4)
        self.assertEqual(res["basis"]["amount"], "doc_line.net")
        self.assertEqual(res["basis"]["cost"], "doc_line.cost")
        rows = by_key(res)

        # 1. 双边商品 p_both
        r = rows[p_both]
        self.assertEqual((r["name"], r["code"], r["spec"], r["unit"]), ("可乐", "KL01", "500ml", "瓶"))
        self.assertEqual(D(r["buy_qty"]), D("24"))
        self.assertEqual(D(r["buy_return_qty"]), D("4"))
        self.assertEqual(D(r["buy_net_qty"]), D("20"))
        self.assertEqual(D(r["buy_return_rate"]), D("0.1667"))
        self.assertEqual(D(r["buy_gross_amount"]), D("79.2"))
        self.assertEqual(D(r["buy_return_amount"]), D("13.2"))
        self.assertEqual(D(r["buy_avg_price"]), D("3.3"))
        self.assertEqual(D(r["buy_net_amount"]), D("66"))
        self.assertEqual(D(r["sale_qty"]), D("10"))
        self.assertEqual(D(r["sale_return_qty"]), D("2"))
        self.assertEqual(D(r["sale_net_qty"]), D("8"))
        self.assertEqual(D(r["sale_return_rate"]), D("0.2"))
        self.assertEqual(D(r["sale_gross_amount"]), D("72"))
        self.assertEqual(D(r["sale_return_amount"]), D("13.6"))
        self.assertEqual(D(r["sale_avg_price"]), D("7.2"))
        self.assertEqual(D(r["sale_net_amount"]), D("58.4"))
        self.assertEqual(D(r["sale_cost"]), D("26.4"))
        self.assertEqual(D(r["gross_profit"]), D("32"))
        self.assertEqual(D(r["gross_margin"]), D("0.5479"))

        # 2. 只进未销 p_buy_only
        r = rows[p_buy_only]
        self.assertEqual((D(r["buy_qty"]), D(r["buy_return_qty"]), D(r["buy_net_qty"])), (D("10"), D("0"), D("10")))
        self.assertEqual((D(r["buy_return_rate"]), D(r["buy_avg_price"]), D(r["buy_net_amount"])), (D("0"), D("3.08"), D("30.8")))
        self.assertEqual((D(r["sale_qty"]), D(r["sale_return_qty"]), D(r["sale_net_qty"])), (D("0"), D("0"), D("0")))
        self.assertIsNone(r["sale_return_rate"])
        self.assertIsNone(r["sale_avg_price"])
        self.assertEqual((D(r["sale_net_amount"]), D(r["sale_cost"]), D(r["gross_profit"])), (D("0"), D("0"), D("0")))
        self.assertIsNone(r["gross_margin"])

        # 3. 只销未进 p_sale_only（负毛利场景：售价净额 18，成本 20，毛利 -2，毛利率 -0.1111）
        r = rows[p_sale_only]
        self.assertEqual((D(r["buy_qty"]), D(r["buy_return_qty"]), D(r["buy_net_qty"]), D(r["buy_net_amount"])), (D("0"), D("0"), D("0"), D("0")))
        self.assertIsNone(r["buy_return_rate"])
        self.assertIsNone(r["buy_avg_price"])
        self.assertEqual((D(r["sale_qty"]), D(r["sale_return_qty"]), D(r["sale_net_qty"])), (D("5"), D("0"), D("5")))
        self.assertEqual((D(r["sale_return_rate"]), D(r["sale_avg_price"]), D(r["sale_net_amount"])), (D("0"), D("3.6"), D("18")))
        self.assertEqual((D(r["sale_cost"]), D(r["gross_profit"]), D(r["gross_margin"])), (D("20"), D("-2"), D("-0.1111")))

        # 4. 仅退货 p_ret_only（day2~day3 期间内原单均为 0，仅退货，所有比率与均价均为空）
        r = rows[p_ret_only]
        self.assertEqual((D(r["buy_qty"]), D(r["buy_return_qty"]), D(r["buy_net_qty"]), D(r["buy_net_amount"])), (D("0"), D("3"), D("-3"), D("-15")))
        self.assertIsNone(r["buy_return_rate"])
        self.assertIsNone(r["buy_avg_price"])
        self.assertEqual((D(r["sale_qty"]), D(r["sale_return_qty"]), D(r["sale_net_qty"]), D(r["sale_net_amount"])), (D("0"), D("2"), D("-2"), D("-20")))
        self.assertIsNone(r["sale_return_rate"])
        self.assertIsNone(r["sale_avg_price"])
        self.assertEqual((D(r["sale_cost"]), D(r["gross_profit"])), (D("-10"), D("-10")))
        self.assertIsNone(r["gross_margin"])

        # --- 核对整个筛选期重算的合计，并与现有销售统计、进货统计完全对齐 ---
        tot = res["totals"]
        self.assertEqual((tot["buy_docs"], tot["sale_docs"]), (1, 1))
        self.assertEqual((D(tot["buy_qty"]), D(tot["buy_return_qty"]), D(tot["buy_net_qty"])), (D("34"), D("7"), D("27")))
        self.assertEqual(D(tot["buy_return_rate"]), D("0.2059"))      # 7 / 34
        self.assertEqual(D(tot["buy_avg_price"]), D("3.2353"))        # 110 / 34
        self.assertEqual(D(tot["buy_net_amount"]), D("81.8"))         # 110 - 13.2 - 15
        self.assertEqual((D(tot["sale_qty"]), D(tot["sale_return_qty"]), D(tot["sale_net_qty"])), (D("15"), D("4"), D("11")))
        self.assertEqual(D(tot["sale_return_rate"]), D("0.2667"))     # 4 / 15
        self.assertEqual(D(tot["sale_avg_price"]), D("6"))            # 90 / 15
        self.assertEqual(D(tot["sale_net_amount"]), D("56.4"))        # 90 - 13.6 - 20
        self.assertEqual(D(tot["sale_cost"]), D("36.4"))              # 53 - 6.6 - 10
        self.assertEqual(D(tot["gross_profit"]), D("20"))             # 56.4 - 36.4
        self.assertEqual(D(tot["gross_margin"]), D("0.3546"))         # 20 / 56.4

        sales_rep = s.get("/reports/sales", since=day2, until=day3)
        buys_rep = s.get("/reports/purchases", since=day2, until=day3)
        self.assertEqual(D(tot["sale_net_qty"]), D(sales_rep["qty"]))
        self.assertEqual(D(tot["sale_net_amount"]), D(sales_rep["amount"]))
        self.assertEqual(D(tot["sale_cost"]), D(sales_rep["cost"]))
        self.assertEqual(D(tot["gross_profit"]), D(sales_rep["profit"]))
        self.assertEqual(D(tot["sale_return_amount"]), D(sales_rep["returned"]))
        self.assertEqual(D(tot["buy_net_qty"]), D(buys_rep["qty"]))
        self.assertEqual(D(tot["buy_net_amount"]), D(buys_rep["amount"]))
        self.assertEqual(D(tot["buy_return_amount"]), D(buys_rep["returned"]))

        # 按分类与关键字筛选
        drink_only = s.get("/reports/compare", since=day2, until=day3, category=cat_drink)
        self.assertEqual(set(by_key(drink_only)), {p_both, p_buy_only})
        self.assertEqual(D(drink_only["totals"]["buy_net_amount"]), D("96.8"))
        self.assertEqual(D(drink_only["totals"]["sale_net_amount"]), D("58.4"))

        by_q = s.get("/reports/compare", since=day2, until=day3, q="SP03")
        self.assertEqual(list(by_key(by_q)), [p_sale_only])
        by_py = s.get("/reports/compare", since=day2, until=day3, q="KL")
        self.assertEqual(list(by_key(by_py)), [p_both])
        check(self, s.id)

    def test_multiple_docs_no_duplication_groups_and_unapprove_void(self):
        """多单同商品/同日/跨月不重复放大；草稿、反审核和作废单均剔除；按商品/按天/按月合计完全一致。"""
        s = Shop("多单与分组测试")
        today = dt.date.fromisoformat(s.today)
        prev_month_day = (today.replace(day=1) - dt.timedelta(days=1)).isoformat()
        cur_day = today.isoformat()
        prev_month = prev_month_day[:7]
        cur_month = cur_day[:7]

        p1 = s.product("矿泉水", unit="瓶")
        p2 = s.product("绿茶", unit="瓶")
        cust, sup = s.party("customer", "客户A"), s.party("supplier", "供货商A")

        # 上月：3 张进货单（含单据内同商品两行）+ 2 张销售单，验证多对多不会相乘重复
        s.doc("purchase", [(p1, 10, 2), (p1, 5, 2)], party=sup, date=prev_month_day)
        s.doc("purchase", [(p1, 15, 2)], party=sup, date=prev_month_day)
        s.doc("purchase", [(p2, 20, 3)], party=sup, date=prev_month_day)
        s.doc("sale", [(p1, 4, 5)], party=cust, date=prev_month_day)
        s.doc("sale", [(p1, 6, 5), (p2, 5, 6)], party=cust, date=prev_month_day)

        # 本月：1 张进货 + 1 张销售 + 1 张草稿 + 1 张反审核 + 1 张作废
        s.doc("purchase", [(p1, 10, 2)], party=sup, date=cur_day)
        s.doc("sale", [(p1, 5, 6)], party=cust, date=cur_day)

        # 以下三张单都不应出现在报表里
        s.doc("sale", [(p1, 3, 99)], party=cust, date=cur_day, approve=False)
        unapp_sale = s.doc("sale", [(p1, 2, 88)], party=cust, date=cur_day)
        s.act(unapp_sale, "unapprove")
        void_buy = s.doc("purchase", [(p2, 50, 9)], party=sup, date=cur_day)
        s.act(void_buy, "void")

        res_prod = s.get("/reports/compare", since=prev_month_day, until=cur_day, group="product")
        res_day = s.get("/reports/compare", since=prev_month_day, until=cur_day, group="day")
        res_month = s.get("/reports/compare", since=prev_month_day, until=cur_day, group="month")

        # 三个分组维度的总计完全一致
        self.assertEqual(res_prod["totals"], res_day["totals"])
        self.assertEqual(res_prod["totals"], res_month["totals"])

        # p1: 进货 10+5+15+10=40 @ 2 (80元, 3张单)，销售 4+6+5=15 (50+30=80元, 3张单，成本 30，毛利 50)
        p_rows = by_key(res_prod)
        self.assertEqual((p_rows[p1]["buy_docs"], p_rows[p1]["sale_docs"]), (3, 3))
        self.assertEqual((D(p_rows[p1]["buy_qty"]), D(p_rows[p1]["buy_net_amount"])), (D("40"), D("80")))
        self.assertEqual((D(p_rows[p1]["sale_qty"]), D(p_rows[p1]["sale_net_amount"]), D(p_rows[p1]["sale_cost"]), D(p_rows[p1]["gross_profit"])),
                         (D("15"), D("80"), D("30"), D("50")))
        # p2: 进货 20 @ 3 (60元)，销售 5 @ 6 (30元，成本 15，毛利 15) — 作废的 50 件未计入
        self.assertEqual((D(p_rows[p2]["buy_qty"]), D(p_rows[p2]["buy_net_amount"])), (D("20"), D("60")))
        self.assertEqual((D(p_rows[p2]["sale_qty"]), D(p_rows[p2]["sale_net_amount"]), D(p_rows[p2]["gross_profit"])), (D("5"), D("30"), D("15")))

        # 按天倒序
        self.assertEqual([r["key"] for r in res_day["rows"]], [cur_day, prev_month_day])
        d_rows = by_key(res_day)
        self.assertEqual((D(d_rows[cur_day]["buy_qty"]), D(d_rows[cur_day]["sale_qty"]), D(d_rows[cur_day]["sale_net_amount"])),
                         (D("10"), D("5"), D("30")))
        self.assertEqual((D(d_rows[prev_month_day]["buy_qty"]), D(d_rows[prev_month_day]["sale_qty"]), D(d_rows[prev_month_day]["sale_net_amount"])),
                         (D("50"), D("15"), D("80")))

        # 按月倒序
        self.assertEqual([r["key"] for r in res_month["rows"]], [cur_month, prev_month])
        m_rows = by_key(res_month)
        self.assertEqual(D(m_rows[cur_month]["gross_profit"]), D("20"))
        self.assertEqual(D(m_rows[prev_month]["gross_profit"]), D("45"))
        check(self, s.id)

    def test_pagination_whole_period_totals_and_empty_and_validation(self):
        """分页在服务端执行，各页无重复无遗漏，且每页合计均为整个筛选期重算后的加权比率。"""
        s = Shop("分页与空期测试")
        cust, sup = s.party("customer"), s.party("supplier")
        prods = [s.product(f"商品{i}", code=f"P0{i}") for i in range(1, 6)]

        # 不同毛利率与退货率，验证总计是加权汇总重算，而非各行简单平均
        for idx, p in enumerate(prods, 1):
            s.doc("purchase", [(p, idx * 10, 5)], party=sup)
            s.doc("sale", [(p, idx * 4, 8 + idx)], party=cust)
        # 仅给最后一个商品退货 4 件，检验退货率与均价
        s.doc("sale_return", [(prods[-1], 4, 13)], party=cust)

        all_res = s.get("/reports/compare", since=s.today, until=s.today, page=1, size=50)
        p1 = s.get("/reports/compare", since=s.today, until=s.today, page=1, size=2)
        p2 = s.get("/reports/compare", since=s.today, until=s.today, page=2, size=2)
        p3 = s.get("/reports/compare", since=s.today, until=s.today, page=3, size=2)
        p4 = s.get("/reports/compare", since=s.today, until=s.today, page=4, size=2)

        self.assertEqual((len(p1["rows"]), len(p2["rows"]), len(p3["rows"]), len(p4["rows"])), (2, 2, 1, 0))
        self.assertEqual([r["key"] for r in (*p1["rows"], *p2["rows"], *p3["rows"])], [r["key"] for r in all_res["rows"]])
        for pg in (p1, p2, p3, p4):
            self.assertEqual(pg["count"], 5)
            self.assertEqual(pg["totals"], all_res["totals"])

        # 总销售原量 = 4*(1+2+3+4+5) = 60, 退货量 = 4 -> 退货率 4/60 = 0.0667
        self.assertEqual(D(all_res["totals"]["sale_qty"]), D("60"))
        self.assertEqual(D(all_res["totals"]["sale_return_qty"]), D("4"))
        self.assertEqual(D(all_res["totals"]["sale_return_rate"]), D("0.0667"))
        # 总销售原单额 = 4*9 + 8*10 + 12*11 + 16*12 + 20*13 = 36+80+132+192+260 = 700 -> 均价 700/60 = 11.6667
        self.assertEqual(D(all_res["totals"]["sale_avg_price"]), D("11.6667"))
        # 净额 = 700 - 52 = 648，成本 = 56 * 5 = 280，毛利 = 368，毛利率 = 368 / 648 = 0.5679
        self.assertEqual(D(all_res["totals"]["sale_net_amount"]), D("648"))
        self.assertEqual(D(all_res["totals"]["gross_profit"]), D("368"))
        self.assertEqual(D(all_res["totals"]["gross_margin"]), D("0.5679"))

        # 无交易期间正常返回空表，日期填反单独提示。
        self.refused(422, "开始日期不能晚于结束日期", s.get, "/reports/compare", since=s.today, until="2020-01-01")
        empty = s.get("/reports/compare", since="2020-01-01", until="2020-01-31")
        self.assertEqual((empty["rows"], empty["count"]), ([], 0))
        t = empty["totals"]
        self.assertEqual((D(t["buy_net_amount"]), D(t["sale_net_amount"]), D(t["gross_profit"])), (D("0"), D("0"), D("0")))
        self.assertIsNone(t["buy_return_rate"])
        self.assertIsNone(t["buy_avg_price"])
        self.assertIsNone(t["sale_return_rate"])
        self.assertIsNone(t["sale_avg_price"])
        self.assertIsNone(t["gross_margin"])

        # 参数校验与特殊字符安全
        self.refused(422, "没有填", s.get, "/reports/compare", since=s.today)
        self.refused(422, "没有填", s.get, "/reports/compare", until=s.today)
        self.refused(422, "", s.get, "/reports/compare", since=s.today, until=s.today, group="party")
        self.refused(422, "", s.get, "/reports/compare", since=s.today, until=s.today, page=0)
        self.refused(422, "", s.get, "/reports/compare", since=s.today, until=s.today, size=501)
        weird = s.get("/reports/compare", since=s.today, until=s.today, q="%_'\\; DROP TABLE doc;--")
        self.assertEqual(weird["count"], 0)
        check(self, s.id)

    def test_permissions_warehouse_scope_and_own_only(self):
        """权限校验（报表/销售/进货/成本）、限仓、空仓库列表与 None 区分、仅本人（含业务员归属）。"""
        s = Shop("权限与范围测试")
        wh1, wh2 = s.wh, s.warehouse("分仓")
        p1, p2 = s.product("红茶"), s.product("咖啡")
        cust, sup = s.party("customer"), s.party("supplier")
        day = {"since": s.today, "until": s.today}

        def disable(who: Client, role: str):
            s.put(f"/members/{who.account}", {"name": role, "role": role, "active": False})

        # 主仓和分仓各有一笔进销
        s.doc("purchase", [(p1, 20, 4)], party=sup, warehouse=wh1)
        s.doc("sale", [(p1, 5, 10)], party=cust, warehouse=wh1)
        s.doc("purchase", [(p2, 10, 6)], party=sup, warehouse=wh2)
        s.doc("sale", [(p2, 4, 15)], party=cust, warehouse=wh2)

        # 未登录拒绝
        self.refused(401, "请先登录", Client().get, "/reports/compare", **day)

        # 老板、管理员、财务均可访问
        boss_all = s.get("/reports/compare", **day)
        self.assertEqual(boss_all["count"], 2)
        for role in ("admin", "finance"):
            who = s.staff(role)
            self.assertEqual(who.get("/reports/compare", **day)["totals"], boss_all["totals"])
            disable(who, role)
            self.refused(403, "已停用", who.get, "/reports/compare", **day)

        # 逐项缺少必备权限均拒绝
        cases = (
            ("sales", {"perms": ["sale.view", "buy.view"], "see_cost": True, "own_only": False}, "查看报表"),
            ("sales", {"perms": ["report.view", "buy.view"], "see_cost": True, "own_only": False}, "查看销售单"),
            ("sales", {"perms": ["report.view", "sale.view"], "see_cost": True, "own_only": False}, "查看进货单"),
            ("manager", {}, "成本和利润"),
            ("sales", {"perms": ["report.view", "sale.view", "buy.view"], "see_cost": False, "own_only": False}, "成本和利润"),
        )
        for role, kw, words in cases:
            who = s.staff(role, **kw)
            self.refused(403, words, who.get, "/reports/compare", **day)
            disable(who, role)

        # 限仓（仅 wh1）：只看到 wh1 的行与合计；手动传 warehouse=wh2 返回空
        wh1_user = s.staff("finance", warehouses=[wh1])
        r1 = wh1_user.get("/reports/compare", **day)
        self.assertEqual(list(by_key(r1)), [p1])
        self.assertEqual((D(r1["totals"]["buy_net_amount"]), D(r1["totals"]["sale_net_amount"])), (D("80"), D("50")))
        r_leak = wh1_user.get("/reports/compare", warehouse=wh2, **day)
        self.assertEqual((r_leak["count"], r_leak["rows"], D(r_leak["totals"]["sale_net_amount"])), (0, [], D("0")))
        disable(wh1_user, "finance")

        # 空仓库列表 []（不同于 None）：不得看任何仓库数据
        empty_wh_user = s.staff("finance", warehouses=[])
        r_none = empty_wh_user.get("/reports/compare", **day)
        self.assertEqual((r_none["count"], r_none["rows"]), (0, []))
        self.assertEqual((D(r_none["totals"]["buy_net_amount"]), D(r_none["totals"]["sale_net_amount"])), (D("0"), D("0")))
        r_none_wh1 = empty_wh_user.get("/reports/compare", warehouse=wh1, **day)
        self.assertEqual((r_none_wh1["count"], r_none_wh1["rows"]), (0, []))
        disable(empty_wh_user, "finance")

        # 仅本人（匹配 mine(w, d)：maker 或 salesman 是自己）+ 限仓组合
        own_user = s.staff("finance", own_only=True, warehouses=[wh1],
                           perms=["report.view", "sale.view", "sale.edit", "buy.view", "buy.edit", "stock.view"])
        # 员工自己制单的进货（wh1）与销售（wh1）
        s.doc("purchase", [(p1, 10, 4)], party=sup, warehouse=wh1, who=own_user)
        s.doc("sale", [(p1, 2, 10)], party=cust, warehouse=wh1, who=own_user)
        # 老板制单但业务员归属该员工（wh1 应计入，wh2 因限仓不计入）
        s.doc("sale", [(p1, 3, 10)], party=cust, warehouse=wh1, salesman=own_user.account)
        s.doc("sale", [(p2, 2, 15)], party=cust, warehouse=wh2, salesman=own_user.account)
        r_own = own_user.get("/reports/compare", **day)
        self.assertEqual(list(by_key(r_own)), [p1])
        self.assertEqual((D(r_own["totals"]["buy_qty"]), D(r_own["totals"]["buy_net_amount"])), (D("10"), D("40")))
        self.assertEqual((D(r_own["totals"]["sale_qty"]), D(r_own["totals"]["sale_net_amount"]), D(r_own["totals"]["gross_profit"])),
                         (D("5"), D("50"), D("30")))
        check(self, s.id)

    def test_cross_company_isolation(self):
        """跨企业隔离：并发查询互不串数；传对方仓库/分类编号不泄露；兼职切换企业只看当前企业。"""
        a, b = Shop("甲贸易"), Shop("乙商行")
        cat_a = a.post("/categories", {"name": "同名称分类"})["id"]
        cat_b = b.post("/categories", {"name": "同名称分类"})["id"]
        pa = a.product("同名可乐", code="SAME01", category=cat_a)
        pb = b.product("同名可乐", code="SAME01", category=cat_b)
        a.doc("purchase", [(pa, 10, 3)], party=a.party("supplier"))
        a.doc("sale", [(pa, 4, 8)], party=a.party("customer"))
        b.doc("purchase", [(pb, 20, 5)], party=b.party("supplier"))
        b.doc("sale", [(pb, 7, 12)], party=b.party("customer"))

        with ThreadPoolExecutor(4) as pool:
            futs = [pool.submit(who.get, "/reports/compare", since=who.today, until=who.today) for who in (a, b, a, b)]
            got = [f.result() for f in futs]

        for res, want_prod, want_buy, want_sale in (
            (got[0], pa, D("30"), D("32")),
            (got[1], pb, D("100"), D("84")),
            (got[2], pa, D("30"), D("32")),
            (got[3], pb, D("100"), D("84")),
        ):
            self.assertEqual(list(by_key(res)), [want_prod])
            self.assertEqual((D(res["totals"]["buy_net_amount"]), D(res["totals"]["sale_net_amount"])), (want_buy, want_sale))

        # 拿着乙公司的仓库或分类编号来甲公司查，返回空，绝不泄露乙公司数据
        self.assertEqual(a.get("/reports/compare", since=a.today, until=a.today, warehouse=b.wh)["count"], 0)
        self.assertEqual(a.get("/reports/compare", since=a.today, until=a.today, category=cat_b)["count"], 0)

        # 同一个财务在两家企业任职，切换企业后口径严格隔离
        fin = a.staff("finance")
        code = b.post("/members", {"phone": fin.phone, "name": "兼职财务", "role": "finance"})["code"]
        fin.post("/join", {"company": b.id, "code": code, "password": "onlyme123"})
        fin = Client().login(fin.phone, "onlyme123")
        fin.post("/choose", {"company": a.id})
        self.assertEqual(D(fin.get("/reports/compare", since=a.today, until=a.today)["totals"]["sale_net_amount"]), D("32"))
        fin.post("/choose", {"company": b.id})
        self.assertEqual(D(fin.get("/reports/compare", since=b.today, until=b.today)["totals"]["sale_net_amount"]), D("84"))
        check(self, a.id)
        check(self, b.id)

    def test_full_return_excess_return_gift_and_warehouse_filter(self):
        """同周期全退、跨期超额退货、纯赠品与仓库筛选口径。"""
        s = Shop("边界口径测试")
        wh1, wh2 = s.wh, s.warehouse("二仓")
        day1 = (dt.date.fromisoformat(s.today) - dt.timedelta(days=1)).isoformat()
        day2 = s.today
        cust, sup = s.party("customer"), s.party("supplier")
        p_full = s.product("全退品")
        p_over = s.product("超退品")
        p_gift = s.product("赠品品")

        s.doc("purchase", [(p_full, 10, 4), (p_over, 10, 5)], party=sup, warehouse=wh1, date=day1)
        s.doc("purchase", [(p_gift, 10, 3)], party=sup, warehouse=wh2, date=day1)
        over_sale = s.doc("sale", [(p_over, 6, 10)], party=cust, warehouse=wh1, date=day1)

        # day2：p_full 卖 5 退 5（全退）；p_over 卖 2 但从 day1 退 4（退货率 200%，净额 -20）；p_gift 在 wh2 纯赠 2 件
        full_sale = s.doc("sale", [(p_full, 5, 10)], party=cust, warehouse=wh1, date=day2)
        s.doc("sale_return", [{"product": p_full, "qty": "5", "price": "10", "src_line": 1}], party=cust, warehouse=wh1, src=full_sale, date=day2)
        s.doc("sale", [(p_over, 2, 10)], party=cust, warehouse=wh1, date=day2)
        s.doc("sale_return", [{"product": p_over, "qty": "4", "price": "10", "src_line": 1}], party=cust, warehouse=wh1, src=over_sale, date=day2)
        s.doc("sale", [{"product": p_gift, "qty": "2", "gift": True}], party=cust, warehouse=wh2, date=day2)

        res = s.get("/reports/compare", since=day2, until=day2)
        rows = by_key(res)
        # 全退：退货率 100%，均价 10，净额 0，毛利率为空
        rf = rows[p_full]
        self.assertEqual((D(rf["sale_qty"]), D(rf["sale_return_qty"]), D(rf["sale_net_qty"])), (D("5"), D("5"), D("0")))
        self.assertEqual((D(rf["sale_return_rate"]), D(rf["sale_avg_price"]), D(rf["sale_net_amount"]), D(rf["gross_profit"])), (D("1"), D("10"), D("0"), D("0")))
        self.assertIsNone(rf["gross_margin"])
        # 超额退货：退货率 2，均价 10，净额 -20，成本 -10，毛利 -10，毛利率为空
        ro = rows[p_over]
        self.assertEqual((D(ro["sale_return_rate"]), D(ro["sale_avg_price"]), D(ro["sale_net_amount"]), D(ro["sale_cost"]), D(ro["gross_profit"])),
                         (D("2"), D("10"), D("-20"), D("-10"), D("-10")))
        self.assertIsNone(ro["gross_margin"])
        # 纯赠品：均价 0，净额 0，成本 6，毛利 -6，毛利率为空
        rg = rows[p_gift]
        self.assertEqual((D(rg["sale_qty"]), D(rg["sale_avg_price"]), D(rg["sale_net_amount"]), D(rg["sale_cost"]), D(rg["gross_profit"])),
                         (D("2"), D("0"), D("0"), D("6"), D("-6")))
        self.assertIsNone(rg["gross_margin"])

        # 老板按仓库筛选
        w1 = s.get("/reports/compare", since=day2, until=day2, warehouse=wh1)
        w2 = s.get("/reports/compare", since=day2, until=day2, warehouse=wh2)
        self.assertEqual(set(by_key(w1)), {p_full, p_over})
        self.assertEqual(set(by_key(w2)), {p_gift})
        check(self, s.id)

    def test_delegated_multi_warehouse_receipt_counts_once_on_empty_pages(self):
        s = Shop()
        sales = s.staff("finance", own_only=True)
        s.put("/settings", dict(choose_preparer=True))
        north = s.warehouse("分仓")
        first, second = s.product(name="礼品甲", brand="新品"), s.product(name="礼品乙", brand="常规")
        opening = [dict(product=first, warehouse=s.wh, qty=10, price=1),
                   dict(product=first, warehouse=north, qty=10, price=1),
                   dict(product=second, warehouse=north, qty=10, price=1)]
        s.doc("stock_in", opening, reason="opening")
        s.doc("sale", [dict(row, qty=1, price=2) for row in opening], party=s.party(), prepared_by=sales.account)
        s.doc("sale", [(first, 1, 10)], party=s.party())  # 本人范围外
        for group, count in (("product", 2), ("day", 1), ("month", 1)):
            with self.subTest(group=group):
                params = dict(group=group, since=s.today, until=s.today, size=1)
                all_rows = sales.get("/reports/compare", **params)
                past = sales.get("/reports/compare", page=3, **params)
                self.assertEqual((past["rows"], past["count"], past["totals"]), ([], count, all_rows["totals"]))
                self.assertEqual((past["totals"]["sale_docs"], D(past["totals"]["sale_gross_amount"])), (1, 6))
                narrowed = sales.get("/reports/compare", warehouse=north, brand="新品", q="礼品", **params)
                self.assertEqual((narrowed["count"], D(narrowed["totals"]["sale_qty"])), (1, 1))
        check(self, s.id)


if __name__ == "__main__":
    unittest.main()
