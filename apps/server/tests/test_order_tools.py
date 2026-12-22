"""销售和进货预定统计：高级筛选与 Excel 导出验收测试（W049/W050）。"""
import asyncio
import datetime as dt
import io
import math
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from urllib.parse import quote

import asyncpg
from openpyxl import load_workbook

from .support import DB, Client, D, Fail, Shop, check

SECRET_COLS = ("进价", "成本", "毛利", "利润", "库存金额")
SECRET_KEYS = {"cost", "buy_price", "profit", "gross", "stock_value", "all_value", "last"}


def keys(x) -> set[str]:
    if isinstance(x, dict):
        return set(x) | {k for v in x.values() for k in keys(v)}
    return {k for v in x for k in keys(v)} if isinstance(x, list) else set()


def read_book(raw: bytes):
    wb = load_workbook(io.BytesIO(raw))
    ws = wb.active
    rows = [list(r) for r in ws.iter_rows(values_only=True)]
    return wb, ws, rows


def num_cell(val) -> D:
    if isinstance(val, float):
        assert not (math.copysign(1.0, val) < 0 and val == 0.0), f"发现 -0.0: {val!r}"
    return D(str(val))


def parse_book(raw: bytes):
    wb, ws, rows = read_book(raw)
    note = rows[0][0]
    head = rows[1]
    body = rows[2:]
    total = None
    if body and body[-1][0] == "合计":
        total = dict(zip(head, body[-1]))
        body = body[:-1]
    data = [dict(zip(head, r)) for r in body]
    return wb, ws, note, head, data, total


