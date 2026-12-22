"""收付款/收支、资金流水、资金账户导出 Excel 验收测试。"""
import datetime as dt
import io
import math
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from urllib.parse import quote

from openpyxl import load_workbook

from .support import Client, D, Fail, Shop, check

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def read_book(raw: bytes):
    wb = load_workbook(io.BytesIO(raw))
    ws = wb.active
    rows = [list(r) for r in ws.iter_rows(values_only=True)]
    return wb, ws, rows


def money_cell(val) -> D:
    assert val is not None, "金额单元格为空"
    if isinstance(val, float):
        assert not (math.copysign(1.0, val) < 0 and val == 0.0), f"发现 -0.0: {val!r}"
    return D(str(val))


def split_cash_sheet(rows: list[list]):
    """拆出收付款导出表的说明、表头、明细行、分类汇总与总计行。"""
    note, head = rows[0][0], rows[1]
    detail, by_rows, totals = [], [], {}
    for r in rows[2:]:
        tag = r[0]
        if tag == "分类汇总":
            by_rows.append(r)
        elif tag == "汇总":
            totals[r[2]] = r
        else:
            detail.append(r)
    return note, head, detail, by_rows, totals


def split_moves_sheet(rows: list[list]):
    """拆出资金流水导出表的说明、表头、明细行与汇总行。"""
    note, head = rows[0][0], rows[1]
    detail, totals = [], {}
    for r in rows[2:]:
        if r[0] == "汇总":
            totals[r[3]] = r
        else:
            detail.append(r)
    return note, head, detail, totals


