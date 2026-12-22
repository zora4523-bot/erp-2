"""经营利润导出 Excel：口径核对、费用增减、退货、空期间、跨企业隔离与权限拒绝。"""
import datetime as dt
import io
import math
import unittest
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote

from openpyxl import load_workbook

from .support import Client, D, Fail, Shop, check


def read_book(raw: bytes):
    wb = load_workbook(io.BytesIO(raw))
    ws = wb.active
    rows = [list(r) for r in ws.iter_rows(values_only=True)]
    return wb, ws, rows


def money_cell(val) -> D:
    if isinstance(val, float):
        assert not math.copysign(1.0, val) < 0 or val != 0.0, f"发现 -0.0: {val!r}"
    return D(str(val))


def parse_sheet(rows: list[list]):
    """解析导出表：表头之后拆出汇总行和收支明细行。"""
    note = rows[0][0]
    head = rows[1]
    summary = {}
    incomes = []
    expenses = []
    for kind, name, amount, desc in rows[2:]:
        val = money_cell(amount)
        if kind == "其他收入明细":
            incomes.append((name, val, desc))
        elif kind == "费用支出明细":
            expenses.append((name, val, desc))
        else:
            key = (kind, name)
            assert key not in summary, f"重复的汇总项: {key}"
            summary[key] = (val, desc)
    return note, head, summary, incomes, expenses


