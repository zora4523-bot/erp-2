"""经营利润来源明细下钻验收测试：金额守恒、撤回、权限与跨模块拒绝、范围隔离、跨企业隔离与非法参数。"""
import asyncio
import datetime as dt
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from copy import copy

import asyncpg

from .support import DB, Client, D, Fail, Shop, check, rows
from erp import db as erp_db
from erp import profit_sources
from erp.rules import Stop


LEAF_PARTS = (
    "sale",
    "sale_return",
    "cost",
    "income",
    "expense",
    "receive_discount",
    "pay_discount",
    "counted",
    "stock_out",
    "stock_in",
    "fix",
)
ALL_PARTS = (*LEAF_PARTS, "revenue", "purchase_difference")


class ProfitSourcesTests(unittest.TestCase):
    def refused(self, status, words, fn, *a, **k):
        with self.assertRaises(Fail) as e:
            fn(*a, **k)
        self.assertEqual(e.exception.status, status, e.exception)
        if words:
            self.assertIn(words, e.exception.body["error"])
        return e.exception.body

    def fetch_all_pages(self, client: Client, *, since: str, until: str, part: str, item: str | None = None, size: int = 2):
        """按小页码翻完所有页，核对每页小计与全范围合计一致，且无重复、无漏行。"""
        first = client.get("/reports/profit/sources", since=since, until=until, part=part, item=item, page=1, size=size)
        all_rows = list(first["rows"])
        self._assert_page_subtotals(first)
        page = 2
        while len(all_rows) < first["count"]:
            nxt = client.get("/reports/profit/sources", since=since, until=until, part=part, item=item, page=page, size=size)
            self.assertEqual(nxt["count"], first["count"])
            self.assertEqual(D(nxt["amount"]), D(first["amount"]))
            self.assertEqual(D(nxt["impact"]), D(first["impact"]))
            self.assertEqual(nxt["qty"], first["qty"])
            self.assertTrue(nxt["rows"], f"{part} 第 {page} 页意外为空")
            self._assert_page_subtotals(nxt)
            all_rows.extend(nxt["rows"])
            page += 1
        self.assertEqual(len(all_rows), first["count"], f"{part} 分页行数不等于 count")
        self.assertEqual(len({r["id"] for r in all_rows}), len(all_rows), f"{part} 出现重复行 id")
        self.assertEqual(sum((D(r["amount"]) for r in all_rows), D(0)), D(first["amount"]), f"{part} 明细 amount 不守恒")
        self.assertEqual(sum((D(r["impact"]) for r in all_rows), D(0)), D(first["impact"]), f"{part} 明细 impact 不守恒")
        if first["qty"] is not None:
            self.assertEqual(sum((D(r["qty"]) for r in all_rows), D(0)), D(first["qty"]), f"{part} 明细 qty 不守恒")
        else:
            self.assertTrue(all(r["qty"] is None for r in all_rows))
        return first, all_rows

    def _assert_page_subtotals(self, res: dict):
        page_rows = res["rows"]
        self.assertEqual(sum((D(r["amount"]) for r in page_rows), D(0)), D(res["page_amount"]))
        self.assertEqual(sum((D(r["impact"]) for r in page_rows), D(0)), D(res["page_impact"]))
        if res["page_qty"] is not None:
            self.assertEqual(sum((D(r["qty"]) for r in page_rows), D(0)), D(res["page_qty"]))
        else:
            self.assertIsNone(res["qty"])
        # 绝不出现 -0 字符串
        for k in ("amount", "impact", "qty", "page_amount", "page_impact", "page_qty"):
            self.assertNotEqual(res.get(k), "-0")
        for r in page_rows:
            for k in ("amount", "impact", "qty"):
                self.assertNotEqual(r.get(k), "-0")
            imp = D(r["impact"])
            if imp > 0:
                self.assertEqual(r["sign"], 1)
            elif imp < 0:
                self.assertEqual(r["sign"], -1)
            else:
                self.assertEqual(r["sign"], 0)
            self.assertTrue(r["direction"])

    def assert_matches_profit(self, client: Client, since: str, until: str, *, page_size: int = 2):
        """核对每个利润项目的来源明细与 GET /reports/profit 逐项守恒，且净影响之和等于净利润。"""
        report = client.get("/reports/profit", since=since, until=until)
        impacts: dict[str, D] = {}
        details: dict[str, tuple[dict, list[dict]]] = {}
        for part in LEAF_PARTS:
            first, all_rows = self.fetch_all_pages(client, since=since, until=until, part=part, size=page_size)
            self.assertEqual(D(first["amount"]), D(report[part]), f"{part} 原值与利润表不一致")
            impacts[part] = D(first["impact"])
            details[part] = (first, all_rows)
            for r in all_rows:
                self.assertGreaterEqual(r["date"], since)
                self.assertLessEqual(r["date"], until)
                if r["doc"] is not None:
                    doc_detail = client.get(f"/docs/{r['doc']}")
                    self.assertEqual(doc_detail["no"], r["no"])
                if r["cash"] is not None:
                    cash_detail = client.get(f"/cash/{r['cash']}")
                    self.assertEqual(cash_detail["no"], r["no"])

        rev_first, rev_rows = self.fetch_all_pages(client, since=since, until=until, part="revenue", size=page_size)
        self.assertEqual(D(rev_first["amount"]), D(report["revenue"]))
        self.assertEqual(D(rev_first["impact"]), D(report["revenue"]))
        self.assertEqual(impacts["sale"] + impacts["sale_return"], D(report["revenue"]))
        self.assertEqual(D(rev_first["impact"]) + impacts["cost"], D(report["gross"]))
        details["revenue"] = (rev_first, rev_rows)

        diff_first, diff_rows = self.fetch_all_pages(client, since=since, until=until, part="purchase_difference", size=page_size)
        want_diff = D(report["purchase_difference"]) if "purchase_difference" in report else D(0)
        self.assertEqual(D(diff_first["amount"]), want_diff)
        self.assertEqual(D(diff_first["impact"]), -want_diff)
        details["purchase_difference"] = (diff_first, diff_rows)

        total_net = sum(impacts.values(), D(0)) + D(diff_first["impact"])
        self.assertEqual(total_net, D(report["net"]), "各利润项净影响之和必须等于净利润")

        # 逐项核对其他收入与费用支出分项
        for it in report["items"]:
            sub_first, sub_rows = self.fetch_all_pages(client, since=since, until=until, part=it["type"], item=it["name"], size=page_size)
            self.assertEqual(D(sub_first["amount"]), D(it["amount"]))
            self.assertEqual(sub_first["item"], it["name"])
            self.assertTrue(all(r["item_name"] == it["name"] for r in sub_rows))
        return report, details

    def test_all_parts_match_profit_report_and_conservation(self):
        """覆盖销售、退货、成本、收支及分项、折让、盘点盈亏、其他出入库与成本尾差，逐项与利润表守恒。"""
        s = Shop("恒信商贸")
        s.put("/settings", {"allow_negative": True, "points_rate": "1"})
        p1 = s.product("矿泉水", buy_price="4", trade_price="12", retail_price="12")
        p2 = s.product("苏打水", buy_price="5", trade_price="15", retail_price="15")
        p3 = s.product("可乐", buy_price="6", trade_price="14", retail_price="14")
        p_neg = s.product("先卖后补饮料", buy_price="4", trade_price="10", retail_price="10")
        c = s.party("customer", "王记超市")
        v = s.party("supplier", "总代理")
        items = {i["name"]: i["id"] for i in s.get("/cash-items")["rows"]}
        rebate = s.post("/cash-items", {"kind": "income", "name": "厂家返利"})["id"]
        eq_exp = s.post("/cash-items", {"kind": "expense", "name": "=1+1"})["id"]
        yesterday = (dt.date.fromisoformat(s.today) - dt.timedelta(days=1)).isoformat()

        # 期初入库：绝不能计入利润表与“其他入库”下钻
        s.doc("stock_in", [(p1, 10, 5), (p3, 10, 6)], reason="opening", date=yesterday)
        s.doc("stock_in", [(p3, 5, 6)], reason="opening")

        # 进货与高价进货退货（产生正的成本尾差 fix = +27）
        s.doc("purchase", [(p1, 10, 5)], party=v)
        s.doc("purchase", [(p2, 10, 5)], party=v)
        s.doc("purchase_return", [(p2, 9, 8)], party=v)

        # 先卖后补（产生负的成本尾差 fix = -3）
        s.doc("sale", [(p_neg, 3, 10)], party=c)
        s.doc("purchase", [(p_neg, 10, 5)], party=v)

        # 2 张批发销售 + 1 张零售小票 + 1 张草稿销售（草稿不应计入）
        sale1 = s.doc("sale", [(p1, 6, 12)], party=c)
        s.doc("sale", [(p1, 4, 15)], party=c, discount="2", fee="5")
        s.doc("sale", [(p1, 1, 99)], party=c, approve=False)
        retail_sale = s.post(
            "/retail/checkout",
            {
                "key": uuid.uuid4().hex,
                "type": "sale",
                "party": c,
                "warehouse": s.wh,
                "paid": "24",
                "paid_fund": s.funds["现金"],
                "lines": [{"product": p1, "qty": "2", "price": "12"}],
            },
        )["id"]

        # 批发退货 + 零售退货
        s.doc("sale_return", [{"product": p1, "qty": "1", "price": "12", "src_line": 1}], party=c, src=sale1)
        s.post(
            "/retail/return",
            {"key": uuid.uuid4().hex, "src": retail_sale, "lines": [{"src_line": 1, "qty": "1"}]},
        )

        # 收款折让（1 笔有优惠、1 笔无优惠）与付款折让（1 笔有优惠、1 笔无优惠）
        s.cash("receive", 50, c, discount="3.50", auto=True, note="收款抹零")
        s.cash("receive", 10, c, discount="0", auto=True, note="无优惠收款")
        s.cash("pay", 30, v, discount="2.25", auto=True, note="供应商折让")
        s.cash("pay", 10, v, discount="0", auto=True, note="无优惠付款")

        # 多笔其他收入与费用支出（含 1 笔作废支出，作废不计入）
        s.cash("income", 45, item=items["其他收入"], note="杂项收入")
        s.cash("income", 80, item=rebate, note="季度返利")
        s.cash("expense", 25, item=items["房租"], note="本月房租")
        s.cash("expense", 15, item=items["房租"], note="车位房租")
        s.cash("expense", 12.5, item=items["运费"])
        s.cash("expense", 7.5, item=eq_exp)
        void_exp = s.cash("expense", 500, item=items["水电"])
        s.post(f"/cash/{void_exp}/void")

        # 其他入库（非期初 + 0 元赠送）、其他出库（报损 + 自用）、盘点（同一单含盘盈和盘亏）
        s.doc("stock_in", [(p1, 3, 4)], reason="other")
        s.doc("stock_in", [(p1, 2, 0)], reason="gift")
        s.doc("stock_out", [(p1, 2)], reason="loss")
        s.doc("stock_out", [(p3, 1)], reason="use")
        q1, q3 = s.stock(p1)[0], s.stock(p3)[0]
        s.doc("count", [(p1, q1 + 2), (p3, q3 - 1)])

        # 昨天的业务：查询今天时不应混入，扩大到昨天..今天时应全部计入
        s.doc("sale", [(p1, 1, 20)], party=c, date=yesterday)
        s.cash("expense", 99, item=items["工资"], date=yesterday)

        report_today, details = self.assert_matches_profit(s, s.today, s.today, page_size=2)
        self.assertEqual(report_today["orders"], 4)  # p_neg 1 + p1 2 + retail 1
        self.assertEqual(details["sale"][0]["count"], 4)
        self.assertEqual(details["sale_return"][0]["count"], 2)
        self.assertEqual(details["cost"][0]["count"], 6)
        self.assertEqual(details["receive_discount"][0]["count"], 1)
        self.assertEqual(details["pay_discount"][0]["count"], 1)
        self.assertEqual(details["income"][0]["count"], 2)
        self.assertEqual(details["expense"][0]["count"], 4)
        self.assertEqual(details["counted"][0]["count"], 2)
        self.assertEqual(details["stock_out"][0]["count"], 2)
        self.assertEqual(details["stock_in"][0]["count"], 2)
        self.assertEqual(details["fix"][0]["count"], 2)

        # 验证盘点明细明确区分盘盈与盘亏方向
        count_dirs = {r["direction"] for r in details["counted"][1]}
        self.assertEqual(count_dirs, {"盘盈", "盘亏"})

        # 验证成本尾差同时包含正调增（+27）与负调减（-3）
        fix_impacts = sorted(D(r["impact"]) for r in details["fix"][1])
        self.assertEqual(fix_impacts, [D("-3"), D("27")])
        self.assertEqual({r["direction"] for r in details["fix"][1]}, {"调增", "调减"})

        # 验证按收支项目 id 也可精确筛选，且不存在的项目返回空而不报错
        rent_by_id, rent_rows = self.fetch_all_pages(s, since=s.today, until=s.today, part="expense", item=str(items["房租"]), size=1)
        self.assertEqual(rent_by_id["count"], 2)
        self.assertEqual(D(rent_by_id["amount"]), D("40"))
        self.assertEqual(D(rent_by_id["impact"]), D("-40"))
        self.assertEqual(rent_by_id["item"], "房租")
        self.assertEqual(len(rent_rows), 2)

        missing_item = s.get("/reports/profit/sources", since=s.today, until=s.today, part="expense", item="不存在的费用")
        self.assertEqual((missing_item["count"], missing_item["rows"], D(missing_item["amount"]), D(missing_item["impact"])), (0, [], 0, 0))
        self.assertFalse(missing_item["item_matched"])

        # 零售小票与零售退货带真实业务名称
        self.assertIn("零售小票", {r["type_name"] for r in details["sale"][1]})
        self.assertIn("零售退货", {r["type_name"] for r in details["sale_return"][1]})

        # 扩大日期范围包含昨天也完全守恒
        report_both, both_details = self.assert_matches_profit(s, yesterday, s.today, page_size=3)
        self.assertEqual(report_both["orders"], 5)
        self.assertEqual(both_details["expense"][0]["count"], 5)

        # 空期间全部返回 0 行 0 金额
        for part in ALL_PARTS:
            empty = s.get("/reports/profit/sources", since="2020-01-01", until="2020-01-31", part=part)
            self.assertEqual((empty["count"], empty["rows"], D(empty["amount"]), D(empty["impact"])), (0, [], 0, 0))

        # 越界页码返回空 rows 但保留全范围 count 和合计
        over = s.get("/reports/profit/sources", since=s.today, until=s.today, part="sale", page=99, size=2)
        self.assertEqual((over["rows"], over["count"], D(over["page_amount"]), D(over["amount"])), ([], 4, 0, D(report_today["sale"])))
        check(self, s.id)

    def test_return_only_cost_reversal_and_purchase_difference(self):
        """仅发生退货的期间：销售成本为负、利润影响为正（冲回）；进货退货差额按退货成本与退款之差核对。"""
        s = Shop("退货与差额测试")
        p, c, v = s.product("红茶"), s.party(), s.party("supplier")
        day1 = (dt.date.fromisoformat(s.today) - dt.timedelta(days=1)).isoformat()
        day2 = s.today

        s.doc("purchase", [(p, 10, 5)], party=v, date=day1)
        s.doc("purchase", [(p, 10, 9)], party=v, date=day1)
        sale = s.doc("sale", [(p, 3, 12)], party=c, date=day1)
        s.doc("sale_return", [{"product": p, "qty": "1", "price": "12", "src_line": 1}], party=c, src=sale, date=day2)

        # day2 仅退货：cost = -7，impact = +7（退货冲回成本）
        self.assert_matches_profit(s, day1, day2)
        _, day2_details = self.assert_matches_profit(s, day2, day2)
        cost_first, cost_rows = day2_details["cost"]
        self.assertEqual((D(cost_first["amount"]), D(cost_first["impact"]), D(cost_first["qty"])), (D("-7"), D("7"), D("-1")))
        self.assertEqual((cost_rows[0]["direction"], cost_rows[0]["sign"]), ("冲回", 1))
        check(self, s.id)

        # 单独测试进货退货差额（在独立测试企业中模拟含成本差异的进货退货单：既有损失也有收益）
        s2 = Shop("进货退货差额企业")
        p2, v2 = s2.product("茶叶"), s2.party("supplier", "茶厂")
        s2.doc("purchase", [(p2, 20, 10)], party=v2)
        ret_loss = s2.doc("purchase_return", [(p2, 5, 8)], party=v2)   # 退款 40，假设出库成本 50 -> 差额 +10，利润 -10
        ret_gain = s2.doc("purchase_return", [(p2, 2, 12)], party=v2)  # 退款 24，假设出库成本 20 -> 差额 -4，利润 +4
        ret_same = s2.doc("purchase_return", [(p2, 1, 10)], party=v2)  # 无差额，不列出
        # 默认基线版进货退货 cost == total -> 0 条
        base_diff = s2.get("/reports/profit/sources", since=s2.today, until=s2.today, part="purchase_difference")
        self.assertEqual((base_diff["count"], D(base_diff["amount"]), D(base_diff["impact"])), (0, 0, 0))
        # 模拟按均价结转出库成本导致 cost != total 的场景
        rows("UPDATE doc SET cost = 50 WHERE company = $1 AND id = $2", s2.id, ret_loss)
        rows("UPDATE doc SET cost = 20 WHERE company = $1 AND id = $2", s2.id, ret_gain)
        diff_first, diff_rows = self.fetch_all_pages(s2, since=s2.today, until=s2.today, part="purchase_difference", size=1)
        self.assertEqual(diff_first["count"], 2)
        self.assertEqual((D(diff_first["amount"]), D(diff_first["impact"]), D(diff_first["qty"])), (D("6"), D("-6"), D("7")))
        by_doc = {r["doc"]: r for r in diff_rows}
        self.assertNotIn(ret_same, by_doc)
        self.assertEqual((D(by_doc[ret_loss]["amount"]), D(by_doc[ret_loss]["impact"]), by_doc[ret_loss]["direction"]), (D("10"), D("-10"), "减项"))
        self.assertEqual((D(by_doc[ret_gain]["amount"]), D(by_doc[ret_gain]["impact"]), by_doc[ret_gain]["direction"]), (D("-4"), D("4"), "加项"))

    def test_reversals_unapprove_and_void_stay_conserved(self):
        """撤回（反审核与作废）后，所有来源明细均同步扣减并与利润表保持守恒，作废旧单触发的真实尾差保留。"""
        s = Shop("撤回守恒测试")
        s.put("/settings", {"allow_negative": True})
        p = s.product("汽水", buy_price="4")
        p_fix = s.product("补差水", buy_price="4")
        p_void_fix = s.product("作废尾差水", buy_price="5")
        c, v = s.party(), s.party("supplier")
        items = {i["name"]: i["id"] for i in s.get("/cash-items")["rows"]}

        s.doc("purchase", [(p, 20, 5)], party=v)
        d_sale = s.doc("sale", [(p, 5, 10)], party=c)
        d_ret = s.doc("sale_return", [{"product": p, "qty": "2", "price": "10", "src_line": 1}], party=c, src=d_sale)
        k_inc = s.cash("income", 30, item=items["其他收入"])
        k_exp = s.cash("expense", 18, item=items["房租"])
        k_rec = s.cash("receive", 20, c, discount="2", auto=True)
        k_pay = s.cash("pay", 20, v, discount="1", auto=True)
        d_in = s.doc("stock_in", [(p, 3, 6)], reason="other")
        d_out = s.doc("stock_out", [(p, 2)], reason="loss")
        d_cnt = s.doc("count", [(p, s.stock(p)[0] + 1)])

        # 场景 A：先卖后补产生 fix = -3，反审核进货后 fix 归零且不残留幽灵行
        s.doc("sale", [(p_fix, 3, 10)], party=c)
        d_buy_fix = s.doc("purchase", [(p_fix, 10, 5)], party=v)
        self.assert_matches_profit(s, s.today, s.today)
        self.assertEqual(D(s.get("/reports/profit/sources", since=s.today, until=s.today, part="fix")["impact"]), D("-3"))

        # 逐项撤回并验证守恒
        s.act(d_buy_fix, "unapprove")
        self.assertEqual(s.get("/reports/profit/sources", since=s.today, until=s.today, part="fix")["count"], 0)
        s.act(d_ret, "void")
        s.act(d_sale, "unapprove")
        s.post(f"/cash/{k_inc}/void")
        s.post(f"/cash/{k_exp}/void")
        s.post(f"/cash/{k_rec}/void")
        s.post(f"/cash/{k_pay}/void")
        s.act(d_cnt, "unapprove")
        s.act(d_out, "void")
        s.act(d_in, "unapprove")

        # 除 p_fix 那张未撤回的销售单外，其余全部归零且与利润表一致
        _, after_details = self.assert_matches_profit(s, s.today, s.today)
        for zero_part in ("sale_return", "income", "expense", "receive_discount", "pay_discount", "counted", "stock_out", "stock_in", "fix"):
            self.assertEqual((after_details[zero_part][0]["count"], D(after_details[zero_part][0]["impact"])), (0, 0), zero_part)

        # 场景 B：作废早期进货单触发真实剩余成本尾差（10@5 + 10@9 卖 10@均价7 -> 作废 10@9 产生 +20 尾差）
        s.doc("purchase", [(p_void_fix, 10, 5)], party=v)
        buy2 = s.doc("purchase", [(p_void_fix, 10, 9)], party=v)
        s.doc("sale", [(p_void_fix, 10, 12)], party=c)
        s.act(buy2, "void")
        report_b, details_b = self.assert_matches_profit(s, s.today, s.today)
        self.assertEqual(D(report_b["fix"]), D("20"))
        fix_rows = details_b["fix"][1]
        self.assertEqual(len(fix_rows), 1)
        self.assertEqual((fix_rows[0]["doc"], fix_rows[0]["status"], D(fix_rows[0]["impact"])), (buy2, "void", D("20")))
        check(self, s.id)

    def test_permissions_scope_and_cross_module_denial(self):
        """严格校验 report.view + 成本 + 全范围 + 对应来源业务权限；跨模块尾差缺一即拒；兑换不泄客户。"""
        s = Shop("权限边界企业")
        rows("UPDATE company SET seats = 30 WHERE id = $1", s.id, db_name="platform")
        s.put("/settings", {"points_rate": "1"})
        wh2 = s.warehouse("分仓")
        p = s.product("矿泉水", buy_price="4", trade_price="10", retail_price="10")
        p_fix = s.product("尾差水", buy_price="5")
        c = s.party("customer", "私密客户甲")
        v = s.party("supplier", "私密供应商乙")
        items = {i["name"]: i["id"] for i in s.get("/cash-items")["rows"]}

        s.doc("purchase", [(p, 30, 4)], party=v)
        s.doc("purchase", [(p_fix, 10, 5)], party=v)
        s.doc("purchase_return", [(p_fix, 9, 8)], party=v)  # 触发 fix = +27
        sale = s.post(
            "/retail/checkout",
            {
                "key": uuid.uuid4().hex,
                "type": "sale",
                "party": c,
                "warehouse": s.wh,
                "paid": "50",
                "paid_fund": s.funds["现金"],
                "lines": [{"product": p, "qty": "5", "price": "10"}],
            },
        )["id"]
        s.doc("sale_return", [(p, 1, 10)], party=c)
        # 积分兑换属于 stock_out，带客户信息，无 sale.view 时不能泄露客户名
        s.post(
            "/exchanges",
            {
                "key": uuid.uuid4().hex,
                "party": c,
                "warehouse": s.wh,
                "approve": True,
                "lines": [{"product": p, "qty": "1", "unit_points": "10"}],
            },
        )
        s.cash("income", 20, item=items["其他收入"])
        s.cash("expense", 15, item=items["房租"])
        s.cash("receive", 10, c, discount="1", auto=True)
        s.cash("pay", 10, v, discount="1", auto=True)
        s.doc("stock_in", [(p, 2, 4)], reason="other")
        s.doc("stock_out", [(p, 1)], reason="loss")
        s.doc("count", [(p, s.stock(p)[0] + 1)])
        self.assertTrue(sale)

        day = {"since": s.today, "until": s.today}

        # 1. 未登录 -> 401
        self.refused(401, "请先登录", Client().get, "/reports/profit/sources", part="sale", **day)

        # 2. 老板、管理员、全范围财务 -> 全部项目通过且守恒
        for who in (s, s.staff("admin"), s.staff("finance")):
            self.assert_matches_profit(who, s.today, s.today, page_size=10)

        # 3. 缺少 report.view（即使有成本和全部业务查看权限）-> 全部 403
        no_report = s.staff("sales", perms=["sale.view", "buy.view", "stock.view", "cash.view"], see_cost=True, own_only=False)
        for part in ALL_PARTS:
            self.refused(403, "查看报表", no_report.get, "/reports/profit/sources", part=part, **day)

        # 4. 无成本权限（即使有 report.view 与全部业务权限）-> 全部 403
        no_cost = s.staff("sales", perms=["report.view", "sale.view", "buy.view", "stock.view", "cash.view"], see_cost=False, own_only=False)
        for part in ALL_PARTS:
            self.refused(403, "成本和利润", no_cost.get, "/reports/profit/sources", part=part, **day)

        # 5. 仅本人（即使有 report.view + 成本 + 全部业务权限）-> 全部 403
        own_only = s.staff("sales", perms=["report.view", "sale.view", "buy.view", "stock.view", "cash.view"], see_cost=True, own_only=True)
        for part in ALL_PARTS:
            self.refused(403, "整个企业", own_only.get, "/reports/profit/sources", part=part, **day)

        # 6. 限仓（即使财务有 report.view + 成本 + 全部业务权限）-> 全部 403
        wh_limited = s.staff("finance", warehouses=[wh2])
        for part in ALL_PARTS:
            self.refused(403, "整个企业", wh_limited.get, "/reports/profit/sources", part=part, **day)

        # 7. 仅有 report.view + 成本、无任何来源业务权限 -> 全部 403，禁止泄露
        only_report = s.staff("sales", perms=["report.view"], see_cost=True, own_only=False)
        for part in ALL_PARTS:
            body = self.refused(403, "没有", only_report.get, "/reports/profit/sources", part=part, **day)
            self.assertNotIn("私密客户甲", str(body))
            self.assertNotIn("私密供应商乙", str(body))

        # 8. 与经营利润总表同一道门：缺 cash.view 时总表和全部来源都拒绝
        no_cash = s.staff("sales", perms=["report.view", "sale.view", "buy.view", "stock.view"], see_cost=True, own_only=False)
        self.refused(403, "没有", no_cash.get, "/reports/profit", **day)
        for part in ALL_PARTS:
            self.refused(403, "没有", no_cash.get, "/reports/profit/sources", part=part, **day)

        # 有 cash.view 后，各来源仍按所属模块分别核对
        sale_only = s.staff("sales", perms=["report.view", "cash.view", "sale.view"], see_cost=True, own_only=False)
        for ok_part in ("sale", "sale_return", "revenue", "cost"):
            self.assertGreaterEqual(sale_only.get("/reports/profit/sources", part=ok_part, **day)["count"], 1)
        for bad_part in ("purchase_difference", "counted", "stock_out", "stock_in", "fix"):
            self.refused(403, "没有", sale_only.get, "/reports/profit/sources", part=bad_part, **day)

        cash_only = s.staff("sales", perms=["report.view", "cash.view"], see_cost=True, own_only=False)
        for ok_part in ("income", "expense", "receive_discount", "pay_discount"):
            self.assertGreaterEqual(cash_only.get("/reports/profit/sources", part=ok_part, **day)["count"], 1)
        for bad_part in ("sale", "sale_return", "revenue", "cost", "purchase_difference", "counted", "stock_out", "stock_in", "fix"):
            self.refused(403, "没有", cash_only.get, "/reports/profit/sources", part=bad_part, **day)

        buy_only = s.staff("sales", perms=["report.view", "cash.view", "buy.view"], see_cost=True, own_only=False)
        self.assertEqual(buy_only.get("/reports/profit/sources", part="purchase_difference", **day)["count"], 0)
        for bad_part in ("sale", "sale_return", "revenue", "cost", "counted", "stock_out", "stock_in", "fix"):
            self.refused(403, "没有", buy_only.get, "/reports/profit/sources", part=bad_part, **day)

        stock_only = s.staff("sales", perms=["report.view", "cash.view", "stock.view"], see_cost=True, own_only=False)
        for ok_part in ("counted", "stock_in", "stock_out"):
            res = stock_only.get("/reports/profit/sources", part=ok_part, **day)
            self.assertGreaterEqual(res["count"], 1)
            # 无 sale.view 时，积分兑换出库不得泄露客户名称
            self.assertNotIn("私密客户甲", str(res))
        for bad_part in ("sale", "sale_return", "revenue", "cost", "purchase_difference", "fix"):
            self.refused(403, "没有", stock_only.get, "/reports/profit/sources", part=bad_part, **day)

        # 9. 跨模块成本尾差（fix）需要 stock.view + sale.view + buy.view，缺任意一个均拒绝
        for missing_label, perms in (
            ("缺 buy.view", ["report.view", "cash.view", "stock.view", "sale.view"]),
            ("缺 sale.view", ["report.view", "cash.view", "stock.view", "buy.view"]),
            ("缺 stock.view", ["report.view", "cash.view", "sale.view", "buy.view"]),
        ):
            who = s.staff("sales", perms=perms, see_cost=True, own_only=False)
            body = self.refused(403, "没有", who.get, "/reports/profit/sources", part="fix", **day)
            self.assertNotIn("私密供应商乙", str(body), missing_label)

        all_three = s.staff("sales", perms=["report.view", "cash.view", "stock.view", "sale.view", "buy.view"], see_cost=True, own_only=False)
        fix_res = all_three.get("/reports/profit/sources", part="fix", **day)
        self.assertEqual((fix_res["count"], D(fix_res["impact"])), (1, D("27")))

        # 10. 停用后立即拒绝
        s.put(f"/members/{all_three.account}", {"name": "sales", "role": "sales", "active": False})
        self.refused(403, "已停用", all_three.get, "/reports/profit/sources", part="fix", **day)

        # 11. 直接调用处理函数（绕过 @route）仍显式校验全部权限与扩展范围
        async def direct_checks():
            conn = await asyncpg.connect(DB.url("erp_app", "biz0"))
            try:
                await erp_db._prepare(conn)
                async with conn.transaction():
                    today_d = dt.date.fromisoformat(s.today)
                    me_no_rep = await conn.fetchrow("SELECT * FROM enter($1, $2)", s.id, no_report.account)
                    w_no_rep = erp_db.Work(conn, s.id, no_report.account, dict(me_no_rep) | {"seats": 30, "expires": dt.date(2099, 1, 1)})
                    with self.assertRaises(Stop) as st:
                        await profit_sources.profit_sources(w_no_rep, since=today_d, until=today_d, part="sale")
                    self.assertEqual(st.exception.status, 403)

                    me_boss = await conn.fetchrow("SELECT * FROM enter($1, $2)", s.id, s.account)
                    w_boss = erp_db.Work(conn, s.id, s.account, dict(me_boss) | {"seats": 30, "expires": dt.date(2099, 1, 1)})
                    for attr, val in (("scopes", {"funds": [1]}), ("scopes", {"stock": [s.wh]}), ("warehouses", [s.wh]), ("own", True)):
                        w_sub = copy(w_boss)
                        setattr(w_sub, attr, val)
                        with self.assertRaises(Stop) as st:
                            await profit_sources.profit_sources(w_sub, since=today_d, until=today_d, part="sale")
                        self.assertEqual(st.exception.status, 403)
            finally:
                await conn.close()

        asyncio.run(direct_checks())
        check(self, s.id)

    def test_invalid_parts_bad_params_and_readonly(self):
        """拒绝毛利、净利润、非下钻字段、非法项目名、日期倒挂、非法分页及写请求。"""
        s = Shop("参数校验企业")
        day = {"since": s.today, "until": s.today}
        yesterday = (dt.date.fromisoformat(s.today) - dt.timedelta(days=1)).isoformat()

        for bad_part in ("gross", "net", "items", "orders", "", "bogus", "profit", "sale,sale_return"):
            self.refused(422, "不支持", s.get, "/reports/profit/sources", part=bad_part, **day)

        self.refused(422, "开始日期", s.get, "/reports/profit/sources", since=s.today, until=yesterday, part="sale")
        self.refused(422, "收支项目", s.get, "/reports/profit/sources", part="sale", item="房租", **day)
        self.refused(422, "", s.get, "/reports/profit/sources", part="expense", item="1"*41, **day)
        self.assertFalse(s.get("/reports/profit/sources", part="expense", item="9"*40, **day)["item_matched"])
        self.refused(422, "没有填", s.get, "/reports/profit/sources", until=s.today, part="sale")
        self.refused(422, "没有填", s.get, "/reports/profit/sources", since=s.today, part="sale")
        self.refused(422, "没有填", s.get, "/reports/profit/sources", since=s.today, until=s.today)
        self.refused(422, "", s.get, "/reports/profit/sources", part="sale", page=0, **day)
        self.refused(422, "", s.get, "/reports/profit/sources", part="sale", size=0, **day)
        self.refused(422, "", s.get, "/reports/profit/sources", part="sale", size=501, **day)

        # 不提供任何写操作
        for method in ("POST", "PUT", "DELETE"):
            r = s.http.request(method, "/reports/profit/sources", params={"part": "sale", **day})
            self.assertEqual(r.status_code, 405)

    def test_cross_company_isolation_and_concurrent_queries(self):
        """跨企业隔离：并发查询互不串数，别家项目编号/名称查不出数据，多企业切换只看当前企业。"""
        a, b = Shop("甲饮料公司"), Shop("乙食品公司")
        pa, ca, va = a.product("甲可乐", buy_price="3"), a.party("customer", "甲客户"), a.party("supplier", "甲供应商")
        pb, cb, vb = b.product("乙饼干", buy_price="4"), b.party("customer", "乙客户"), b.party("supplier", "乙供应商")

        a.doc("purchase", [(pa, 20, 3)], party=va)
        a.doc("purchase_return", [(pa, 19, 5)], party=va)  # 甲尾差
        a.doc("sale", [(pa, 1, 10)], party=ca)
        a.cash("receive", 8, ca, discount="2", auto=True)
        inc_a = a.post("/cash-items", {"kind": "income", "name": "甲专属收入"})["id"]
        exp_a = a.post("/cash-items", {"kind": "expense", "name": "甲专属费用"})["id"]
        a.cash("income", 13, item=inc_a)
        a.cash("expense", 5, item=exp_a)
        a.doc("stock_in", [(pa, 2, 3)], reason="other")
        a.doc("stock_out", [(pa, 1)], reason="loss")
        a.doc("count", [(pa, a.stock(pa)[0] + 1)])

        b.doc("purchase", [(pb, 20, 4)], party=vb)
        b.doc("purchase_return", [(pb, 19, 6)], party=vb)  # 乙尾差
        b.doc("sale", [(pb, 1, 20)], party=cb)
        b.cash("receive", 17, cb, discount="3", auto=True)
        inc_b = b.post("/cash-items", {"kind": "income", "name": "乙专属收入"})["id"]
        exp_b = b.post("/cash-items", {"kind": "expense", "name": "乙专属费用"})["id"]
        b.cash("income", 29, item=inc_b)
        b.cash("expense", 11, item=exp_b)
        b.doc("stock_in", [(pb, 2, 4)], reason="other")
        b.doc("stock_out", [(pb, 1)], reason="loss")
        b.doc("count", [(pb, b.stock(pb)[0] + 1)])

        # 拿甲企业的收支项目 ID 和名称去查乙企业 -> 空结果，无任何甲信息
        for probe in (str(exp_a), "甲专属费用"):
            got = b.get("/reports/profit/sources", since=b.today, until=b.today, part="expense", item=probe)
            self.assertEqual((got["count"], got["rows"], D(got["amount"])), (0, [], 0))
            self.assertNotIn("甲", str(got))

        # 并发查询两家企业全部主要项目
        jobs = [(who, tag, other, part) for who, tag, other in ((a, "甲", "乙"), (b, "乙", "甲")) for part in LEAF_PARTS]
        with ThreadPoolExecutor(8) as pool:
            results = list(
                pool.map(
                    lambda j: (j, j[0].get("/reports/profit/sources", since=j[0].today, until=j[0].today, part=j[3])),
                    jobs,
                )
            )
        for (_, tag, other, part), res in results:
            self.assertNotIn(other, str(res), f"{tag} {part} 串入 {other}")
            if res["rows"]:
                self.assertIn(tag, str(res), f"{tag} {part} 缺少本企业标记")

        # 双企业财务切换企业后只看当前企业
        fin = a.staff("finance")
        code = b.post("/members", {"phone": fin.phone, "name": "兼职财务", "role": "finance"})["code"]
        fin.post("/join", {"company": b.id, "code": code, "password": "onlyme123"})
        fin = Client().login(fin.phone, "onlyme123")

        fin.post("/choose", {"company": a.id})
        self.assert_matches_profit(fin, a.today, a.today)
        self.assertNotIn("乙", str(fin.get("/reports/profit/sources", since=a.today, until=a.today, part="sale")))

        fin.post("/choose", {"company": b.id})
        self.assert_matches_profit(fin, b.today, b.today)
        self.assertNotIn("甲", str(fin.get("/reports/profit/sources", since=b.today, until=b.today, part="sale")))

        check(self, a.id)
        check(self, b.id)


if __name__ == "__main__":
    unittest.main()