class MoneyExportTests(unittest.TestCase):
    def refused(self, status, words, fn, *a, **k):
        with self.assertRaises(Fail) as e:
            fn(*a, **k)
        self.assertEqual(e.exception.status, status, e.exception)
        self.assertIn(words, e.exception.body["error"])

    def export_raw(self, client: Client, path: str, **params):
        r = client.http.get(path, params={k: v for k, v in params.items() if v is not None})
        if r.status_code >= 400:
            raise Fail(r)
        return r

    def assert_xlsx(self, resp, title: str):
        self.assertEqual(resp.headers["content-type"], XLSX)
        self.assertIn(f"filename*=UTF-8''{quote(title)}.xlsx", resp.headers["content-disposition"])
        wb, ws, rows = read_book(resp.content)
        self.assertEqual(ws.title, title)
        return wb, ws, rows

    def test_download_contract(self):
        """三个导出接口均声明真实 XLSX 二进制响应，且不触发循环导入。"""
        from erp.main import app

        paths = app.openapi()["paths"]
        for path in ("/api/export/cash", "/api/export/fund-moves", "/api/export/funds"):
            self.assertIn(path, paths, f"缺少接口 {path}")
            content = paths[path]["get"]["responses"]["200"]["content"]
            self.assertEqual(list(content), [XLSX])
            self.assertEqual(content[XLSX]["schema"]["format"], "binary")

    def test_cash_export_matches_listing_filters_sorting_and_summaries(self):
        """W027/029 收款付款、W031/032 其他收入支出及全部筛选：排序、字段、汇总和防调拨误计。"""
        s = Shop("盛泰商贸")
        s.put("/settings", {"print_title": "盛泰商贸抬头"})
        p = s.product("苏打水", buy_price="3", trade_price="8")
        c = s.party("customer", "恒丰超市", opening="-20")
        v = s.party("supplier", "总厂直供", opening="-15")
        items = {i["name"]: i["id"] for i in s.get("/cash-items")["rows"]}
        formula_item = s.post("/cash-items", {"kind": "expense", "name": "=1+1"})["id"]
        rebate_item = s.post("/cash-items", {"kind": "income", "name": "返利收入"})["id"]
        yesterday = (dt.date.fromisoformat(s.today) - dt.timedelta(days=1)).isoformat()

        # 进货和销售（含随单收款）
        s.doc("purchase", [(p, 20, 3)], party=v, date=yesterday)
        s.doc("sale", [(p, 10, 8)], party=c, paid="30", paid_fund=s.funds["现金"], date=yesterday)

        # W027 收款（含优惠与余款）、客户退款
        s.cash("receive", 100, c, fund="微信", discount="5", auto=True, note="000123")
        s.cash("refund", 12, c, fund="现金", note="退回余款")
        # W029 付款（含优惠）、供应商退款
        s.cash("pay", 40, v, fund="银行卡", discount="2", auto=True, note="付货款")
        s.cash("pay_back", 8, v, fund="银行卡", note="供应商退差")
        # W031 其他收入、W032 费用支出（含公式开头项目名与备注）
        s.cash("income", 60, item=rebate_item, fund="微信", note="=SUM(A1:A2)")
        s.cash("expense", 25, item=formula_item, fund="现金", note="00100")
        # 账户互转：绝不能计入收入或支出
        s.cash("move", None, funds=[{"fund": s.funds["微信"], "amount": "500"}, {"fund": s.funds["银行卡"], "amount": "500"}], note="资金调拨")
        # 作废单据：有效列表中不出现，已作废列表中明确冲回
        void_rec = s.cash("receive", 77, c, fund="现金", note="误录收款")
        s.post(f"/cash/{void_rec}/void")
        void_exp = s.cash("expense", 33, item=items["房租"], fund="现金", note="误录支出")
        s.post(f"/cash/{void_exp}/void")

        # 1. 默认全部（有效）
        api_all = s.get("/cash", size=500)
        resp = self.export_raw(s, "/export/cash")
        _, ws, rows = self.assert_xlsx(resp, "收付款和收支")
        note, head, detail, by_rows, totals = split_cash_sheet(rows)
        self.assertIn("盛泰商贸抬头", note)
        self.assertEqual(head, ["单号", "日期", "业务", "收付方向", "往来单位", "收支项目", "账户", "金额", "优惠", "余款", "状态", "来源", "备注", "经手"])

        # 排序与条数和 GET /cash 完全一致
        self.assertEqual(len(detail), api_all["count"])
        self.assertEqual([r[0] for r in detail], [x["no"] for x in api_all["rows"]])

        # 按类型核对方向、符号和数值
        by_no = {r[0]: r for r in detail}
        for x in api_all["rows"]:
            row = by_no[x["no"]]
            amt = money_cell(row[7])
            if x["type"] in ("receive", "pay_back", "income"):
                self.assertEqual(amt, D(x["amount"]))
                self.assertIn(row[3], ("收款", "收入"))
            elif x["type"] in ("refund", "pay", "expense"):
                self.assertEqual(amt, -D(x["amount"]))
                self.assertIn(row[3], ("付款", "支出"))
            else:
                self.assertEqual(amt, D(x["amount"]))
                self.assertIn(row[3], ("资金调拨", "期初（不动账户）"))
            self.assertEqual(row[10], "有效")
            self.assertEqual(row[11], "随单" if x["doc"] else "手工登记")

        # 分类汇总与 API by 一致
        self.assertEqual(len(by_rows), len(api_all["by"]))
        # 收款/收入合计仅含 receive(30+100)+pay_back(8)+income(60) = 198，不含 move(500) 与 pre_in(20)
        self.assertEqual(money_cell(totals["收款/收入合计"][7]), D("198"))
        # 付款/支出合计仅含 refund(12)+pay(40)+expense(25) = -77，不含 move(500) 与 pre_out(15)
        self.assertEqual(money_cell(totals["付款/支出合计"][7]), D("-77"))
        # 收支净额 = 198 - 77 = 121，不受 500 调拨影响
        self.assertEqual(money_cell(totals["收支净额"][7]), D("121"))
        self.assertEqual(money_cell(totals["收支净额"][8]), D("7"))
        # 资金调拨单列
        self.assertEqual(money_cell(totals["资金调拨合计"][7]), D("500"))
        self.assertIn("不计入", totals["资金调拨合计"][12])

        # 公式字符安全写为文本，前导零完整保留
        for text in ("=1+1", "=SUM(A1:A2)", "000123", "00100"):
            cell = next(c for r in ws.iter_rows() for c in r if c.value == text)
            self.assertEqual(cell.data_type, "s")

        # 2. 按标签/条件筛选均与 GET /cash 一致
        for query_params in (
            {"type": "receive,refund,pre_in"},
            {"type": "pay,pay_back,pre_out"},
            {"type": "expense,income"},
            {"type": "receive"},
            {"type": "pay"},
            {"type": "income"},
            {"type": "expense"},
            {"type": "move"},
            {"spare": "true"},
            {"q": "恒丰"},
            {"party": c},
            {"item": formula_item},
            {"fund": s.funds["微信"]},
            {"since": s.today, "until": s.today},
            {"since": yesterday, "until": yesterday},
        ):
            want = s.get("/cash", size=500, **query_params)
            _, _, sub_rows = self.assert_xlsx(self.export_raw(s, "/export/cash", **query_params), "收付款和收支")
            _, _, sub_detail, _, sub_totals = split_cash_sheet(sub_rows)
            self.assertEqual([r[0] for r in sub_detail], [x["no"] for x in want["rows"]], query_params)
            if query_params.get("type") == "move":
                self.assertEqual(money_cell(sub_totals["收款/收入合计"][7]), D("0"))
                self.assertEqual(money_cell(sub_totals["付款/支出合计"][7]), D("0"))
                self.assertEqual(money_cell(sub_totals["收支净额"][7]), D("0"))
                self.assertEqual(money_cell(sub_totals["资金调拨合计"][7]), D("500"))

        # 3. 已作废列表明确冲回
        void_api = s.get("/cash", status="void", size=500)
        _, _, void_rows = self.assert_xlsx(self.export_raw(s, "/export/cash", status="void"), "收付款和收支")
        _, _, void_detail, _, void_totals = split_cash_sheet(void_rows)
        self.assertEqual([r[0] for r in void_detail], [x["no"] for x in void_api["rows"]])
        self.assertTrue(all(r[10] == "已作废（冲回）" for r in void_detail))
        self.assertIn("已作废收款/收入合计", void_totals)
        self.assertIn("已作废付款/支出合计", void_totals)
        self.assertNotIn("收支净额", void_totals)

        # 4. 空期间与非法参数
        _, _, empty_rows = self.assert_xlsx(self.export_raw(s, "/export/cash", since="2020-01-01", until="2020-01-31"), "收付款和收支")
        _, _, empty_detail, empty_by, empty_totals = split_cash_sheet(empty_rows)
        self.assertEqual((empty_detail, empty_by, empty_totals), ([], [], {}))
        self.refused(422, "不能晚于", self.export_raw, s, "/export/cash", since=s.today, until=yesterday)
        self.refused(422, "没有这种收付款单", self.export_raw, s, "/export/cash", type="bogus")
        check(self, s.id)

    def test_fund_moves_export_directions_reversals_transfers_and_filters(self):
        """W035 资金流水：收/付、冲回、账户互转不计收支、单账户与日期筛选、不推算汇总余额。"""
        s = Shop("流水测试公司")
        c, v = s.party("customer", "晨光店"), s.party("supplier", "阳光厂")
        items = {i["name"]: i["id"] for i in s.get("/cash-items")["rows"]}
        yesterday = (dt.date.fromisoformat(s.today) - dt.timedelta(days=1)).isoformat()

        # 期初账户 + 余额调整
        biz_card = s.post("/funds", {"name": "对公卡", "opening": "1000", "note": "主结算卡"})["id"]
        s.post(f"/funds/{biz_card}/adjust", {"balance": "980", "note": "银行手续费"})

        # 各类正常与作废流水
        s.cash("receive", 150, c, fund="现金", date=yesterday, note="昨日货款")
        s.cash("pay", 45, v, fund="银行卡", date=yesterday, note="昨日付款")
        s.cash("income", 30, item=items["其他收入"], fund="微信", note="=1+2")
        s.cash("expense", 18, item=items["运费"], fund="现金", note="00077")
        # 互转：全部账户口径不计入收入和支出
        s.cash("move", None, funds=[{"fund": s.funds["现金"], "amount": "200"}, {"fund": s.funds["银行卡"], "amount": "200"}], note="存现")
        # 作废收款、作废付款、作废互转 -> 产生冲回流水并抵消原收支
        void_rec = s.cash("receive", 88, c, fund="微信")
        s.post(f"/cash/{void_rec}/void")
        void_pay = s.cash("pay", 66, v, fund="银行卡")
        s.post(f"/cash/{void_pay}/void")
        void_mv = s.cash("move", None, funds=[{"fund": s.funds["微信"], "amount": "90"}, {"fund": biz_card, "amount": "90"}])
        s.post(f"/cash/{void_mv}/void")

        # 1. 全部账户流水
        api_all = s.get("/funds/moves", size=500)
        _, ws, rows = self.assert_xlsx(self.export_raw(s, "/export/fund-moves"), "资金流水")
        note, head, detail, totals = split_moves_sheet(rows)
        self.assertEqual(head, ["日期", "记账时间", "账户", "业务", "收付方向", "冲回", "单号", "对方或项目", "备注", "金额", "余额"])
        self.assertIn("全部账户", note)
        self.assertEqual(len(detail), api_all["count"])

        # 顺序、金额、变动后余额与 GET /funds/moves 一致
        for excel_row, api_row in zip(detail, api_all["rows"]):
            self.assertEqual(excel_row[0], api_row["date"])
            self.assertEqual(excel_row[2], api_row["fund_name"])
            self.assertEqual(excel_row[3], api_row["name"])
            self.assertEqual(excel_row[5], "冲回" if api_row["undo"] else "正常")
            self.assertEqual(money_cell(excel_row[9]), D(api_row["amount"]))
            self.assertEqual(money_cell(excel_row[10]), D(api_row["after"]))

        # 核对方向和冲回标识
        directions = {(r[3], r[4], r[5]) for r in detail}
        self.assertIn(("收款单", "收款", "正常"), directions)
        self.assertIn(("作废收款单", "收款冲回", "冲回"), directions)
        self.assertIn(("付款单", "付款", "正常"), directions)
        self.assertIn(("作废付款单", "付款冲回", "冲回"), directions)
        self.assertIn(("账户互转", "调拨转出", "正常"), directions)
        self.assertIn(("账户互转", "调拨转入", "正常"), directions)
        self.assertIn(("作废账户互转", "调拨转出冲回", "冲回"), directions)
        self.assertIn(("作废账户互转", "调拨转入冲回", "冲回"), directions)
        self.assertIn(("期初余额", "期初余额", "正常"), directions)
        self.assertIn(("余额调整", "余额调减", "正常"), directions)

        # 汇总：收入 = 150 + 30 = 180，支出 = 45 + 18 + 20(调整) = 83，调拨(200, 90)和期初(1000)与作废(88, 66)均未误算
        self.assertEqual(D(api_all["income"]), D("180"))
        self.assertEqual(D(api_all["outgo"]), D("83"))
        self.assertEqual(money_cell(totals["收入合计"][9]), D("180"))
        self.assertEqual(money_cell(totals["支出合计"][9]), D("-83"))
        self.assertEqual(money_cell(totals["净收支"][9]), D("97"))
        # 汇总行绝不推算或加总余额列
        for k in ("收入合计", "支出合计", "净收支"):
            self.assertIsNone(totals[k][10])

        # 文本公式与前导零保护
        for text in ("=1+2", "00077"):
            cell = next(c for r in ws.iter_rows() for c in r if c.value == text)
            self.assertEqual(cell.data_type, "s")

        # 2. 单账户 + 日期范围筛选与 GET /funds/moves 一致
        for query_params in (
            {"fund": s.funds["银行卡"]},
            {"fund": biz_card},
            {"since": s.today, "until": s.today},
            {"fund": s.funds["现金"], "since": yesterday, "until": yesterday},
        ):
            want = s.get("/funds/moves", size=500, **query_params)
            _, _, sub_rows = self.assert_xlsx(self.export_raw(s, "/export/fund-moves", **query_params), "资金流水")
            _, _, sub_detail, sub_totals = split_moves_sheet(sub_rows)
            self.assertEqual(len(sub_detail), want["count"], query_params)
            self.assertEqual([money_cell(r[9]) for r in sub_detail], [D(x["amount"]) for x in want["rows"]])
            self.assertEqual(money_cell(sub_totals["收入合计"][9]), D(want["income"]))
            self.assertEqual(money_cell(sub_totals["支出合计"][9]), -D(want["outgo"]) if D(want["outgo"]) else D(0))
            self.assertIsNone(sub_totals["净收支"][10])

        # 3. 空期间与非法日期
        _, _, empty_rows = self.assert_xlsx(self.export_raw(s, "/export/fund-moves", since="2020-01-01", until="2020-01-31"), "资金流水")
        _, _, empty_detail, empty_totals = split_moves_sheet(empty_rows)
        self.assertEqual((empty_detail, empty_totals), ([], {}))
        self.refused(422, "不能晚于", self.export_raw, s, "/export/fund-moves", since=s.today, until=yesterday)
        check(self, s.id)

    def test_funds_export_matches_accounts_and_totals(self):
        """W060 资金账户：排序、停用与默认标识、余额与合计、特殊名称保护。"""
        s = Shop("账户汇总公司")
        c = s.party("customer", "客户甲")
        s.post("/funds", {"name": "=1+1", "opening": "120.50", "note": "=SUM(B1:B2)"})
        s.post("/funds", {"name": "008800", "opening": "-30.25", "note": "00123"})
        s.put(f"/funds/{s.funds['支付宝']}", {"name": "支付宝", "active": False, "note": "旧账户"})
        s.cash("receive", 50, c, fund="现金")

        api_funds = s.get("/funds")["rows"]
        _, ws, rows = self.assert_xlsx(self.export_raw(s, "/export/funds"), "资金账户")
        note, head = rows[0][0], rows[1]
        self.assertEqual(head, ["账户名称", "默认账户", "状态", "当前余额", "备注"])
        self.assertIn("账户汇总公司", note)

        detail, total_row = rows[2:-1], rows[-1]
        self.assertEqual(len(detail), len(api_funds))
        self.assertEqual([r[0] for r in detail], [x["name"] for x in api_funds])
        for excel_row, api_row in zip(detail, api_funds):
            self.assertEqual(excel_row[1], "是" if api_row["is_default"] else None)
            self.assertEqual(excel_row[2], "在用" if api_row["active"] else "已停用")
            self.assertEqual(money_cell(excel_row[3]), D(api_row["balance"]))
            self.assertEqual(excel_row[4] or "", api_row["note"])

        expected_total = sum((D(x["balance"]) for x in api_funds), D(0))
        self.assertEqual(total_row[0], "合计")
        self.assertEqual(money_cell(total_row[3]), expected_total)
        self.assertEqual(expected_total, D("140.25"))

        for text in ("=1+1", "=SUM(B1:B2)", "008800", "00123"):
            cell = next(c for r in ws.iter_rows() for c in r if c.value == text)
            self.assertEqual(cell.data_type, "s")
        check(self, s.id)

    def test_pagination_and_row_limit_never_silently_truncates(self):
        """多页数据全部导出不漏行；超过上限 20000 明确 413 拒绝，绝不静默删行。"""
        from erp import money_export

        s = Shop("分页上限测试")
        c = s.party("customer", "大客户")
        for i in range(25):
            s.cash("receive", 1 + i, c, fund="现金", note=f"第{i + 1}笔")

        # 1. 超过页面默认 20 条，仍导出全部 25 条
        _, _, rows = self.assert_xlsx(self.export_raw(s, "/export/cash"), "收付款和收支")
        _, _, detail, _, totals = split_cash_sheet(rows)
        self.assertEqual(len(detail), 25)
        self.assertEqual(money_cell(totals["收款/收入合计"][7]), D(sum(range(1, 26))))

        # 2. 调小分页步长实测跨多页拼接（cash 和 fund-moves）
        with patch.object(money_export, "PAGE_SIZE", 4):
            _, _, paged_cash = self.assert_xlsx(self.export_raw(s, "/export/cash"), "收付款和收支")
            _, _, paged_cash_detail, _, _ = split_cash_sheet(paged_cash)
            self.assertEqual(len(paged_cash_detail), 25)

            _, _, paged_moves = self.assert_xlsx(self.export_raw(s, "/export/fund-moves"), "资金流水")
            _, _, paged_moves_detail, paged_moves_totals = split_moves_sheet(paged_moves)
            self.assertEqual(len(paged_moves_detail), 25)
            self.assertEqual(money_cell(paged_moves_totals["收入合计"][9]), D(sum(range(1, 26))))

        # 3. 超过导出上限 -> 明确 413 拒绝
        self.assertEqual(money_export.MAX_ROWS, 20000)
        with patch.object(money_export, "MAX_ROWS", 3):
            for path in ("/export/cash", "/export/fund-moves", "/export/funds"):
                self.refused(413, "一次最多导出 3 条", self.export_raw, s, path)
        check(self, s.id)

    def test_permissions_scope_and_no_cost_or_balance_leak(self):
        """权限与范围：无资金权限（含仅有开单权限）拒绝；无成本权限防进价倒推；仅本人不露余额和他人流水。"""
        s = Shop("权限边界公司")
        p = s.product("矿泉水", buy_price="4", trade_price="10")
        pub_cust = s.party("customer", "公共客户")
        boss_cust = s.party("customer", "老板专属客户", salesman=s.account)
        supplier = s.party("supplier", "秘密供应商")
        items = {i["name"]: i["id"] for i in s.get("/cash-items")["rows"]}

        # 设置账户期初与业务流水
        s.post("/funds", {"name": "金库", "opening": "5000"})
        s.doc("purchase", [(p, 50, 4)], party=supplier)
        s.cash("pay", 123, supplier, fund="现金", note="进货秘密款")
        s.cash("receive", 456, boss_cust, fund="现金", note="老板收款")
        s.cash("expense", 89, item=items["房租"], fund="现金", note="公司房租")

        # 1. 未登录 -> 401
        for path in ("/export/cash", "/export/fund-moves", "/export/funds"):
            self.refused(401, "请先登录", self.export_raw, Client(), path)

        # 2. 仅有开单权限、无 cash.view（销售员、采购员、仓管员）：即使 GET /funds 能拿名称选账户，导出全部 403
        for role, kw in (
            ("sales", {}),
            ("buyer", {}),
            ("keeper", {}),
            ("sales", {"perms": ["sale.view", "sale.edit", "buy.view", "buy.edit", "stock.view", "stock.edit"], "see_cost": True, "own_only": False}),
        ):
            who = s.staff(role, **kw)
            self.assertGreater(len(who.get("/funds")["rows"]), 0)  # 开单可选账户名
            for path in ("/export/cash", "/export/fund-moves", "/export/funds"):
                self.refused(403, "查看资金", self.export_raw, who, path)
            s.put(f"/members/{who.account}", {"name": role, "role": role, "active": False})

        # 3. 店长（有 cash.view、无看成本、非仅本人）：可导出非供应商收支和资金账户，但供应商信息严密遮蔽
        void_sup_pay = s.cash("pay", 44, supplier, fund="现金", note="作废进货秘密款")
        s.post(f"/cash/{void_sup_pay}/void")
        mgr = s.staff("manager")
        self.refused(403, "成本和利润", self.export_raw, mgr, "/export/cash", type="pay")
        self.refused(403, "成本和利润", self.export_raw, mgr, "/export/cash", type="pay_back")
        self.refused(403, "成本和利润", self.export_raw, mgr, "/export/cash", type="pre_out")
        self.refused(403, "成本和利润", self.export_raw, mgr, "/export/cash", type="receive,pay")

        _, _, mgr_cash_rows = self.assert_xlsx(self.export_raw(mgr, "/export/cash"), "收付款和收支")
        mgr_cash_text = str(mgr_cash_rows)
        self.assertNotIn("秘密供应商", mgr_cash_text)
        self.assertNotIn("进货秘密款", mgr_cash_text)
        self.assertNotIn("付款单", mgr_cash_text)
        # 传供应商 ID 筛选也查不到任何记录，且说明栏不泄露供应商名称
        _, _, mgr_sup_probe = self.assert_xlsx(self.export_raw(mgr, "/export/cash", party=supplier), "收付款和收支")
        self.assertEqual(len(mgr_sup_probe), 2)
        self.assertNotIn("秘密供应商", str(mgr_sup_probe))

        _, _, mgr_move_rows = self.assert_xlsx(self.export_raw(mgr, "/export/fund-moves"), "资金流水")
        mgr_move_text = str(mgr_move_rows)
        self.assertNotIn("秘密供应商", mgr_move_text)
        self.assertNotIn("进货秘密款", mgr_move_text)
        self.assertNotIn("作废进货秘密款", mgr_move_text)
        _, _, mgr_move_detail, _ = split_moves_sheet(mgr_move_rows)
        pay_move = next(r for r in mgr_move_detail if r[3] == "付款单" and money_cell(r[9]) == D("-123"))
        self.assertEqual(money_cell(pay_move[9]), D("-123"))
        # 供应商付款及作废冲回的单号、时间、往来单位、备注均为空，不能倒推进货单与进价
        self.assertEqual((pay_move[1], pay_move[6], pay_move[7], pay_move[8]), (None, None, None, None))
        void_pay_move = next(r for r in mgr_move_detail if r[3] == "作废付款单")
        self.assertEqual((void_pay_move[1], void_pay_move[6], void_pay_move[7], void_pay_move[8]), (None, None, None, None))

        _, _, mgr_fund_rows = self.assert_xlsx(self.export_raw(mgr, "/export/funds"), "资金账户")
        self.assertEqual(mgr_fund_rows[1], ["账户名称", "默认账户", "状态", "当前余额", "备注"])
        s.put(f"/members/{mgr.account}", {"name": "manager", "role": "manager", "active": False})

        # 4. 仅本人 + cash.view：只看到自己和有权客户记录，绝不输出账户余额列，不能由余额反推他人流水与企业余额
        own_staff = s.staff("sales", perms=["sale.view", "sale.edit", "cash.view", "cash.edit"], own_only=True, see_cost=False)
        own_cust = s.party("customer", "本人专属客户", salesman=own_staff.account)
        own_cash_id = s.cash("receive", 35, own_cust, fund="现金", who=own_staff, note="本人收款")
        pub_cash_id = s.cash("receive", 22, pub_cust, fund="现金", note="公共客户收款")
        # 在两笔本人流水之间再穿插一笔老板供应商付款，确保无法通过前后余额差倒推
        s.cash("pay", 77, supplier, fund="现金", note="中间隐藏付款")
        own_cash_id2 = s.cash("receive", 15, own_cust, fund="现金", who=own_staff, note="本人第二笔")

        _, _, own_cash_rows = self.assert_xlsx(self.export_raw(own_staff, "/export/cash"), "收付款和收支")
        own_cash_text = str(own_cash_rows)
        _, _, own_cash_detail, _, own_cash_totals = split_cash_sheet(own_cash_rows)
        self.assertEqual(len(own_cash_detail), 3)
        self.assertEqual(money_cell(own_cash_totals["收款/收入合计"][7]), D("72"))
        for hidden in ("秘密供应商", "老板专属客户", "公司房租", "进货秘密款", "中间隐藏付款", "456", "89", "123", "77"):
            self.assertNotIn(hidden, own_cash_text)
        # 传老板专属客户 ID 筛选也查不到且不泄露客户名
        _, _, own_probe = self.assert_xlsx(self.export_raw(own_staff, "/export/cash", party=boss_cust), "收付款和收支")
        self.assertEqual(len(own_probe), 2)
        self.assertNotIn("老板专属客户", str(own_probe))

        own_moves_api = own_staff.get("/funds/moves", size=500)
        self.assertTrue(own_moves_api["rows"])
        self.assertNotIn("funds", own_staff.get("/home"))
        self.assertIn("funds", s.get("/home"))
        self.assertTrue(all("after" not in m for m in own_moves_api["rows"]))
        self.assertTrue(all("balance" not in f for f in own_staff.get("/funds")["rows"]))
        self.assertTrue(all("balance" in f for f in s.get("/funds")["rows"]))
        _, _, own_move_rows = self.assert_xlsx(self.export_raw(own_staff, "/export/fund-moves"), "资金流水")
        own_move_note, own_move_head, own_move_detail, own_move_totals = split_moves_sheet(own_move_rows)
        self.assertNotIn("余额", own_move_head)  # 非全数据范围绝不输出余额列
        self.assertIn("仅本人范围", own_move_note)
        self.assertEqual(len(own_move_detail), own_moves_api["count"])
        self.assertEqual(money_cell(own_move_totals["收入合计"][9]), D(own_moves_api["income"]))
        self.assertEqual(money_cell(own_move_totals["支出合计"][9]), -D(own_moves_api["outgo"]) if D(own_moves_api["outgo"]) else D(0))
        # 本人及公共客户的三笔收款都在，且所有供应商流水仍严格遮蔽单号/时间/供应商/备注
        self.assertEqual(sum(1 for r in own_move_detail if r[3] == "收款单"), 3)
        for r in own_move_detail:
            if "付款单" in r[3]:
                self.assertEqual((r[1], r[6], r[7], r[8]), (None, None, None, None))
        own_move_text = str(own_move_rows)
        for hidden in ("秘密供应商", "进货秘密款", "作废进货秘密款", "中间隐藏付款", "老板专属客户", "公司房租", "5000", "456", "89", "金库"):
            self.assertNotIn(hidden, own_move_text)

        _, _, own_fund_rows = self.assert_xlsx(self.export_raw(own_staff, "/export/funds"), "资金账户")
        self.assertNotIn("当前余额", own_fund_rows[1])
        self.assertNotIn("余额合计", own_fund_rows[0][0])
        self.assertNotIn("5000", str(own_fund_rows))

        # 5. 停用后全部被拒绝
        s.put(f"/members/{own_staff.account}", {"name": "sales", "role": "sales", "active": False})
        for path in ("/export/cash", "/export/fund-moves", "/export/funds"):
            self.refused(403, "已停用", self.export_raw, own_staff, path)

        # 5b. 仅本人但有看成本权限：同样属于非全数据范围，仍不得输出账户余额
        own_cost_staff = s.staff("sales", perms=["cash.view"], own_only=True, see_cost=True)
        _, _, own_cost_moves = self.assert_xlsx(self.export_raw(own_cost_staff, "/export/fund-moves"), "资金流水")
        self.assertNotIn("余额", own_cost_moves[1])
        _, _, own_cost_funds = self.assert_xlsx(self.export_raw(own_cost_staff, "/export/funds"), "资金账户")
        self.assertNotIn("当前余额", own_cost_funds[1])
        self.assertNotIn("5000", str(own_cost_funds))
        s.put(f"/members/{own_cost_staff.account}", {"name": "sales", "role": "sales", "active": False})

        # 6. 财务与管理员均可全量导出，且导出不产生任何记账变动
        before_funds = s.get("/funds")["rows"]
        before_moves_count = s.get("/funds/moves")["count"]
        for role in ("finance", "admin"):
            who = s.staff(role)
            self.assert_xlsx(self.export_raw(who, "/export/cash"), "收付款和收支")
            _, _, fm = self.assert_xlsx(self.export_raw(who, "/export/fund-moves"), "资金流水")
            self.assertIn("余额", fm[1])
            _, _, ff = self.assert_xlsx(self.export_raw(who, "/export/funds"), "资金账户")
            self.assertIn("当前余额", ff[1])
            s.put(f"/members/{who.account}", {"name": role, "role": role, "active": False})
        self.assertEqual(s.get("/funds")["rows"], before_funds)
        self.assertEqual(s.get("/funds/moves")["count"], before_moves_count)

        self.assertTrue(all((own_cash_id, pub_cash_id, own_cash_id2)))
        check(self, s.id)

    def test_cross_company_isolation_and_concurrent_exports(self):
        """跨企业隔离：别家账户/往来/项目编号查不出数据，并发导出与多企业切换互不串数。"""
        a, b = Shop("甲贸易公司"), Shop("乙制造公司")
        ca, va = a.party("customer", "甲客户"), a.party("supplier", "甲供应商")
        cb, vb = b.party("customer", "乙客户"), b.party("supplier", "乙供应商")
        item_a = a.post("/cash-items", {"kind": "expense", "name": "甲专属费用"})["id"]
        item_b = b.post("/cash-items", {"kind": "expense", "name": "乙专属费用"})["id"]
        fund_a = a.post("/funds", {"name": "甲金库", "opening": "1111"})["id"]
        fund_b = b.post("/funds", {"name": "乙金库", "opening": "2222"})["id"]

        a.cash("receive", 101, ca, fund="现金", note="甲收款备注")
        a.cash("pay", 41, va, fund="银行卡", note="甲付款备注")
        a.cash("expense", 11, item=item_a, fund="现金", note="甲支出备注")

        b.cash("receive", 202, cb, fund="现金", note="乙收款备注")
        b.cash("pay", 52, vb, fund="银行卡", note="乙付款备注")
        b.cash("expense", 22, item=item_b, fund="现金", note="乙支出备注")

        # 拿甲公司的 ID 去查乙公司导出 -> 空结果且无任何甲公司信息
        for path, params in (
            ("/export/cash", {"party": ca}),
            ("/export/cash", {"item": item_a}),
            ("/export/cash", {"fund": fund_a}),
            ("/export/fund-moves", {"fund": fund_a}),
        ):
            _, _, rows = self.assert_xlsx(self.export_raw(b, path, **params), "收付款和收支" if "cash" in path else "资金流水")
            text = str(rows)
            self.assertNotIn("甲", text)
            self.assertEqual(len(rows), 2)

        # 并发导出三类工作簿
        jobs = [
            (a, "/export/cash", "甲", "乙"),
            (b, "/export/cash", "乙", "甲"),
            (a, "/export/fund-moves", "甲", "乙"),
            (b, "/export/fund-moves", "乙", "甲"),
            (a, "/export/funds", "甲", "乙"),
            (b, "/export/funds", "乙", "甲"),
        ]
        with ThreadPoolExecutor(6) as pool:
            res = list(pool.map(lambda j: (j, self.export_raw(j[0], j[1]).content), jobs))
        for (_, path, own_tag, other_tag), raw in res:
            _, _, rows = read_book(raw)
            text = str(rows)
            self.assertIn(own_tag, text, path)
            self.assertNotIn(other_tag, text, path)

        # 同一财务在两家企业任职：切到哪家只导哪家
        fin = a.staff("finance")
        code = b.post("/members", {"phone": fin.phone, "name": "兼职财务", "role": "finance"})["code"]
        fin.post("/join", {"company": b.id, "code": code, "password": "onlyme123"})
        fin = Client().login(fin.phone, "onlyme123")
        for target, own_tag, other_tag, want_bal in ((a, "甲", "乙", D("1160")), (b, "乙", "甲", D("2350"))):
            fin.post("/choose", {"company": target.id})
            for path in ("/export/cash", "/export/fund-moves", "/export/funds"):
                _, _, rows = read_book(self.export_raw(fin, path).content)
                text = str(rows)
                self.assertIn(own_tag, text)
                self.assertNotIn(other_tag, text)
                if path == "/export/funds":
                    self.assertEqual(money_cell(rows[-1][3]), want_bal)

        self.assertTrue(fund_b)
        check(self, a.id)
        check(self, b.id)


if __name__ == "__main__":
    unittest.main()