class ProfitExport(unittest.TestCase):
    def refused(self, status, words, fn, *a, **k):
        with self.assertRaises(Fail) as e:
            fn(*a, **k)
        self.assertEqual(e.exception.status, status, e.exception)
        self.assertIn(words, e.exception.body["error"])

    def export_raw(self, client: Client, since: str, until: str):
        r = client.http.get("/export/profit", params={"since": since, "until": until})
        if r.status_code >= 400:
            raise Fail(r)
        return r

    def assert_matches_report(self, client: Client, since: str, until: str, expected_title: str | None = None):
        report = client.get("/reports/profit", since=since, until=until)
        resp = self.export_raw(client, since, until)
        self.assertEqual(resp.headers["content-type"], "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        self.assertIn(f"filename*=UTF-8''{quote('经营利润')}.xlsx", resp.headers["content-disposition"])

        _, ws, rows = read_book(resp.content)
        self.assertEqual(ws.title, "经营利润")
        note, head, summary, incomes, expenses = parse_sheet(rows)
        self.assertEqual(head, ["分类", "项目", "金额", "说明"])
        self.assertIn(f"{since} 至 {until}", note)
        self.assertIn(f"销售单 {report['orders']} 张", note)
        if expected_title:
            self.assertIn(expected_title, note)

        want_summary = {
            ("销售", "销售额"): D(report["sale"]),
            ("销售", "销售退货"): -D(report["sale_return"]),
            ("销售", "销售净额"): D(report["revenue"]),
            ("成本", "卖出商品的成本"): -D(report["cost"]),
            ("汇总", "毛利"): D(report["gross"]),
            ("其他收入", "其他收入"): D(report["income"]),
            ("费用支出", "费用支出"): -D(report["expense"]),
            ("其他损益", "收款时少收的优惠"): -D(report["receive_discount"]),
            ("其他损益", "付款时供应商给的优惠"): D(report["pay_discount"]),
            ("其他损益", "盘点盈亏"): D(report["counted"]),
            ("其他损益", "报损、赠送、自用等出库"): -D(report["stock_out"]),
            ("其他损益", "其他入库"): D(report["stock_in"]),
            ("其他损益", "成本尾差"): D(report["fix"]),
            ("汇总", "利润"): D(report["net"]),
        }
        if "purchase_difference" in report:
            want_summary[("其他损益", "进货退货差额")] = -D(report["purchase_difference"])
        self.assertEqual(set(summary), set(want_summary))
        for k, want in want_summary.items():
            self.assertEqual(summary[k][0], want, f"{k} 不一致：导出 {summary[k][0]}，报表 {want}")

        # 导出表自身逐级加总一致
        self.assertEqual(summary[("销售", "销售额")][0] + summary[("销售", "销售退货")][0], summary[("销售", "销售净额")][0])
        self.assertEqual(summary[("销售", "销售净额")][0] + summary[("成本", "卖出商品的成本")][0], summary[("汇总", "毛利")][0])
        self.assertEqual(sum((v for _, v, _ in incomes), D(0)), summary[("其他收入", "其他收入")][0])
        self.assertEqual(sum((v for _, v, _ in expenses), D(0)), summary[("费用支出", "费用支出")][0])
        rebuilt_net = (
            summary[("汇总", "毛利")][0]
            + summary.get(("其他损益", "进货退货差额"), (D(0),))[0]
            + summary[("其他收入", "其他收入")][0]
            + summary[("费用支出", "费用支出")][0]
            + summary[("其他损益", "收款时少收的优惠")][0]
            + summary[("其他损益", "付款时供应商给的优惠")][0]
            + summary[("其他损益", "盘点盈亏")][0]
            + summary[("其他损益", "报损、赠送、自用等出库")][0]
            + summary[("其他损益", "其他入库")][0]
            + summary[("其他损益", "成本尾差")][0]
        )
        self.assertEqual(rebuilt_net, summary[("汇总", "利润")][0])

        want_incomes = [(i["name"], D(i["amount"])) for i in report["items"] if i["type"] == "income"]
        want_expenses = [(i["name"], -D(i["amount"])) for i in report["items"] if i["type"] == "expense"]
        self.assertEqual([(n, v) for n, v, _ in incomes], want_incomes)
        self.assertEqual([(n, v) for n, v, _ in expenses], want_expenses)
        return report, ws, summary, incomes, expenses

    def test_purchase_return_difference_if_present(self):
        from erp.profit_export import build_rows
        shop = Shop()
        report = shop.get("/reports/profit", since=shop.today, until=shop.today)
        report = {k: D(v) if isinstance(v, str) else v for k, v in report.items()}
        for difference in (D("1.23"), D("-1.23"), D("0")):
            data = build_rows(report | {"purchase_difference": difference})
            self.assertEqual([v[2] for v in data if v[1] == "进货退货差额"], [-difference])
        report.pop("purchase_difference", None)
        self.assertFalse(any(v[1] == "进货退货差额" for v in build_rows(report)))

    def test_download_contract(self):
        """网页和客户端能根据接口声明把成功响应识别为 Excel 文件。"""
        from erp.main import app

        operation = app.openapi()["paths"]["/api/export/profit"]["get"]
        content = operation["responses"]["200"]["content"]
        self.assertEqual(list(content), ["application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"])
        self.assertEqual(next(iter(content.values()))["schema"]["format"], "binary")

    def test_full_profit_workbook_matches_report(self):
        """逐项核对销售额、退货、成本、毛利、各项收支明细、收付款优惠、盘点、其他出入库与成本尾差。"""
        s = Shop("华兴商贸")
        s.put("/settings", {"print_title": "华兴商贸抬头"})
        p, p_fix = s.product("矿泉水", buy_price="4"), s.product("苏打水", buy_price="5")
        c, v = s.party("customer", "王记超市"), s.party("supplier", "总代理")
        items = {i["name"]: i["id"] for i in s.get("/cash-items")["rows"]}
        rebate = s.post("/cash-items", {"kind": "income", "name": "厂家返利"})["id"]
        formula_item = s.post("/cash-items", {"kind": "expense", "name": "=1+1"})["id"]
        yesterday = (dt.date.fromisoformat(s.today) - dt.timedelta(days=1)).isoformat()

        # 期初库存不算进“其他入库”利润项
        s.doc("stock_in", [(p, 10, 5)], reason="opening", date=yesterday)
        # 正常进货 + 采购高价退货（使剩余库存账面转负并调回，产生正的成本尾差 fix = 27）
        s.doc("purchase", [(p, 10, 5)], party=v)
        s.doc("purchase", [(p_fix, 10, 5)], party=v)
        s.doc("purchase_return", [(p_fix, 9, 8)], party=v)
        # 2 张已审核销售单 + 1 张草稿销售单（草稿不应计入）
        sale1 = s.doc("sale", [(p, 6, 12)], party=c)
        s.doc("sale", [(p, 4, 15)], party=c, discount="2", fee="5")
        s.doc("sale", [(p, 1, 99)], party=c, approve=False)
        # 退货 1 件
        s.doc("sale_return", [{"product": p, "qty": "1", "price": "12", "src_line": 1}], party=c, src=sale1)
        # 收款优惠与付款优惠
        s.cash("receive", 50, c, discount="3", auto=True)
        s.cash("pay", 30, v, discount="2", auto=True)
        # 多笔其他收入与费用支出（含一笔作废费用，作废不应计入）
        s.cash("income", 45, item=items["其他收入"])
        s.cash("income", 80, item=rebate)
        s.cash("expense", 25, item=items["房租"])
        s.cash("expense", 12.5, item=items["运费"])
        s.cash("expense", 7.5, item=formula_item)
        void_exp = s.cash("expense", 500, item=items["水电"])
        s.post(f"/cash/{void_exp}/void")
        # 其他入库（非期初）、其他出库（报损）、盘点（盘盈 1 件）
        s.doc("stock_in", [(p, 3, 4)], reason="other")
        s.doc("stock_out", [(p, 2)], reason="loss")
        qty_now = s.stock(p)[0]
        s.doc("count", [(p, qty_now + 1)])

        # 另一天（昨天）的销售与费用：只查今天时不应混入
        s.doc("sale", [(p, 1, 20)], party=c, date=yesterday)
        s.cash("expense", 99, item=items["工资"], date=yesterday)

        report, ws, summary, incomes, expenses = self.assert_matches_report(s, s.today, s.today, expected_title="华兴商贸抬头")
        self.assertEqual(report["orders"], 2)
        self.assertGreater(summary[("销售", "销售额")][0], 0)
        self.assertLess(summary[("销售", "销售退货")][0], 0)
        self.assertLess(summary[("其他损益", "收款时少收的优惠")][0], 0)
        self.assertGreater(summary[("其他损益", "付款时供应商给的优惠")][0], 0)
        self.assertGreater(summary[("其他损益", "盘点盈亏")][0], 0)
        self.assertLess(summary[("其他损益", "报损、赠送、自用等出库")][0], 0)
        self.assertGreater(summary[("其他损益", "其他入库")][0], 0)
        self.assertNotEqual(summary[("其他损益", "成本尾差")][0], 0)
        self.assertEqual([n for n, _, _ in incomes], ["厂家返利", "其他收入"])
        self.assertEqual([n for n, _, _ in expenses], ["房租", "运费", "=1+1"])

        # 特殊名称以文字写入，不会被当成 Excel 公式
        cell = next(c for r in ws.iter_rows() for c in r if c.value == "=1+1")
        self.assertEqual(cell.data_type, "s")

        # 扩大到包含昨天的日期范围也逐项一致
        full_report, _, _, _, full_expenses = self.assert_matches_report(s, yesterday, s.today)
        self.assertEqual(full_report["orders"], 3)
        self.assertIn("工资", [n for n, _, _ in full_expenses])
        check(self, s.id)

    def test_adding_10_yuan_expense_reduces_profit_by_10(self):
        """其他数据不变时，新增 10 元费用，导出表里的费用支出和利润同步变化 10 元。"""
        s = Shop("费用敏感测试")
        p, c, v = s.product("汽水"), s.party(), s.party("supplier")
        items = {i["name"]: i["id"] for i in s.get("/cash-items")["rows"]}
        s.doc("purchase", [(p, 20, 3)], party=v)
        s.doc("sale", [(p, 10, 8)], party=c)
        s.cash("expense", 15, item=items["房租"])

        _, _, before, _, before_exp = self.assert_matches_report(s, s.today, s.today)
        self.assertEqual(before[("费用支出", "费用支出")][0], D("-15"))
        self.assertEqual(before[("汇总", "利润")][0], D("35"))
        self.assertEqual([(n, v) for n, v, _ in before_exp], [("房租", D("-15"))])

        # 新增 10 元费用
        s.cash("expense", 10, item=items["运费"])
        _, _, after, _, after_exp = self.assert_matches_report(s, s.today, s.today)

        self.assertEqual(after[("费用支出", "费用支出")][0], before[("费用支出", "费用支出")][0] - D("10"))
        self.assertEqual(after[("汇总", "利润")][0], before[("汇总", "利润")][0] - D("10"))
        self.assertEqual(after[("汇总", "毛利")][0], before[("汇总", "毛利")][0])
        self.assertEqual([(n, v) for n, v, _ in after_exp], [("房租", D("-15")), ("运费", D("-10"))])
        check(self, s.id)

    def test_sale_return_and_return_only_period(self):
        """退货与仅发生退货的期间：金额、成本冲回与毛利、利润均与报表一致。"""
        s = Shop("退货测试")
        p, c, v, wh2 = s.product("红茶"), s.party(), s.party("supplier"), s.warehouse("二仓")
        day1 = (dt.date.fromisoformat(s.today) - dt.timedelta(days=1)).isoformat()
        day2 = s.today

        # 经典移动平均样例：10@5 + 10@9 -> 均价 7，day1 卖 3@12，再进 3@27，day2 退 1@12
        s.doc("purchase", [(p, 10, 5)], party=v, date=day1)
        s.doc("purchase", [(p, 10, 9)], party=v, warehouse=wh2, date=day1)
        sale = s.doc("sale", [(p, 3, 12)], party=c, date=day1)
        s.doc("purchase", [(p, 3, 27)], party=v, date=day1)
        s.doc("sale_return", [{"product": p, "qty": "1", "price": "12", "src_line": 1}], party=c, src=sale, date=day2)

        # 全期间（含销售与退货）
        _, _, both, _, _ = self.assert_matches_report(s, day1, day2)
        self.assertEqual(both[("销售", "销售额")][0], D("36"))
        self.assertEqual(both[("销售", "销售退货")][0], D("-12"))
        self.assertEqual(both[("销售", "销售净额")][0], D("24"))
        self.assertEqual(both[("成本", "卖出商品的成本")][0], D("-14"))
        self.assertEqual(both[("汇总", "毛利")][0], D("10"))
        self.assertEqual(both[("汇总", "利润")][0], D("10"))

        # 仅退货当天（销售额为 0、退货 -12、成本冲回 +7、毛利和利润为 -5）
        _, _, only_ret, _, _ = self.assert_matches_report(s, day2, day2)
        self.assertEqual(only_ret[("销售", "销售额")][0], D("0"))
        self.assertEqual(only_ret[("销售", "销售退货")][0], D("-12"))
        self.assertEqual(only_ret[("销售", "销售净额")][0], D("-12"))
        self.assertEqual(only_ret[("成本", "卖出商品的成本")], (D("7"), "退货冲回成本"))
        self.assertEqual(only_ret[("汇总", "毛利")][0], D("-5"))
        self.assertEqual(only_ret[("汇总", "利润")][0], D("-5"))
        check(self, s.id)

    def test_empty_period(self):
        """空期间与全新零业务企业：表头和所有汇总行都在，金额全为 0，无明细行。"""
        fresh = Shop("空企业")
        _, _, empty_new, inc1, exp1 = self.assert_matches_report(fresh, fresh.today, fresh.today, expected_title="空企业")
        self.assertTrue(all(v == 0 for v, _ in empty_new.values()))
        self.assertEqual((inc1, exp1), ([], []))

        # 有业务的企业查没有单据的旧期间
        s = Shop("历史空期")
        p, c, v = s.product("绿茶"), s.party(), s.party("supplier")
        s.doc("purchase", [(p, 5, 2)], party=v)
        s.doc("sale", [(p, 2, 6)], party=c)
        _, _, empty_old, inc2, exp2 = self.assert_matches_report(s, "2020-01-01", "2020-01-31")
        self.assertTrue(all(v == 0 for v, _ in empty_old.values()))
        self.assertEqual((inc2, exp2), ([], []))
        check(self, s.id)

    def test_cross_company_isolation(self):
        """跨企业隔离：两家企业并发导出互不串数；同一员工切换企业也只导当前企业。"""
        a, b = Shop("甲饮料公司"), Shop("乙食品公司")
        pa, ca, va = a.product("甲可乐"), a.party(), a.party("supplier")
        pb, cb, vb = b.product("乙饼干"), b.party(), b.party("supplier")
        a.doc("purchase", [(pa, 10, 2)], party=va)
        a.doc("sale", [(pa, 4, 10)], party=ca)
        inc_a = a.post("/cash-items", {"kind": "income", "name": "甲专属收入"})["id"]
        exp_a = a.post("/cash-items", {"kind": "expense", "name": "甲专属费用"})["id"]
        a.cash("income", 13, item=inc_a)
        a.cash("expense", 5, item=exp_a)

        b.doc("purchase", [(pb, 10, 3)], party=vb)
        b.doc("sale", [(pb, 5, 20)], party=cb)
        inc_b = b.post("/cash-items", {"kind": "income", "name": "乙专属收入"})["id"]
        exp_b = b.post("/cash-items", {"kind": "expense", "name": "乙专属费用"})["id"]
        b.cash("income", 29, item=inc_b)
        b.cash("expense", 11, item=exp_b)

        # 并发导出两家企业
        with ThreadPoolExecutor(4) as pool:
            futs = [pool.submit(self.export_raw, who, who.today, who.today) for who in (a, b, a, b)]
            raws = [f.result().content for f in futs]

        for raw, company_tag, other_tag, want_net in (
            (raws[0], "甲", "乙", D("40")),
            (raws[1], "乙", "甲", D("103")),
            (raws[2], "甲", "乙", D("40")),
            (raws[3], "乙", "甲", D("103")),
        ):
            _, _, rows = read_book(raw)
            text = str(rows)
            self.assertIn(f"{company_tag}专属收入", text)
            self.assertIn(f"{company_tag}专属费用", text)
            self.assertNotIn(f"{other_tag}专属收入", text)
            self.assertNotIn(f"{other_tag}专属费用", text)
            _, _, summary, _, _ = parse_sheet(rows)
            self.assertEqual(summary[("汇总", "利润")][0], want_net)

        self.assert_matches_report(a, a.today, a.today, expected_title="甲饮料公司")
        self.assert_matches_report(b, b.today, b.today, expected_title="乙食品公司")

        # 同一个会计在两家企业任职：切到哪家就只导哪家
        fin = a.staff("finance")
        code = b.post("/members", {"phone": fin.phone, "name": "兼职财务", "role": "finance"})["code"]
        fin.post("/join", {"company": b.id, "code": code, "password": "onlyme123"})
        fin = Client().login(fin.phone, "onlyme123")
        fin.post("/choose", {"company": a.id})
        _, _, sum_a, _, _ = self.assert_matches_report(fin, a.today, a.today, expected_title="甲饮料公司")
        self.assertEqual(sum_a[("汇总", "利润")][0], D("40"))
        fin.post("/choose", {"company": b.id})
        _, _, sum_b, _, _ = self.assert_matches_report(fin, b.today, b.today, expected_title="乙食品公司")
        self.assertEqual(sum_b[("汇总", "利润")][0], D("103"))
        check(self, a.id)
        check(self, b.id)

    def test_permissions_and_scope_restrictions(self):
        """有权账号可导出且口径一致；无报表权限、禁看成本、仅本人、限仓、停用及未登录均被拒绝。"""
        s = Shop("权限测试")
        wh2 = s.warehouse("分仓")
        p, c, v = s.product("豆奶"), s.party(), s.party("supplier")
        s.doc("purchase", [(p, 10, 4)], party=v)
        s.doc("sale", [(p, 2, 10)], party=c)
        day = {"since": s.today, "until": s.today}

        def disable(who: Client, role: str):
            s.put(f"/members/{who.account}", {"name": role, "role": role, "active": False})

        # 允许导出：老板、管理员、全范围财务、授予报表、资金及看成本的员工
        _, _, summary, _, _ = self.assert_matches_report(s, s.today, s.today)
        self.assertEqual(summary[("汇总", "利润")][0], D("12"))
        for role, kw in (("admin", {}), ("finance", {}), ("sales", {"perms": ["report.view", "cash.view"], "see_cost": True, "own_only": False})):
            who = s.staff(role, **kw)
            _, _, summary, _, _ = self.assert_matches_report(who, s.today, s.today)
            self.assertEqual(summary[("汇总", "利润")][0], D("12"))
            disable(who, role)
            # 停用后立即被拒绝
            self.refused(403, "已停用", self.export_raw, who, s.today, s.today)

        # 拒绝：未登录
        self.refused(401, "请先登录", Client().get, "/export/profit", **day)

        # 拒绝：无 report.view 权限（即使能看成本、全范围）
        for role, kw in (("buyer", {}), ("sales", {"perms": ["sale.view", "cash.view"], "see_cost": True, "own_only": False})):
            who = s.staff(role, **kw)
            self.refused(403, "查看报表", self.export_raw, who, s.today, s.today)
            disable(who, role)

        # 拒绝：禁看成本（即使有 report.view 且全范围，如店长）
        for role, kw in (("manager", {}), ("sales", {"perms": ["report.view"], "see_cost": False, "own_only": False})):
            who = s.staff(role, **kw)
            self.refused(403, "成本和利润", self.export_raw, who, s.today, s.today)
            disable(who, role)

        # 利润含费用和收付款优惠，只有报表权限不能从导出反查。
        no_cash = s.staff("sales", perms=["report.view"], see_cost=True, own_only=False)
        self.refused(403, "查看资金", self.export_raw, no_cash, s.today, s.today)
        disable(no_cash, "sales")

        # 拒绝：仅看本人（即使有 report.view 且看成本）
        own_only = s.staff("sales", perms=["report.view", "cash.view"], see_cost=True, own_only=True)
        self.refused(403, "整个企业", self.export_raw, own_only, s.today, s.today)
        disable(own_only, "sales")

        # 拒绝：限仓账号（即使财务有 report.view 且看成本且不限本人）
        wh_limited = s.staff("finance", warehouses=[wh2])
        self.refused(403, "整个企业", self.export_raw, wh_limited, s.today, s.today)
        disable(wh_limited, "finance")

        # 拒绝：缺少日期参数
        self.refused(422, "没有填", s.get, "/export/profit", since=s.today)
        self.refused(422, "没有填", s.get, "/export/profit", until=s.today)
        check(self, s.id)


if __name__ == "__main__":
    unittest.main()
