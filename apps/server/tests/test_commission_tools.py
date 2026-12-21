"""员工与业务员提成：基本单位销量/退货量/净销量与 Excel 导出验收测试。"""
import datetime as dt
import io
import math
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from urllib.parse import quote

from openpyxl import load_workbook

from .support import Client, D, Fail, Shop, check, rows


def shift(day_iso: str, delta: int) -> str:
    return (dt.date.fromisoformat(day_iso) + dt.timedelta(days=delta)).isoformat()


def read_book(raw: bytes):
    wb = load_workbook(io.BytesIO(raw))
    ws = wb.active
    data = [list(r) for r in ws.iter_rows(values_only=True)]
    return wb, ws, data


def num_cell(val) -> D:
    assert isinstance(val, (int, float)) and not isinstance(val, bool), f"期望数值单元格，实际为 {val!r}"
    if isinstance(val, float):
        assert not (val == 0.0 and math.copysign(1.0, val) < 0), f"发现 -0.0: {val!r}"
    return D(str(val))


def parse_rows(data: list[list]):
    """拆分导出工作簿：首行说明、表头、数据行与末行合计。"""
    note = data[0][0]
    head = data[1]
    body = [dict(zip(head, r)) for r in data[2:-1]]
    total = dict(zip(head, data[-1]))
    return note, head, body, total