class OrderTools(unittest.TestCase):
    def refused(self, status, words, fn, *a, **k):
        with self.assertRaises(Fail) as e:
            fn(*a, **k)
        self.assertEqual(e.exception.status, status, e.exception)
        self.assertIn(words, e.exception.body["error"])

    def export_raw(self, client: Client, **params):
        r = client.http.get("/export/orders", params={k: v for k, v in params.items() if v is not None})
        if r.status_code >= 400:
            raise Fail(r)
        return r

    def test_download_contract(self):
        """OpenAPI 声明真实 XLSX 二进制下载响应。"""
        from erp.main import app

        operation = app.openapi()["paths"]["/api/export/orders"]["get"]
        content = operation["responses"]["200"]["content"]
        self.assertEqual(list(content), ["application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"])
        self.assertEqual(next(iter(content.values()))["schema"]["format"], "binary")

    def test_export_sales_and_purchases_all_groups_multi_orders_partial_close_and_cells(self):
        """多张订单、分次转单、终止、大单位换算、前导零与防公式注入，三视角导出均与报表一致。"""
        s = Shop("华兴饮品")
        s.put("/settings", {"print_title": "华兴饮品抬头"})
        cat_drink = s.post("/categories", {"name": "饮料"})["id"]
        cat_snack = s.post("/categories", {"name": "零食"})["id"]
        day1 = (dt.date.fromisoformat(s.today) - dt.timedelta(days=2)).isoformat()
        day2 = (dt.date.fromisoformat(s.today) - dt.timedelta(days=1)).isoformat()

        p1 = s.product(
            "=1+1矿泉水",
            code="00012",
            spec="=500ml",
            category=cat_drink,
            brand="=农夫品牌",
            barcode="006901234567890",
            buy_price="3",
            trade_price="10",
            units=[{"name": "箱", "factor": "12", "barcode": "007901234567890"}],
        )
        p2 = s.product(
            "苏打饼干",
            code="00099",
            spec="200g/盒",
            category=cat_snack,
            brand="太平",
            barcode="006909999999999",
            buy_price="5",
            trade_price="12",
        )
        c1 = s.party("customer", "=SUM(A1:A2)超市")
        c2 = s.party("customer", "西湖便利")
        sup = s.party("supplier", "总代理商")

        # 销售订单 1：p1 订 1 箱（12 瓶）@120，p2 订 5 盒 @12；分两次转单：p1 出 4+3=7 剩 5，p2 出 5 剩 0
        so1 = s.doc(
            "sale_order",
            [{"product": p1, "unit": "箱", "qty": "1", "price": "120"}, (p2, 5, 12)],
            party=c1,
            date=day1,
        )
        # 销售订单 2：p1 订 6 瓶 @10，出 2 瓶后终止（已交 2，待交 0，终止 4）
        so2 = s.doc("sale_order", [(p1, 6, 10)], party=c1, date=day1)
        # 销售订单 3：c2 也订 p1 3 瓶 @10（验证按客户汇总时当前库存按商品去重）
        so3 = s.doc("sale_order", [(p1, 3, 10)], party=c2, date=day1)

        # 进货订单 1：p1 订 10 瓶 @3，分两次到货 3+2=5 剩 5；进货订单 2：p2 订 8 盒 @5，到 2 后终止（终止 6）
        po1 = s.doc("purchase_order", [(p1, 10, 3)], party=sup, date=day1)
        po2 = s.doc("purchase_order", [(p2, 8, 5)], party=sup, date=day1)

        # 入库制造库存并分次转单
        s.doc("purchase", [(p1, 20, 3), (p2, 10, 5)], party=sup, date=day2)
        s.doc("purchase", [{"product": p1, "qty": "3", "price": "3", "src_line": 1}], party=sup, src=po1, date=day2)
        s.doc("purchase", [{"product": p1, "qty": "2", "price": "3", "src_line": 1}], party=sup, src=po1, date=day2)
        s.doc("purchase", [{"product": p2, "qty": "2", "price": "5", "src_line": 1}], party=sup, src=po2, date=day2)
        s.act(po2, "close")

        s.doc(
            "sale",
            [{"product": p1, "qty": "4", "price": "10", "src_line": 1}, {"product": p2, "qty": "5", "price": "12", "src_line": 2}],
            party=c1,
            src=so1,
            date=day2,
        )
        s.doc("sale", [{"product": p1, "qty": "3", "price": "10", "src_line": 1}], party=c1, src=so1, date=day2)
        s.doc("sale", [{"product": p1, "qty": "2", "price": "10", "src_line": 1}], party=c1, src=so2, date=day2)
        s.act(so2, "close")

        # 核对当前库存：p1 = 20 + 3 + 2 - 4 - 3 - 2 = 16，p2 = 10 + 2 - 5 = 7，去重合计 = 23
        self.assertEqual(s.stock(p1)[0], D(16))
        self.assertEqual(s.stock(p2)[0], D(7))

        expected_titles = {
            ("sales", "product"): "销售待交-按商品",
            ("sales", "party"): "销售待交-按客户",
            ("sales", "detail"): "销售待交-单行明细",
            ("purchases", "product"): "进货待收-按商品",
            ("purchases", "party"): "进货待收-按供应商",
            ("purchases", "detail"): "进货待收-单行明细",
        }
        for (side, group), want_title in expected_titles.items():
            rep = s.get("/reports/orders", side=side, group=group, since=day1, until=day1)
            resp = self.export_raw(s, side=side, group=group, since=day1, until=day1)
            self.assertEqual(resp.headers["content-type"], "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
            self.assertIn(f"filename*=UTF-8''{quote(want_title)}.xlsx", resp.headers["content-disposition"])

            _, ws, note, head, data, total = parse_book(resp.content)
            self.assertEqual(ws.title, want_title)
            self.assertIn("华兴饮品抬头", note)
            self.assertIn(f"{day1} 至 {day1}", note)
            self.assertEqual(len(data), rep["count"])
            self.assertIsNotNone(total)

            done_col = "已交" if side == "sales" else "已收"
            open_col = "待交" if side == "sales" else "待收"
            self.assertEqual(num_cell(total["原订数量"]), D(rep["order_qty"]))
            self.assertEqual(num_cell(total["原订金额"]), D(rep["order_amount"]))
            self.assertEqual(num_cell(total[f"{done_col}数量"]), D(rep["done_qty"]))
            self.assertEqual(num_cell(total[f"{done_col}金额"]), D(rep["done_amount"]))
            self.assertEqual(num_cell(total[f"{open_col}数量"]), D(rep["open_qty"]))
            self.assertEqual(num_cell(total[f"{open_col}金额"]), D(rep["open_amount"]))
            self.assertEqual(num_cell(total["终止数量"]), D(rep["closed_qty"]))
            self.assertEqual(num_cell(total["终止金额"]), D(rep["closed_amount"]))
            self.assertEqual(num_cell(total["当前库存"]), D(rep["stock"]))
            # 去重库存必须等于 23（不能因 c1/c2 或多行共享 p1 重复累加）
            self.assertEqual(num_cell(total["当前库存"]), D(23))

            # 逐行顺序与关键数值与报表一致
            for row_x, row_r in zip(data, rep["rows"]):
                self.assertEqual(num_cell(row_x["原订数量"]), D(row_r["order_qty"]))
                self.assertEqual(num_cell(row_x["原订金额"]), D(row_r["order_amount"]))
                self.assertEqual(num_cell(row_x[f"{done_col}数量"]), D(row_r["done_qty"]))
                self.assertEqual(num_cell(row_x[f"{open_col}数量"]), D(row_r["open_qty"]))
                self.assertEqual(num_cell(row_x["终止数量"]), D(row_r["closed_qty"]))
                self.assertEqual(num_cell(row_x["当前库存"]), D(row_r["stock"]))

            # 等号开头文本必须以文字写入，绝不当公式；编号和条码保留前导零；数量与金额为数值型单元格
            for r in ws.iter_rows(min_row=3):
                for c in r:
                    if isinstance(c.value, str) and c.value.startswith("="):
                        self.assertEqual(c.data_type, "s", f"公式注入未转文字: {c.value}")
            num_cols = [head.index(k) + 1 for k in ("原订数量", "原订金额", f"{done_col}数量", f"{open_col}数量", "当前库存")]
            for r in ws.iter_rows(min_row=3):
                for col_i in num_cols:
                    cell = r[col_i - 1]
                    self.assertEqual(cell.data_type, "n", f"数值单元格类型不对: {head[col_i - 1]}={cell.value!r}")
                    self.assertIsInstance(cell.value, (int, float))

            if group in ("product", "detail"):
                codes = [str(x["商品编号"]) for x in data]
                barcodes = [str(x["条码"]) for x in data]
                self.assertIn("00012", codes)
                self.assertIn("006901234567890", barcodes)
                code_cell = next(c for r in ws.iter_rows(min_row=3) for c in r if c.value == "00012")
                bar_cell = next(c for r in ws.iter_rows(min_row=3) for c in r if c.value == "006901234567890")
                self.assertEqual(code_cell.data_type, "s")
                self.assertEqual(bar_cell.data_type, "s")

            if group == "party" and side == "sales":
                by_party = {x["客户"]: x for x in data}
                self.assertEqual(num_cell(by_party["=SUM(A1:A2)超市"]["当前库存"]), D(23))
                self.assertEqual(num_cell(by_party["西湖便利"]["当前库存"]), D(16))
                self.assertEqual(num_cell(total["当前库存"]), D(23))

            if group == "detail":
                by_doc_n = {(x["订单号"], int(x["行号"])): x for x in data}
                if side == "sales":
                    no1, no2, no3 = (s.get(f"/docs/{i}")["no"] for i in (so1, so2, so3))
                    self.assertEqual(by_doc_n[(no1, 1)]["状态"], "部分完成")
                    self.assertEqual(by_doc_n[(no1, 2)]["状态"], "已完成")
                    self.assertEqual(by_doc_n[(no2, 1)]["状态"], "已终止")
                    self.assertEqual(by_doc_n[(no3, 1)]["状态"], "待交")
                    self.assertIn("销售业务员", head)
                else:
                    no1, no2 = (s.get(f"/docs/{i}")["no"] for i in (po1, po2))
                    self.assertEqual(by_doc_n[(no1, 1)]["状态"], "部分完成")
                    self.assertEqual(by_doc_n[(no2, 1)]["状态"], "已终止")
                    self.assertNotIn("销售业务员", head)

        # open_only=true 导出隐藏终止列且仅含待履约行
        resp_open = self.export_raw(s, side="sales", group="detail", since=day1, until=day1, open_only="true")
        _, _, note_open, head_open, data_open, total_open = parse_book(resp_open.content)
        self.assertIn("仅待交", note_open)
        self.assertNotIn("终止数量", head_open)
        self.assertNotIn("终止金额", head_open)
        self.assertEqual(len(data_open), 2)
        self.assertEqual(num_cell(total_open["待交数量"]), D(8))
        self.assertEqual(num_cell(total_open["当前库存"]), D(16))
        check(self, s.id)

    def test_advanced_filters_report_and_export(self):
        """类别、品牌、制单人、销售业务员、商品编号/规格/条码（含大单位条码）筛选及与 q/联查组合。"""
        s = Shop("高级筛选")
        cat_drink = s.post("/categories", {"name": "饮品"})["id"]
        cat_food = s.post("/categories", {"name": "食品"})["id"]

        maker_a = s.staff(
            "manager",
            name="张制单",
            perms=["report.view", "sale.view", "sale.edit", "buy.view", "buy.edit", "stock.view"],
            see_cost=True,
            own_only=False,
        )
        sales_b = s.staff(
            "sales",
            name="李业务",
            perms=["report.view", "sale.view", "sale.edit", "stock.view"],
            see_cost=False,
            own_only=False,
        )

        p1 = s.product(
            "山泉水",
            code="00101",
            spec="550ml*24 100%纯天然",
            category=cat_drink,
            brand="农夫山泉",
            barcode="0069100000001",
            buy_price="2",
            trade_price="5",
            units=[{"name": "箱", "factor": "24", "barcode": "0079100000001"}],
        )
        p2 = s.product(
            "红茶饮",
            code="00202",
            spec="500ml",
            category=cat_drink,
            brand="康师傅",
            barcode="0069200000002",
            buy_price="2",
            trade_price="6",
        )
        p3 = s.product(
            "全麦吐司",
            code="00303",
            spec="400g_袋装",
            category=cat_food,
            brand="桃李",
            barcode="0069300000003",
            buy_price="4",
            trade_price="10",
        )
        c1 = s.party("customer", "朝阳商行")
        c2 = s.party("customer", "海淀便利")
        sup = s.party("supplier", "品牌总代")

        s.doc("purchase", [(p1, 30, 2), (p2, 20, 2), (p3, 15, 4)], party=sup)

        # 三张不同制单人/业务员/类别/品牌的销售订单
        so1 = s.doc("sale_order", [(p1, 5, 5)], who=maker_a, party=c1, salesman=sales_b.account, note="加急订单")
        so2 = s.doc("sale_order", [(p2, 4, 6)], who=s, party=c1, salesman=s.account, note="普通订单")
        so3 = s.doc("sale_order", [(p3, 3, 10)], who=maker_a, party=c2, salesman=sales_b.account, note="早班配送")

        # 两张不同制单人的进货订单
        po1 = s.doc("purchase_order", [(p1, 10, 2)], who=maker_a, party=sup)
        po2 = s.doc("purchase_order", [(p3, 6, 4)], who=s, party=sup)

        def check_both(params: dict, want_docs: set[int], want_stock: D):
            rep = s.get("/reports/orders", group="detail", **params)
            self.assertEqual({x["doc"] for x in rep["rows"]}, want_docs, params)
            self.assertEqual(D(rep["stock"]), want_stock, params)
            _, _, _, _, data, total = parse_book(self.export_raw(s, group="detail", **params).content)
            self.assertEqual(len(data), len(rep["rows"]), params)
            if want_docs:
                self.assertEqual(num_cell(total["当前库存"]), want_stock, params)

        # 1) 类别
        check_both({"side": "sales", "category": cat_drink}, {so1, so2}, D(50))
        check_both({"side": "sales", "category": cat_food}, {so3}, D(15))
        check_both({"side": "purchases", "category": cat_food}, {po2}, D(15))

        # 2) 品牌（含中文及特殊通配符不越权）
        check_both({"side": "sales", "brand": "农夫"}, {so1}, D(30))
        check_both({"side": "sales", "brand": "桃李"}, {so3}, D(15))
        check_both({"side": "sales", "brand": "%"}, set(), D(0))

        # 3) 商品编号 / 规格 / 基本条码 / 大单位条码
        check_both({"side": "sales", "product_q": "00101"}, {so1}, D(30))
        check_both({"side": "sales", "product_q": "100%纯天然"}, {so1}, D(30))
        check_both({"side": "sales", "product_q": "400g_袋装"}, {so3}, D(15))
        check_both({"side": "sales", "product_q": "0069200000002"}, {so2}, D(20))
        check_both({"side": "sales", "product_q": "0079100000001"}, {so1}, D(30))
        # 下划线和百分号按字面匹配，不会把 500ml 当成 400g_ 匹配
        check_both({"side": "sales", "product_q": "400gX袋装"}, set(), D(0))

        # 4) 制单人（ID 与姓名搜索）与销售业务员（ID 与姓名搜索）
        check_both({"side": "sales", "maker": maker_a.account}, {so1, so3}, D(45))
        check_both({"side": "sales", "maker_q": "张制单"}, {so1, so3}, D(45))
        check_both({"side": "purchases", "maker": maker_a.account}, {po1}, D(30))
        check_both({"side": "purchases", "maker_q": "老板"}, {po2}, D(15))
        check_both({"side": "sales", "salesman": sales_b.account}, {so1, so3}, D(45))
        check_both({"side": "sales", "salesman_q": "李业务"}, {so1, so3}, D(45))
        check_both({"side": "sales", "salesman_q": "老板"}, {so2}, D(20))

        # 5) 组合筛选：不冲掉现有 q 或 客户/商品联查
        check_both({"side": "sales", "q": "朝阳", "brand": "农夫山泉"}, {so1}, D(30))
        check_both({"side": "sales", "q": "朝阳", "maker_q": "老板"}, {so2}, D(20))
        check_both({"side": "sales", "party": c1, "product_q": "500ml"}, {so2}, D(20))
        check_both({"side": "sales", "product": p1, "salesman_q": "李业务", "q": "加急"}, {so1}, D(30))

        # 无管理权员工（无 member.edit）照常可用授权范围内名称搜索，且不暴露人员详情
        r_mgr = maker_a.get("/reports/orders", side="sales", group="detail", salesman_q="李业务")
        self.assertEqual({x["doc"] for x in r_mgr["rows"]}, {so1, so3})
        self.assertFalse({"phone", "perms", "role", "see_cost", "own_only", "warehouses"} & keys(r_mgr))
        check(self, s.id)

    def test_multipage_export_over_limit_empty_and_date_validation(self):
        """跨页导出取齐全部行、超过上限 413 拒绝不静默截断、空期间导出正常、日期倒挂 422。"""
        from erp import order_report

        s = Shop("分页与超限")
        cus = s.party("customer", "分页客户")
        sup = s.party("supplier", "分页供商")
        prods = [s.product(f"分页商品{i}", code=f"0080{i}", buy_price="2", trade_price="10") for i in range(5)]
        s.doc("purchase", [(p, 10, 2) for p in prods], party=sup)
        for i, p in enumerate(prods):
            s.doc("sale_order", [(p, i + 1, 10)], party=cus)

        # 跨页导出：每页仅 2 行，共 5 行 -> 必须导齐全部 5 行，排序与报表一致
        rep_all = s.get("/reports/orders", side="sales", group="product", page=1, size=50)
        with patch.object(order_report, "EXPORT_PAGE_SIZE", 2):
            resp = self.export_raw(s, side="sales", group="product")
        _, _, _, _, data, total = parse_book(resp.content)
        self.assertEqual(len(data), 5)
        self.assertEqual([x["商品名称"] for x in data], [r["name"] for r in rep_all["rows"]])
        self.assertEqual(num_cell(total["原订数量"]), D(15))
        self.assertEqual(num_cell(total["当前库存"]), D(50))

        # 超过上限拒绝（不可静默截断）
        with patch.object(order_report, "EXPORT_LIMIT", 3):
            self.refused(413, "一次最多导出 3 条", self.export_raw, s, side="sales", group="product")

        # 空期间导出：返回有效工作簿，0 数据行
        empty_resp = self.export_raw(s, side="sales", group="product", since="2020-01-01", until="2020-01-31")
        _, _, note_empty, head_empty, data_empty, total_empty = parse_book(empty_resp.content)
        self.assertIn("2020-01-01 至 2020-01-31", note_empty)
        self.assertIn("商品名称", head_empty)
        self.assertEqual(data_empty, [])
        self.assertIsNone(total_empty)

        # 日期倒挂 422
        self.refused(422, "开始日期不能晚于结束日期", s.get, "/reports/orders", since="2026-05-10", until="2026-05-01")
        self.refused(422, "开始日期不能晚于结束日期", self.export_raw, s, since="2026-05-10", until="2026-05-01")
        check(self, s.id)

    def test_permissions_cost_stock_own_only_and_warehouses(self):
        """导出与报表沿用同样权限：未登录、停用、无报表权、缺单据权、禁成本、无库存权、仅本人与限仓。"""
        s = Shop("权限与范围")
        wh2 = s.warehouse("分仓")
        p1 = s.product("一号货", code="00501", buy_price="3", trade_price="10")
        p2 = s.product("二号货", code="00502", buy_price="4", trade_price="12")
        c1 = s.party("customer", "公共客户")
        sup = s.party("supplier", "主力供商")
        s.doc("purchase", [(p1, 10, 3), (p2, 20, 4)], party=sup, warehouse=s.wh)
        s.doc("purchase", [(p1, 40, 3)], party=sup, warehouse=wh2)

        def disable(who: Client, role: str):
            s.put(f"/members/{who.account}", {"name": role, "role": role, "active": False})

        # 老板在主仓与二仓各建销售和进货订单
        s.doc("sale_order", [(p1, 5, 10)], party=c1, warehouse=s.wh)
        s.doc("sale_order", [(p1, 6, 10)], party=c1, warehouse=wh2)
        s.doc("purchase_order", [(p1, 8, 3)], party=sup, warehouse=s.wh)
        s.doc("purchase_order", [(p2, 9, 4)], party=sup, warehouse=wh2)

        # 1) 未登录
        self.refused(401, "请先登录", Client().get, "/export/orders", side="sales")

        # 2) 无 report.view
        no_rep = s.staff("sales", perms=["sale.view", "buy.view", "stock.view"], see_cost=True, own_only=False)
        self.refused(403, "查看报表", self.export_raw, no_rep, side="sales")
        self.refused(403, "查看报表", self.export_raw, no_rep, side="purchases")
        disable(no_rep, "sales")

        # 3) 无 sale.view / 无 buy.view / 禁成本 / 无 stock.view
        buy_only = s.staff("buyer", perms=["report.view", "buy.view"], see_cost=True, own_only=False)
        self.refused(403, "查看销售单", self.export_raw, buy_only, side="sales")
        resp_bp = self.export_raw(buy_only, side="purchases", group="product")
        _, _, note_bp, head_bp, data_bp, _ = parse_book(resp_bp.content)
        self.assertNotIn("当前库存", head_bp)
        self.assertNotIn("库存", note_bp)
        self.assertEqual(len(data_bp), 2)
        disable(buy_only, "buyer")
        self.refused(403, "已停用", self.export_raw, buy_only, side="purchases")

        no_cost = s.staff("manager", perms=["report.view", "sale.view", "buy.view"], see_cost=False, own_only=False)
        self.refused(403, "成本和利润", self.export_raw, no_cost, side="purchases")
        resp_nc = self.export_raw(no_cost, side="sales", group="detail")
        _, _, note_nc, head_nc, data_nc, _ = parse_book(resp_nc.content)
        self.assertNotIn("当前库存", head_nc)
        self.assertNotIn("库存", note_nc)
        for bad_col in SECRET_COLS:
            self.assertNotIn(bad_col, head_nc)
        self.assertEqual(len(data_nc), 2)
        disable(no_cost, "manager")

        # 4) 仅本人 own_only：人员按当前单据授权，搜同事名字不得泄单，搜自己被指派单的制单人可见该单
        me_a = s.staff("sales", name="小甲", perms=["report.view", "sale.view", "sale.edit", "buy.view", "buy.edit", "stock.view"], see_cost=True, own_only=True)
        me_b = s.staff("sales", name="小乙", perms=["report.view", "sale.view", "sale.edit", "stock.view"], see_cost=False, own_only=True)
        own_made = s.doc("sale_order", [(p2, 3, 12)], who=me_a, party=c1, warehouse=s.wh)
        boss_for_a = s.doc("sale_order", [(p2, 2, 12)], who=s, party=c1, warehouse=s.wh, salesman=me_a.account)
        s.doc("sale_order", [(p2, 7, 12)], who=me_b, party=c1, warehouse=s.wh)
        s.doc("sale_order", [(p2, 4, 12)], who=s, party=c1, warehouse=s.wh, salesman=me_b.account)

        # 小甲不带人员筛选：只看到 own_made 和 boss_for_a，共 5 件
        r_a = me_a.get("/reports/orders", side="sales", group="detail")
        self.assertEqual({x["doc"] for x in r_a["rows"]}, {own_made, boss_for_a})
        _, _, _, _, data_a, total_a = parse_book(self.export_raw(me_a, side="sales", group="detail").content)
        self.assertEqual(len(data_a), 2)
        self.assertEqual(num_cell(total_a["原订数量"]), D(5))
        self.assertEqual(num_cell(total_a["当前库存"]), D(20))

        # 小甲按制单人搜“老板”：只能看到老板指派给自己的 boss_for_a（2 件），绝不能看到老板自己或给小乙的单
        r_a_boss = me_a.get("/reports/orders", side="sales", group="detail", maker_q="老板")
        self.assertEqual({x["doc"] for x in r_a_boss["rows"]}, {boss_for_a})
        _, _, _, _, data_ab, total_ab = parse_book(self.export_raw(me_a, side="sales", group="detail", maker_q="老板").content)
        self.assertEqual((len(data_ab), num_cell(total_ab["原订数量"])), (1, D(2)))

        # 小甲按制单人/业务员搜“小乙”或传小乙 account ID：全部返回 0 行
        for params in ({"maker": me_b.account}, {"maker_q": "小乙"}, {"salesman": me_b.account}, {"salesman_q": "小乙"}):
            self.assertEqual(me_a.get("/reports/orders", side="sales", **params)["count"], 0, params)
            _, _, _, _, d_zero, t_zero = parse_book(self.export_raw(me_a, side="sales", **params).content)
            self.assertEqual((d_zero, t_zero), ([], None), params)

        disable(me_a, "sales")
        disable(me_b, "sales")

        # 5) 限仓：只看分仓的员工，订单和库存都只含分仓；传主仓、仅主仓制单人或空仓列表返回 0
        wh1_maker = s.staff("sales", name="主仓专员", perms=["sale.view", "sale.edit"], own_only=False, warehouses=[s.wh])
        s.doc("sale_order", [(p1, 2, 10)], who=wh1_maker, party=c1, warehouse=s.wh)
        disable(wh1_maker, "sales")

        wh2_staff = s.staff("finance", name="分仓财务", perms=["report.view", "sale.view", "buy.view", "stock.view"], see_cost=True, own_only=False, warehouses=[wh2])
        _, _, _, _, data_w2, total_w2 = parse_book(self.export_raw(wh2_staff, side="sales", group="product").content)
        self.assertEqual((len(data_w2), num_cell(total_w2["原订数量"]), num_cell(total_w2["当前库存"])), (1, D(6), D(40)))
        _, _, _, _, data_w1, total_w1 = parse_book(self.export_raw(wh2_staff, side="sales", warehouse=s.wh).content)
        self.assertEqual((data_w1, total_w1), ([], None))
        # 分仓员工搜主仓制单人姓名，不得查到主仓订单
        self.assertEqual(wh2_staff.get("/reports/orders", side="sales", maker_q="主仓专员")["count"], 0)
        _, _, _, _, data_wm, total_wm = parse_book(self.export_raw(wh2_staff, side="sales", maker_q="主仓专员").content)
        self.assertEqual((data_wm, total_wm), ([], None))
        disable(wh2_staff, "finance")

        empty_wh = s.staff("finance", perms=["report.view", "sale.view", "buy.view", "stock.view"], see_cost=True, own_only=False, warehouses=[])
        _, _, _, _, data_ew, total_ew = parse_book(self.export_raw(empty_wh, side="sales").content)
        self.assertEqual((data_ew, total_ew), ([], None))
        check(self, s.id)

    def test_order_stock_unavailable_is_not_a_physical_zero(self):
        s = Shop("预定库存范围")
        other = s.warehouse("可见但无货")
        p = s.product("套件", trade_price=6, buy_price=4)
        customer, supplier = s.party(), s.party("supplier", "上游")
        s.doc("purchase", [(p, 9, 4)], party=supplier)
        perms = ["report.view", "sale.view", "buy.view", "stock.view"]
        empty = s.staff("finance", perms=perms, see_cost=True, own_only=False, scopes={"stock": []})
        split = s.staff("finance", perms=perms, see_cost=True, own_only=False, scopes={"stock": [other]})
        for side, kind, party in (("sales", "sale_order", customer), ("purchases", "purchase_order", supplier)):
            for warehouse in (s.wh, other):
                s.doc(kind, [(p, 2, 6)], party=party, warehouse=warehouse)
            for group in ("product", "party", "detail"):
                params = dict(side=side, group=group)
                for employee, warehouse, docs in ((empty, None, 2), (split, s.wh, 1)):
                    filters = params if warehouse is None else params | dict(warehouse=warehouse)
                    r = employee.get("/reports/orders", **filters)
                    self.assertEqual((r["docs"], D(r["order_qty"])), (docs, D(2 * docs)))
                    self.assertIs(r.get("stock_unavailable"), True)
                    self.assertEqual(D(r["stock"]), 0)
                    self.assertTrue(all(D(row["stock"]) == 0 for row in r["rows"]))
                    book, _, note, columns, rows, _ = parse_book(self.export_raw(employee, **filters).content)
                    book.close()
                    self.assertTrue(rows)
                    self.assertNotIn("当前库存", columns)
                    self.assertNotIn("授权库存", note)
                visible = split.get("/reports/orders", **params, warehouse=other)
                self.assertNotIn("stock_unavailable", visible)
                self.assertEqual(D(visible["stock"]), 0)
                book, _, _, _, _, total = parse_book(self.export_raw(split, **params, warehouse=other).content)
                book.close()
                self.assertEqual(num_cell(total["当前库存"]), 0)
                self.assertEqual(D(s.get("/reports/orders", **params)["stock"]), 9)
        check(self, s.id)

    def test_direct_export_entry_checks_perm_and_split_stock_warehouses(self):
        """直接调用 export_orders 仍强制校验权限，并遵守异仓库存授权。"""
        from erp import db, order_report
        from erp.rules import Stop

        s = Shop("直接调用校验")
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

                    # 去掉 report.view 后直接调用 export_orders 必须被显式权限校验拦截
                    w.full = False
                    w.perms = {"sale.view", "stock.view"}
                    with self.assertRaises(Stop) as err:
                        await order_report.export_orders(w, side="sales")
                    self.assertEqual(err.exception.status, 403)
                    self.assertIn("查看报表", err.exception.message)

                    # 恢复权限并验证异仓：订单限主仓 [s.wh]，库存限分仓 [wh2] -> 导出 5 件、库存 35
                    w.perms = {"report.view", "sale.view", "stock.view"}
                    w.warehouses = [s.wh]
                    w.stock_warehouses = [wh2]
                    resp = await order_report.export_orders(w, side="sales", group="product")
                    _, _, _, _, data, total = parse_book(resp.body)
                    self.assertEqual((len(data), num_cell(total["原订数量"]), num_cell(total["当前库存"])), (1, D(5), D(35)))
            finally:
                await conn.close()

        asyncio.run(run())

    def test_cross_company_isolation_and_concurrent_exports(self):
        """跨企业并发导出及多企业兼职切换互不串数；传入别家企业筛选 ID 均返回 0。"""
        a, b = Shop("甲公司"), Shop("乙公司")
        cat_b = b.post("/categories", {"name": "乙专属分类"})["id"]
        pa, ca, sa = a.product("甲可乐", code="00001", brand="甲牌"), a.party("customer", "甲客户"), a.party("supplier", "甲供")
        pb, cb, sb = b.product("乙果汁", code="00002", category=cat_b, brand="乙牌"), b.party("customer", "乙客户"), b.party("supplier", "乙供")
        a.doc("purchase", [(pa, 12, 2)], party=sa)
        b.doc("purchase", [(pb, 88, 3)], party=sb)
        a.doc("sale_order", [(pa, 5, 10)], party=ca)
        b.doc("sale_order", [(pb, 9, 20)], party=cb)

        with ThreadPoolExecutor(4) as pool:
            futs = [pool.submit(self.export_raw, who, side="sales", group="detail") for who in (a, b, a, b)]
            raws = [f.result().content for f in futs]

        for raw, good, bad, want_qty, want_stock in (
            (raws[0], "甲可乐", "乙果汁", D(5), D(12)),
            (raws[1], "乙果汁", "甲可乐", D(9), D(88)),
            (raws[2], "甲可乐", "乙果汁", D(5), D(12)),
            (raws[3], "乙果汁", "甲可乐", D(9), D(88)),
        ):
            _, _, note, _, data, total = parse_book(raw)
            text = str((note, data))
            self.assertIn(good, text)
            self.assertNotIn(bad, text)
            self.assertEqual((num_cell(total["原订数量"]), num_cell(total["当前库存"])), (want_qty, want_stock))

        # 甲企业传入乙企业的类别、制单人、业务员、品牌、商品、客户、仓库均返回 0 行
        for params in (
            {"category": cat_b},
            {"brand": "乙牌"},
            {"maker": b.account},
            {"salesman": b.account},
            {"product": pb},
            {"party": cb},
            {"warehouse": b.wh},
            {"product_q": "00002"},
        ):
            self.assertEqual(a.get("/reports/orders", side="sales", **params)["count"], 0, params)
            _, _, _, _, data_z, total_z = parse_book(self.export_raw(a, side="sales", **params).content)
            self.assertEqual((data_z, total_z), ([], None), params)

        # 同一财务在甲乙两家企业任职，切到哪家导哪家
        fin = a.staff("finance")
        code = b.post("/members", {"phone": fin.phone, "name": "兼职财务", "role": "finance"})["code"]
        fin.post("/join", {"company": b.id, "code": code, "password": "onlyme123"})
        fin = Client().login(fin.phone, "onlyme123")
        fin.post("/choose", {"company": a.id})
        _, _, _, _, da, ta = parse_book(self.export_raw(fin, side="sales", group="product").content)
        self.assertEqual(([x["商品名称"] for x in da], num_cell(ta["当前库存"])), (["甲可乐"], D(12)))
        fin.post("/choose", {"company": b.id})
        _, _, _, _, db_rows, tb = parse_book(self.export_raw(fin, side="sales", group="product").content)
        self.assertEqual(([x["商品名称"] for x in db_rows], num_cell(tb["当前库存"])), (["乙果汁"], D(88)))
        check(self, a.id)
        check(self, b.id)


if __name__ == "__main__":
    unittest.main()