class CommissionTools(unittest.TestCase):
    def refused(self, status, words, fn, *a, **k):
        with self.assertRaises(Fail) as e:
            fn(*a, **k)
        self.assertEqual(e.exception.status, status, e.exception)
        if words:
            self.assertIn(words, e.exception.body["error"])
        return e.exception

    def export_raw(self, client: Client, **params):
        r = client.http.get("/export/commission", params={k: v for k, v in params.items() if v is not None})
        if r.status_code >= 400:
            raise Fail(r)
        return r

    def test_quantity_base_unit_return_attribution_multi_wh_and_excludes(self):
        """基本单位销量/退货量/净销量：多单位换算、原单归属冲回、跨期退货、多人多仓，排除订单/草稿/作废。"""
        s = Shop("提成销量核对")
        wh2 = s.warehouse("二仓")
        p_bottle = s.product(
            "矿泉水",
            unit="瓶",
            buy_price="2",
            trade_price="5",
            units=[{"name": "箱", "factor": "12", "buy_price": "24", "trade_price": "60"}],
        )
        p_bulk = s.product("散装茶叶", unit="斤", buy_price="20", trade_price="50")
        p_gift = s.product("试饮杯", unit="个", buy_price="1", trade_price="3")
        c, v = s.party("customer", "顺发商行"), s.party("supplier", "总代理")

        alice = s.staff(
            "sales",
            name="小王",
            perms=["report.view", "sale.view", "sale.edit", "sale.approve", "price.edit", "stock.view", "customer.edit"],
            see_cost=True,
            own_only=False,
        )
        bob = s.staff(
            "sales",
            name="小李",
            perms=["report.view", "sale.view", "sale.edit", "sale.approve", "price.edit", "stock.view", "customer.edit"],
            see_cost=True,
            own_only=False,
        )

        d0 = shift(s.today, -20)
        d1 = shift(s.today, -10)
        d2 = s.today

        # 备货到两仓
        s.doc("purchase", [(p_bottle, 200, 2), (p_bulk, 50, 20), (p_gift, 50, 1)], party=v, warehouse=s.wh, date=d0)
        s.doc("purchase", [(p_bottle, 100, 2), (p_bulk, 30, 20)], party=v, warehouse=wh2, date=d0)

        # 提成方案：d1 默认净销 5%，d2 默认净销 10%；小王 d1 毛利 10%，d2 净销 8%
        s.post("/commission/plans", {"basis": "sales", "rate": "5", "effective_from": d1})
        s.post("/commission/plans", {"basis": "sales", "rate": "10", "effective_from": d2})
        s.post("/commission/plans", {"account": alice.account, "basis": "profit", "rate": "10", "effective_from": d1})
        s.post("/commission/plans", {"account": alice.account, "basis": "sales", "rate": "8", "effective_from": d2})

        # 单1 (d1, 主仓): 业务员=小王, 制单=小李
        # 2 箱(=24 瓶)@60 + 3 瓶@5 + 赠品 1 个 -> 基本单位总数 = 28，销售额 = 135，成本 = 27*2 + 1*1 = 55，毛利 = 80
        sale1 = s.doc(
            "sale",
            [
                {"product": p_bottle, "unit": "箱", "qty": "2", "price": "60"},
                {"product": p_bottle, "unit": "瓶", "qty": "3", "price": "5"},
                {"product": p_gift, "unit": "个", "qty": "1", "gift": True},
            ],
            who=bob,
            party=c,
            warehouse=s.wh,
            salesman=alice.account,
            date=d1,
        )

        # 单2 (d1, 二仓): 业务员=小李, 制单=小王 -> 1.5 斤@50 -> 基本单位=1.5，销售额=75，成本=30，毛利=45
        sale2 = s.doc(
            "sale",
            [{"product": p_bulk, "unit": "斤", "qty": "1.5", "price": "50"}],
            who=alice,
            party=c,
            warehouse=wh2,
            salesman=bob.account,
            date=d1,
        )

        # 单3 (d2 跨期, 退入二仓): 原单退货 src=sale1，故意由老板制单、业务员填小李
        # 退 1 箱(=12 瓶)@60 + 2 瓶@5 -> 基本单位退货量 = 14，退货额 = 70，冲回成本 = 28，毛利 = -42
        # 按原单归属：业务员口径归小王 + d1 方案(毛利10% => 提成 -4.20)；制单人口径归小李 + d1 默认方案(净销5% => 提成 -3.50)
        ret1 = s.doc(
            "sale_return",
            [
                {"product": p_bottle, "unit": "箱", "qty": "1", "price": "60", "src_line": 1},
                {"product": p_bottle, "unit": "瓶", "qty": "2", "price": "5", "src_line": 2},
            ],
            who=s,
            party=c,
            warehouse=wh2,
            salesman=bob.account,
            src=sale1,
            date=d2,
        )

        # 单4 (d2, 主仓): 小李无原单退货 0.5 斤@50 -> 基本单位退货量 = 0.5，退货额 = 25，d2 默认净销10% => 提成 -2.50
        ret2 = s.doc(
            "sale_return",
            [{"product": p_bulk, "unit": "斤", "qty": "0.5", "price": "50"}],
            who=bob,
            party=c,
            warehouse=s.wh,
            salesman=bob.account,
            date=d2,
        )

        # 必须排除的单据：销售订单、销售草稿、退货草稿、已作废销售单
        s.doc("sale_order", [(p_bottle, 50, 5)], party=c, salesman=alice.account, date=d1)
        s.doc("sale", [(p_bottle, 20, 5)], party=c, salesman=alice.account, date=d1, approve=False)
        s.doc("sale_return", [(p_bottle, 5, 5)], party=c, salesman=alice.account, date=d2, approve=False)
        voided = s.doc("sale", [(p_bottle, 30, 5)], party=c, salesman=alice.account, date=d1)
        s.act(voided, "void")

        # 1) 全期间 d1..d2 按业务员汇总
        sum_sales = s.get("/reports/commission", since=d1, until=d2, by="salesman", view="summary")
        self.assertEqual((D(sum_sales["sale_qty"]), D(sum_sales["return_qty"]), D(sum_sales["net_qty"])), (D("29.5"), D("14.5"), D("15")))
        self.assertEqual((D(sum_sales["sale_amount"]), D(sum_sales["return_amount"]), D(sum_sales["net_sales"])), (D("210"), D("95"), D("115")))
        by_acc = {r["account"]: r for r in sum_sales["rows"]}
        self.assertEqual(set(by_acc), {alice.account, bob.account})
        # 小王：sale1(+28) + ret1(-14) -> 销 28, 退 14, 净 14；金额 135-70=65；提成 8.00 - 4.20 = 3.80
        self.assertEqual((D(by_acc[alice.account]["sale_qty"]), D(by_acc[alice.account]["return_qty"]), D(by_acc[alice.account]["net_qty"])), (D("28"), D("14"), D("14")))
        self.assertEqual((D(by_acc[alice.account]["net_sales"]), D(by_acc[alice.account]["commission"])), (D("65"), D("3.8")))
        # 小李：sale2(+1.5) + ret2(-0.5) -> 销 1.5, 退 0.5, 净 1；金额 75-25=50；提成 3.75 - 2.50 = 1.25
        self.assertEqual((D(by_acc[bob.account]["sale_qty"]), D(by_acc[bob.account]["return_qty"]), D(by_acc[bob.account]["net_qty"])), (D("1.5"), D("0.5"), D("1")))
        self.assertEqual((D(by_acc[bob.account]["net_sales"]), D(by_acc[bob.account]["commission"])), (D("50"), D("1.25")))

        # 2) 全期间 d1..d2 按业务员明细：每单都有 sale_qty / return_qty / net_qty
        det_sales = s.get("/reports/commission", since=d1, until=d2, by="salesman", view="detail")
        self.assertEqual((D(det_sales["sale_qty"]), D(det_sales["return_qty"]), D(det_sales["net_qty"])), (D("29.5"), D("14.5"), D("15")))
        det_map = {r["id"]: r for r in det_sales["rows"]}
        self.assertEqual(set(det_map), {sale1, sale2, ret1, ret2})
        self.assertEqual((D(det_map[sale1]["sale_qty"]), D(det_map[sale1]["return_qty"]), D(det_map[sale1]["net_qty"])), (D("28"), D("0"), D("28")))
        self.assertEqual((D(det_map[sale2]["sale_qty"]), D(det_map[sale2]["return_qty"]), D(det_map[sale2]["net_qty"])), (D("1.5"), D("0"), D("1.5")))
        self.assertEqual((D(det_map[ret1]["sale_qty"]), D(det_map[ret1]["return_qty"]), D(det_map[ret1]["net_qty"])), (D("0"), D("14"), D("-14")))
        self.assertEqual(det_map[ret1]["account"], alice.account)
        self.assertEqual((D(det_map[ret2]["sale_qty"]), D(det_map[ret2]["return_qty"]), D(det_map[ret2]["net_qty"])), (D("0"), D("0.5"), D("-0.5")))

        # 3) 跨期仅查退货日 d2..d2（按业务员）：ret1 仍归小王且按原单 d1 毛利10% 冲回，净销量为负
        d2_only = s.get("/reports/commission", since=d2, until=d2, by="salesman", view="summary")
        self.assertEqual((D(d2_only["sale_qty"]), D(d2_only["return_qty"]), D(d2_only["net_qty"])), (D("0"), D("14.5"), D("-14.5")))
        d2_acc = {r["account"]: r for r in d2_only["rows"]}
        self.assertEqual((D(d2_acc[alice.account]["sale_qty"]), D(d2_acc[alice.account]["return_qty"]), D(d2_acc[alice.account]["net_qty"])), (D("0"), D("14"), D("-14")))
        self.assertEqual(D(d2_acc[alice.account]["commission"]), D("-4.2"))
        self.assertEqual((D(d2_acc[bob.account]["sale_qty"]), D(d2_acc[bob.account]["return_qty"]), D(d2_acc[bob.account]["net_qty"])), (D("0"), D("0.5"), D("-0.5")))

        # 4) 按制单人汇总与跨期：ret1 归属原制单人小李（不是老板）
        sum_maker = s.get("/reports/commission", since=d1, until=d2, by="maker", view="summary")
        maker_acc = {r["account"]: r for r in sum_maker["rows"]}
        self.assertEqual(set(maker_acc), {alice.account, bob.account})
        # 小李制单：sale1(+28, +6.75) + ret1(-14, -3.50) + ret2(-0.5, -2.50) -> 销 28, 退 14.5, 净 13.5，提成 0.75
        self.assertEqual((D(maker_acc[bob.account]["sale_qty"]), D(maker_acc[bob.account]["return_qty"]), D(maker_acc[bob.account]["net_qty"])), (D("28"), D("14.5"), D("13.5")))
        self.assertEqual(D(maker_acc[bob.account]["commission"]), D("0.75"))
        # 小王制单：sale2(+1.5, d1毛利10% => 4.50)
        self.assertEqual((D(maker_acc[alice.account]["sale_qty"]), D(maker_acc[alice.account]["return_qty"]), D(maker_acc[alice.account]["net_qty"])), (D("1.5"), D("0"), D("1.5")))
        self.assertEqual(D(maker_acc[alice.account]["commission"]), D("4.5"))

        # 5) 按实际仓库过滤：主仓(sale1 + ret2)，二仓(sale2 + ret1)
        wh1_rep = s.get("/reports/commission", since=d1, until=d2, by="salesman", warehouse=s.wh)
        self.assertEqual((D(wh1_rep["sale_qty"]), D(wh1_rep["return_qty"]), D(wh1_rep["net_qty"])), (D("28"), D("0.5"), D("27.5")))
        wh2_rep = s.get("/reports/commission", since=d1, until=d2, by="salesman", warehouse=wh2)
        self.assertEqual((D(wh2_rep["sale_qty"]), D(wh2_rep["return_qty"]), D(wh2_rep["net_qty"])), (D("1.5"), D("14"), D("-12.5")))
        wh2_acc = {r["account"]: r for r in wh2_rep["rows"]}
        self.assertEqual(D(wh2_acc[alice.account]["net_qty"]), D("-14"))
        self.assertEqual(D(wh2_acc[bob.account]["net_qty"]), D("1.5"))

        # 6) 按净销量排序
        by_qty_sum = s.get("/reports/commission", since=d1, until=d2, by="salesman", sort="net_qty")
        self.assertEqual([r["account"] for r in by_qty_sum["rows"]], [alice.account, bob.account])
        by_qty_wh2 = s.get("/reports/commission", since=d1, until=d2, by="salesman", warehouse=wh2, sort="net_qty")
        self.assertEqual([r["account"] for r in by_qty_wh2["rows"]], [bob.account, alice.account])

        check(self, s.id)

    def test_export_contract_summary_detail_filters_sorting_and_limit(self):
        """GET /export/commission 声明、汇总与明细工作簿、两种人员口径、筛选排序、公式防注入、空期及超限拒绝。"""
        from erp.main import app

        op = app.openapi()["paths"]["/api/export/commission"]["get"]
        content = op["responses"]["200"]["content"]
        self.assertEqual(list(content), ["application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"])
        self.assertEqual(next(iter(content.values()))["schema"]["format"], "binary")

        s = Shop("提成导出测试")
        s.put("/settings", {"print_title": "盛达商贸"})
        wh2 = s.warehouse("=2*3分仓")
        p = s.product("汽水", unit="瓶", buy_price="3", trade_price="10", units=[{"name": "箱", "factor": "10", "buy_price": "30", "trade_price": "100"}])
        c = s.party("customer", "=1+1超市")
        v = s.party("supplier", "总供货")
        alice = s.staff("sales", name="=SUM(A1)小王", perms=["report.view", "sale.view", "sale.edit", "sale.approve", "price.edit", "stock.view", "customer.edit"], see_cost=True, own_only=False)
        bob = s.staff("sales", name="小李", perms=["report.view", "sale.view", "sale.edit", "sale.approve", "price.edit", "stock.view", "customer.edit"], see_cost=True, own_only=False)

        d0 = shift(s.today, -15)
        d1 = shift(s.today, -5)
        d2 = s.today
        s.doc("purchase", [(p, 200, 3)], party=v, warehouse=s.wh, date=d0)
        s.doc("purchase", [(p, 200, 3)], party=v, warehouse=wh2, date=d0)

        s.post("/commission/plans", {"basis": "sales", "rate": "5", "effective_from": d1})
        s.post("/commission/plans", {"account": bob.account, "basis": "profit", "rate": "20", "effective_from": d1})

        # sale1 (d1, 主仓): 小王卖 2箱(=20瓶)@100 -> 净销 200, 成本 60, 毛利 140, 提成 10.00
        sale1 = s.doc("sale", [{"product": p, "unit": "箱", "qty": "2", "price": "100"}], who=bob, party=c, warehouse=s.wh, salesman=alice.account, date=d1)
        # sale2 (d1, 二仓): 小李卖 1箱(=10瓶)@100 -> 净销 100, 成本 30, 毛利 70, 提成 14.00
        sale2 = s.doc("sale", [{"product": p, "unit": "箱", "qty": "1", "price": "100"}], who=alice, party=c, warehouse=wh2, salesman=bob.account, date=d1)
        # ret1 (d2, 跨期退回二仓): 原单 sale1，由老板制单、业务员填小李，退 5 瓶@10 -> 净销 -50, 成本 -15, 毛利 -35, 提成 -2.50（归原业务员小王 / 原制单人小李）
        ret1 = s.doc("sale_return", [{"product": p, "unit": "瓶", "qty": "5", "price": "10", "src_line": 1}], who=s, party=c, warehouse=wh2, salesman=bob.account, src=sale1, date=d2)
        # sale3 (d2, 主仓): 小王卖 1 瓶@10 -> 净销 10, 成本 3, 毛利 7, 提成 0.50
        sale3 = s.doc("sale", [{"product": p, "unit": "瓶", "qty": "1", "price": "10"}], who=alice, party=c, warehouse=s.wh, salesman=alice.account, date=d2)

        # 1) 按业务员汇总 + 默认按提成排序：小李(14.00) 在 小王(8.00) 前面
        rep_s = s.get("/reports/commission", since=d1, until=d2, by="salesman", view="summary", sort="commission")
        resp_s = self.export_raw(s, since=d1, until=d2, by="salesman", view="summary", sort="commission")
        self.assertEqual(resp_s.headers["content-type"], "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        self.assertIn(f"filename*=UTF-8''{quote('员工提成汇总')}.xlsx", resp_s.headers["content-disposition"])

        _, ws_s, data_s = read_book(resp_s.content)
        note_s, head_s, body_s, total_s = parse_rows(data_s)
        self.assertIn("盛达商贸", note_s)
        self.assertIn(f"{d1} 至 {d2}", note_s)
        self.assertIn("按销售业务员", note_s)
        self.assertEqual(
            head_s,
            ["销售业务员", "单据数", "销售单", "退货单", "销售量", "退货量", "净销量", "销售额", "退货额", "净销售额", "销售成本", "毛利", "应计提成", "未设方案单数"],
        )
        self.assertEqual([r["销售业务员"] for r in body_s], [r["name"] for r in rep_s["rows"]])
        self.assertEqual([r["销售业务员"] for r in body_s], ["小李", "=SUM(A1)小王"])
        for got, want in zip(body_s, rep_s["rows"]):
            self.assertEqual(got["单据数"], want["docs"])
            self.assertEqual(got["销售单"], want["sale_docs"])
            self.assertEqual(got["退货单"], want["return_docs"])
            self.assertEqual(num_cell(got["销售量"]), D(want["sale_qty"]))
            self.assertEqual(num_cell(got["退货量"]), D(want["return_qty"]))
            self.assertEqual(num_cell(got["净销量"]), D(want["net_qty"]))
            self.assertEqual(num_cell(got["销售额"]), D(want["sale_amount"]))
            self.assertEqual(num_cell(got["退货额"]), D(want["return_amount"]))
            self.assertEqual(num_cell(got["净销售额"]), D(want["net_sales"]))
            self.assertEqual(num_cell(got["销售成本"]), D(want["cost"]))
            self.assertEqual(num_cell(got["毛利"]), D(want["profit"]))
            self.assertEqual(num_cell(got["应计提成"]), D(want["commission"]))
            self.assertEqual(got["未设方案单数"], want["unconfigured_docs"])

        self.assertEqual(total_s["销售业务员"], "合计")
        self.assertEqual(total_s["单据数"], rep_s["docs"])
        self.assertEqual(num_cell(total_s["销售量"]), D(rep_s["sale_qty"]))
        self.assertEqual(num_cell(total_s["退货量"]), D(rep_s["return_qty"]))
        self.assertEqual(num_cell(total_s["净销量"]), D(rep_s["net_qty"]))
        self.assertEqual(num_cell(total_s["净销售额"]), D(rep_s["net_sales"]))
        self.assertEqual(num_cell(total_s["销售成本"]), D(rep_s["cost"]))
        self.assertEqual(num_cell(total_s["毛利"]), D(rep_s["profit"]))
        self.assertEqual(num_cell(total_s["应计提成"]), D(rep_s["commission"]))

        # 公式字符保护：员工名 =SUM(A1)小王 必须是纯文本单元格
        formula_staff = next(c for r in ws_s.iter_rows() for c in r if c.value == "=SUM(A1)小王")
        self.assertEqual(formula_staff.data_type, "s")

        # 2) 按净销量排序：小王(净销量 16) 排在 小李(净销量 10) 前面
        resp_qty = self.export_raw(s, since=d1, until=d2, by="salesman", view="summary", sort="net_qty")
        _, _, body_qty, _ = parse_rows(read_book(resp_qty.content)[2])
        self.assertEqual([r["销售业务员"] for r in body_qty], ["=SUM(A1)小王", "小李"])

        # 3) 按制单人汇总导出
        rep_m = s.get("/reports/commission", since=d1, until=d2, by="maker", view="summary", sort="net_sales")
        resp_m = self.export_raw(s, since=d1, until=d2, by="maker", view="summary", sort="net_sales")
        note_m, head_m, body_m, total_m = parse_rows(read_book(resp_m.content)[2])
        self.assertIn("按制单人", note_m)
        self.assertEqual(head_m[0], "制单人")
        self.assertEqual([r["制单人"] for r in body_m], [r["name"] for r in rep_m["rows"]])
        self.assertEqual(num_cell(total_m["净销量"]), D(rep_m["net_qty"]))
        self.assertEqual(num_cell(total_m["应计提成"]), D(rep_m["commission"]))

        # 4) 按业务员明细导出（跨期与原单字段、公式客户/仓库文本化、单号文本化）
        rep_d = s.get("/reports/commission", since=d1, until=d2, by="salesman", view="detail", sort="date")
        resp_d = self.export_raw(s, since=d1, until=d2, by="salesman", view="detail", sort="date")
        self.assertIn(f"filename*=UTF-8''{quote('员工提成明细')}.xlsx", resp_d.headers["content-disposition"])
        _, ws_d, data_d = read_book(resp_d.content)
        note_d, head_d, body_d, total_d = parse_rows(data_d)
        self.assertIn("按销售业务员", note_d)
        self.assertEqual(
            head_d,
            ["单号", "类型", "日期", "原单号", "原单日期", "客户", "仓库", "业绩业务员", "适用方案", "方案日期", "销售量", "退货量", "净销量", "净销售额", "销售成本", "毛利", "应计提成"],
        )
        self.assertEqual([r["单号"] for r in body_d], [r["no"] for r in rep_d["rows"]])
        for got, want in zip(body_d, rep_d["rows"]):
            self.assertEqual(got["类型"], want["type_name"])
            self.assertEqual(got["日期"], want["date"])
            self.assertEqual(got["原单号"] or "", want["src_no"] or "")
            self.assertEqual(got["原单日期"] or "", want["src_date"] or "")
            self.assertEqual(got["业绩业务员"], want["account_name"])
            self.assertEqual(got["方案日期"], want["plan_date"])
            self.assertEqual(num_cell(got["销售量"]), D(want["sale_qty"]))
            self.assertEqual(num_cell(got["退货量"]), D(want["return_qty"]))
            self.assertEqual(num_cell(got["净销量"]), D(want["net_qty"]))
            self.assertEqual(num_cell(got["净销售额"]), D(want["net_sales"]))
            self.assertEqual(num_cell(got["销售成本"]), D(want["cost"]))
            self.assertEqual(num_cell(got["毛利"]), D(want["profit"]))
            self.assertEqual(num_cell(got["应计提成"]), D(want["commission"]))

        # 明细工作簿合计行与报表总计一致
        self.assertEqual(total_d["单号"], "合计")
        self.assertEqual(num_cell(total_d["销售量"]), D(rep_d["sale_qty"]))
        self.assertEqual(num_cell(total_d["退货量"]), D(rep_d["return_qty"]))
        self.assertEqual(num_cell(total_d["净销量"]), D(rep_d["net_qty"]))
        self.assertEqual(num_cell(total_d["净销售额"]), D(rep_d["net_sales"]))
        self.assertEqual(num_cell(total_d["应计提成"]), D(rep_d["commission"]))

        # 客户 =1+1超市、仓库 =2*3分仓 都必须按文字写入
        for text in ("=1+1超市", "=2*3分仓", "=SUM(A1)小王"):
            cell = next(c for r in ws_d.iter_rows() for c in r if c.value == text)
            self.assertEqual(cell.data_type, "s")

        # 5) 筛选条件：仓库 + 员工 + 搜索词 + 跨期退货单日（制单人口径明细）
        resp_wh2 = self.export_raw(s, since=d1, until=d2, by="salesman", view="detail", warehouse=wh2)
        _, _, body_wh2, total_wh2 = parse_rows(read_book(resp_wh2.content)[2])
        self.assertEqual(len(body_wh2), 2)  # sale2 & ret1
        self.assertEqual(num_cell(total_wh2["销售量"]), D("10"))
        self.assertEqual(num_cell(total_wh2["退货量"]), D("5"))
        self.assertEqual(num_cell(total_wh2["净销量"]), D("5"))

        ret1_no = s.get(f"/docs/{ret1}")["no"]
        sale1_no = s.get(f"/docs/{sale1}")["no"]
        resp_d2_m = self.export_raw(s, since=d2, until=d2, by="maker", view="detail", q=ret1_no)
        _, head_dm, body_dm, total_dm = parse_rows(read_book(resp_d2_m.content)[2])
        self.assertEqual(head_dm[7], "原制单人")
        self.assertEqual(len(body_dm), 1)
        self.assertEqual(body_dm[0]["单号"], ret1_no)
        self.assertEqual(body_dm[0]["原单号"], sale1_no)
        self.assertEqual(body_dm[0]["原单日期"], d1)
        self.assertEqual(body_dm[0]["方案日期"], d1)
        self.assertEqual(body_dm[0]["原制单人"], "小李")
        self.assertEqual(num_cell(body_dm[0]["净销量"]), D("-5"))
        self.assertEqual(num_cell(total_dm["应计提成"]), D("-7"))  # 小李 d1 毛利20%: -35 * 20% = -7

        # 6) 跨页拉全（不因 page size 截断）+ 超出最大导出行数拒绝 413
        with patch("erp.commission.EXPORT_PAGE_SIZE", 2):
            resp_paged = self.export_raw(s, since=d1, until=d2, by="salesman", view="detail")
            _, _, body_paged, _ = parse_rows(read_book(resp_paged.content)[2])
            self.assertEqual(len(body_paged), 4)
        with patch("erp.commission.EXPORT_LIMIT", 3):
            self.refused(413, "一次最多导出", self.export_raw, s, since=d1, until=d2, by="salesman", view="detail")

        # 7) 空期间导出仍返回合法工作簿且合计为 0
        resp_empty = self.export_raw(s, since="2020-01-01", until="2020-01-31", by="salesman", view="summary")
        _, _, body_empty, total_empty = parse_rows(read_book(resp_empty.content)[2])
        self.assertEqual(body_empty, [])
        self.assertEqual(total_empty["单据数"], 0)
        self.assertEqual(num_cell(total_empty["净销量"]), D("0"))
        self.assertEqual(num_cell(total_empty["应计提成"]), D("0"))

        # 单号带前导零保护：确认单号单元格始终为文本类型
        no_cells = [ws_d.cell(row=i, column=1) for i in range(3, 3 + len(body_d))]
        self.assertTrue(all(c.data_type == "s" for c in no_cells))

        check(self, s.id)

    def test_export_permissions_cost_masking_scope_and_sort_privacy(self):
        """受限岗位不见毛利成本、不泄露毛利提成及排序、仅本人与限仓及空仓生效、越权与非法日期拒绝。"""
        s = Shop("提成导出权限测试")
        wh2 = s.warehouse("分仓")
        p_hi = s.product("高毛利货", unit="瓶", buy_price="1", trade_price="100")
        p_lo = s.product("低毛利货", unit="瓶", buy_price="90", trade_price="100")
        c, v = s.party("customer", "客户甲"), s.party("supplier", "供货商")

        d0 = shift(s.today, -15)
        d1 = shift(s.today, -5)
        d2 = s.today
        s.doc("purchase", [(p_hi, 50, 1), (p_lo, 50, 90)], party=v, warehouse=s.wh, date=d0)
        s.doc("purchase", [(p_hi, 50, 1)], party=v, warehouse=wh2, date=d0)

        alice = s.staff("sales", name="业务甲", perms=["report.view", "sale.view"], see_cost=False, own_only=True)
        bob = s.staff("sales", name="业务乙", perms=["report.view", "sale.view"], see_cost=False, own_only=False)
        carol = s.staff("sales", name="业务丙", perms=["report.view", "sale.view"], see_cost=False, own_only=False)

        # 默认方案净销 5%；业务乙、业务丙个人方案按毛利 50%
        s.post("/commission/plans", {"basis": "sales", "rate": "5", "effective_from": d1})
        s.post("/commission/plans", {"account": bob.account, "basis": "profit", "rate": "50", "effective_from": d1})
        s.post("/commission/plans", {"account": carol.account, "basis": "profit", "rate": "50", "effective_from": d1})

        # 主仓：甲卖 10@100 (净销1000, 净销5% -> 提成 50)
        # 主仓：乙卖高毛利 1@100 (净销100, 成本1, 毛利99, 提成 49.50)
        # 主仓：丙卖低毛利 2@100 (净销200, 成本180, 毛利20, 提成 10.00)
        # 分仓：甲卖 3@100 (净销300, 提成 15) + 跨期原单退货 1@100 (归属甲, 退入分仓, 提成 -5)
        s.doc("sale", [(p_hi, 10, 100)], party=c, warehouse=s.wh, salesman=alice.account, date=d1)
        s.doc("sale", [(p_hi, 1, 100)], party=c, warehouse=s.wh, salesman=bob.account, date=d1)
        s.doc("sale", [(p_lo, 2, 100)], party=c, warehouse=s.wh, salesman=carol.account, date=d1)
        sale_wh2 = s.doc("sale", [(p_hi, 3, 100)], party=c, warehouse=wh2, salesman=alice.account, date=d1)
        s.doc("sale_return", [{"product": p_hi, "qty": "1", "price": "100", "src_line": 1}], party=c, warehouse=wh2, salesman=bob.account, src=sale_wh2, date=d2)

        # 1) 未登录、缺权限、停用、非法日期全部拒绝
        self.refused(401, "请先登录", Client().get, "/export/commission", since=d1, until=d2)
        self.refused(422, "晚于", self.export_raw, s, since=d2, until=d1)
        self.refused(422, "没有填", self.export_raw, s, since=d1)

        no_report = s.staff("sales", perms=["sale.view"], see_cost=True, own_only=False)
        self.refused(403, "查看报表", self.export_raw, no_report, since=d1, until=d2)
        s.put(f"/members/{no_report.account}", {"name": "nr", "role": "sales", "active": False})
        no_sale = s.staff("sales", perms=["report.view"], see_cost=True, own_only=False)
        self.refused(403, "查看销售单", self.export_raw, no_sale, since=d1, until=d2)
        s.put(f"/members/{no_sale.account}", {"name": "ns", "role": "sales", "active": False})
        self.refused(403, "已停用", self.export_raw, no_report, since=d1, until=d2)

        # 2) 禁看成本（bob, own_only=False）：
        # - 不可按毛利排 (403)
        self.refused(403, "成本和利润", self.export_raw, bob, since=d1, until=d2, sort="profit")

        # - 汇总导出：表头无成本/毛利；甲可见提成 60；乙/丙与合计的提成必须屏蔽，不可泄露 49.5/10/99/180
        # - 且按提成排时，被屏蔽的丙(净销200)排在乙(净销100)前，而非按隐藏毛利提成(乙49.5 > 丙10)排！
        resp_b_sum = self.export_raw(bob, since=d1, until=d2, by="salesman", view="summary", sort="commission")
        _, _, data_b_sum = read_book(resp_b_sum.content)
        _, head_b, body_b, total_b = parse_rows(data_b_sum)
        self.assertNotIn("销售成本", head_b)
        self.assertNotIn("成本", head_b)
        self.assertNotIn("毛利", head_b)
        self.assertEqual([r["销售业务员"] for r in body_b], ["业务甲", "业务丙", "业务乙"])
        b_map = {r["销售业务员"]: r for r in body_b}
        self.assertEqual(num_cell(b_map["业务甲"]["净销量"]), D("12"))
        self.assertEqual(num_cell(b_map["业务甲"]["应计提成"]), D("60"))
        self.assertEqual(b_map["业务乙"]["应计提成"], "需成本权限")
        self.assertEqual(b_map["业务丙"]["应计提成"], "需成本权限")
        self.assertEqual(total_b["应计提成"], "需成本权限")
        self.assertEqual(num_cell(total_b["净销量"]), D("15"))
        # 绝不出现隐藏数值（49.5、99、180、119.5）
        flat_vals = [v for row in data_b_sum[2:] for v in row]
        for secret_num in (49.5, 99, 180, 119.5):
            self.assertNotIn(secret_num, flat_vals)

        # - 明细导出同样无成本/毛利列，毛利方案单据提成和合计均屏蔽
        resp_b_det = self.export_raw(bob, since=d1, until=d2, by="salesman", view="detail", sort="commission")
        _, _, data_b_det = read_book(resp_b_det.content)
        _, head_bd, body_bd, total_bd = parse_rows(data_b_det)
        self.assertNotIn("销售成本", head_bd)
        self.assertNotIn("毛利", head_bd)
        self.assertEqual(total_bd["应计提成"], "需成本权限")
        for r in body_bd:
            if r["业绩业务员"] in ("业务乙", "业务丙"):
                self.assertEqual(r["应计提成"], "需成本权限")
            else:
                num_cell(r["应计提成"])

        # 3) 仅本人（alice, own_only=True, see_cost=False）：
        # - 仅导出自己的行（含分仓跨期原单退货，即使退货单业务员填了乙），且仅用净销方案 -> 自己可见提成 60
        resp_a = self.export_raw(alice, since=d1, until=d2, by="salesman", view="summary")
        _, head_a, body_a, total_a = parse_rows(read_book(resp_a.content)[2])
        self.assertNotIn("销售成本", head_a)
        self.assertNotIn("毛利", head_a)
        self.assertEqual([r["销售业务员"] for r in body_a], ["业务甲"])
        self.assertEqual((num_cell(body_a[0]["销售量"]), num_cell(body_a[0]["退货量"]), num_cell(body_a[0]["净销量"])), (D("13"), D("1"), D("12")))
        self.assertEqual(num_cell(total_a["应计提成"]), D("60"))
        # 试图筛选别人 -> 0 行，不泄露对方姓名
        resp_a_other = self.export_raw(alice, since=d1, until=d2, account=bob.account)
        note_ao, _, body_ao, total_ao = parse_rows(read_book(resp_a_other.content)[2])
        self.assertEqual(body_ao, [])
        self.assertEqual(total_ao["单据数"], 0)
        self.assertNotIn("业务乙", note_ao)

        # 4) 限仓岗位（仅分仓）与空仓列表
        s.put(f"/members/{carol.account}", {"name": "业务丙", "role": "sales", "active": False})
        fin_wh2 = s.staff("finance", warehouses=[wh2])
        resp_wh2 = self.export_raw(fin_wh2, since=d1, until=d2, by="salesman", view="summary")
        _, _, body_f2, total_f2 = parse_rows(read_book(resp_wh2.content)[2])
        self.assertEqual([r["销售业务员"] for r in body_f2], ["业务甲"])
        self.assertEqual((num_cell(total_f2["销售量"]), num_cell(total_f2["退货量"]), num_cell(total_f2["净销量"])), (D("3"), D("1"), D("2")))
        self.assertEqual(num_cell(total_f2["应计提成"]), D("10"))
        # 指定未授权的主仓 -> 0 行且不泄露主仓名称
        resp_unauth_wh = self.export_raw(fin_wh2, since=d1, until=d2, warehouse=s.wh)
        note_uw, _, body_uw, total_uw = parse_rows(read_book(resp_unauth_wh.content)[2])
        self.assertEqual(body_uw, [])
        self.assertEqual(total_uw["单据数"], 0)
        self.assertNotIn("默认仓", note_uw)

        s.put(f"/members/{fin_wh2.account}", {"name": "f2", "role": "finance", "active": False})
        empty_wh = s.staff("sales", perms=["report.view", "sale.view"], see_cost=True, own_only=False)
        rows("UPDATE member SET warehouses = '{}' WHERE company = $1 AND account = $2", s.id, empty_wh.account)
        _, _, body_ew, total_ew = parse_rows(read_book(self.export_raw(empty_wh, since=d1, until=d2).content)[2])
        self.assertEqual(body_ew, [])
        self.assertEqual(total_ew["单据数"], 0)
        check(self, s.id)

    def test_export_cross_company_isolation_and_concurrency(self):
        """跨企业隔离：两家企业并发导出互不串数；同一员工切换企业也只导当前企业。"""
        a, b = Shop("甲提成商贸"), Shop("乙提成商贸")
        pa, ca, va = a.product("甲饮料", unit="瓶", buy_price="2", trade_price="10"), a.party("customer", "甲客户"), a.party("supplier", "甲供货")
        pb, cb, vb = b.product("乙零食", unit="包", buy_price="5", trade_price="20"), b.party("customer", "乙客户"), b.party("supplier", "乙供货")
        a.doc("purchase", [(pa, 50, 2)], party=va)
        b.doc("purchase", [(pb, 50, 5)], party=vb)

        staff_a = a.staff("sales", name="甲专属业务员")
        staff_b = b.staff("sales", name="乙专属业务员")
        a.post("/commission/plans", {"basis": "sales", "rate": "5", "effective_from": shift(a.today, -5)})
        b.post("/commission/plans", {"basis": "profit", "rate": "10", "effective_from": shift(b.today, -5)})
        a.doc("sale", [(pa, 6, 10)], party=ca, salesman=staff_a.account, date=a.today)
        b.doc("sale", [(pb, 4, 20)], party=cb, salesman=staff_b.account, date=b.today)

        with ThreadPoolExecutor(4) as pool:
            futs = [
                pool.submit(self.export_raw, who, since=who.today, until=who.today, view=view)
                for who, view in ((a, "summary"), (b, "summary"), (a, "detail"), (b, "detail"))
            ]
            raws = [f.result().content for f in futs]

        for raw, own_tag, other_tag, want_qty, want_comm in (
            (raws[0], "甲专属业务员", "乙专属业务员", D("6"), D("3")),
            (raws[1], "乙专属业务员", "甲专属业务员", D("4"), D("6")),
            (raws[2], "甲客户", "乙客户", D("6"), D("3")),
            (raws[3], "乙客户", "甲客户", D("4"), D("6")),
        ):
            _, _, data = read_book(raw)
            text = str(data)
            self.assertIn(own_tag, text)
            self.assertNotIn(other_tag, text)
            _, _, _, total = parse_rows(data)
            self.assertEqual(num_cell(total["净销量"]), want_qty)
            self.assertEqual(num_cell(total["应计提成"]), want_comm)

        # 同一财务跨两家企业任职，切换后仅导出当前企业
        fin = a.staff("finance", name="兼职财务")
        code = b.post("/members", {"phone": fin.phone, "name": "兼职财务", "role": "finance"})["code"]
        fin.post("/join", {"company": b.id, "code": code, "password": "onlyme123"})
        fin = Client().login(fin.phone, "onlyme123")

        fin.post("/choose", {"company": a.id})
        _, _, _, tot_a = parse_rows(read_book(self.export_raw(fin, since=a.today, until=a.today).content)[2])
        self.assertEqual((num_cell(tot_a["净销量"]), num_cell(tot_a["应计提成"])), (D("6"), D("3")))

        fin.post("/choose", {"company": b.id})
        _, _, _, tot_b = parse_rows(read_book(self.export_raw(fin, since=b.today, until=b.today).content)[2])
        self.assertEqual((num_cell(tot_b["净销量"]), num_cell(tot_b["应计提成"])), (D("4"), D("6")))

        check(self, a.id)
        check(self, b.id)


if __name__ == "__main__":
    unittest.main()
