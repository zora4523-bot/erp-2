"""原单退货 Excel 模板下载与只读商品导入核对验收测试。"""
import asyncio
import io
import math
import threading
import time
import unittest
import uuid
import zipfile
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote

from openpyxl import Workbook, load_workbook
from openpyxl.worksheet.formula import ArrayFormula

from .support import Client, D, DB, Fail, Shop, check, rows as db_rows
from erp.sheets import SAMPLE  # 要排在 support 后面

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
FORBIDDEN_KEYS = {
    "cost", "buy_price", "profit", "gross", "stock_value", "all_value", "last",
    "price", "rate", "amount", "net", "paid", "goods", "discount", "fee",
    "total", "settled", "balance", "points", "trade_price", "retail_price", "min_price",
}


def all_keys(x) -> set[str]:
    if isinstance(x, dict):
        return set(x) | {k for v in x.values() for k in all_keys(v)}
    if isinstance(x, list):
        return {k for v in x for k in all_keys(v)}
    return set()


def read_book(raw: bytes):
    wb = load_workbook(io.BytesIO(raw))
    ws = wb.active
    data = [list(r) for r in ws.iter_rows(values_only=True)]
    return wb, ws, data


def num_cell(val) -> D:
    assert isinstance(val, (int, float)) and not isinstance(val, bool), f"期望数值单元格，实际为 {val!r}"
    if isinstance(val, float) and val == 0.0:
        assert not math.copysign(1.0, val) < 0, f"发现 -0.0: {val!r}"
    return D(str(val))


def make_xlsx(head, *data_rows, raw_cells=False, formats=None) -> bytes:
    """生成测试用工作簿。raw_cells=True 时保留公式/错误单元格，不强转成文本。"""
    wb = Workbook()
    ws = wb.active
    for r_idx, row in enumerate((head, *data_rows), 1):
        ws.append(list(row))
        if not raw_cells:
            for c in ws[r_idx]:
                if isinstance(c.value, str):
                    c.data_type = "s"
    if formats:
        for coord, fmt in formats.items():
            ws[coord].number_format = fmt
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def make_zip_bomb(size_bytes: int = 210 * 1024 * 1024) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("xl/worksheets/sheet1.xml", b"0" * size_bytes)
    return buf.getvalue()


class ReturnImportTest(unittest.TestCase):
    def setUp(self):
        self.s = s = Shop("星河便利店")
        s.put("/settings", {"points_rate": "0.5"})
        self.wh2 = s.warehouse("分店仓")
        self.c1 = s.party("customer", "张三", phone="13800001111")
        self.c2 = s.party("customer", "李四", phone="13800002222")
        self.p1 = s.product(
            "山泉水",
            code="00007",
            barcode="0069012345678",
            spec="550ml",
            unit="瓶",
            buy_price="1.20",
            trade_price="2.00",
            retail_price="2.50",
            min_price="1.80",
            units=[{"name": "箱", "factor": "12", "barcode": "0069012345699", "retail_price": "28.00"}],
            opening=[{"warehouse": s.wh, "qty": "120", "price": "1.20"}, {"warehouse": self.wh2, "qty": "60", "price": "1.20"}],
        )
        self.p2 = s.product(
            "绿茶",
            code="00008",
            barcode="0690222222222",
            spec="500ml",
            unit="瓶",
            buy_price="1.80",
            trade_price="2.60",
            retail_price="3.33",
            min_price="2.20",
            opening=[{"warehouse": s.wh, "qty": "80", "price": "1.80"}, {"warehouse": self.wh2, "qty": "40", "price": "1.80"}],
        )
        self.p_formula = s.product(
            "=SUM(A1:A2)",
            code="00777",
            barcode="0069007778889",
            spec="=1+2",
            unit="瓶",
            buy_price="4.00",
            trade_price="6.00",
            retail_price="8.00",
            min_price="5.00",
            opening=[{"warehouse": s.wh, "qty": "30", "price": "4.00"}],
        )

    def refused(self, status, words, fn, *a, **k):
        with self.assertRaises(Fail) as e:
            fn(*a, **k)
        self.assertEqual(e.exception.status, status, e.exception)
        if words:
            self.assertIn(words, e.exception.body["error"])
        return e.exception

    def checkout(self, who=None, **kw):
        s = self.s
        body = dict(
            key=uuid.uuid4().hex,
            type="sale",
            party=self.c1,
            warehouse=s.wh,
            lines=[dict(product=self.p1, qty="3", price="2.50")],
            discount="0",
            paid="7.50",
            paid_fund=s.funds["现金"],
        ) | kw
        return (who or s).post("/retail/checkout", body)

    def return_sale(self, src, lines, who=None, fund="现金", note=""):
        c = who or self.s
        body = dict(key=uuid.uuid4().hex, src=src, lines=lines, paid_fund=self.s.funds[fund], note=note)
        q = c.post("/retail/return/preview", body)
        body["paid"] = q["paid"]
        r = c.post("/retail/return", body)
        return q, r

    def template_resp(self, client: Client, src):
        r = client.http.get("/return-import/template", params={"src": src})
        if r.status_code >= 400:
            raise Fail(r)
        return r

    def preview(self, client: Client, src, content: bytes):
        return client.call("POST", "/return-import/preview", params={"src": src}, content=content)

    def snapshot(self, company_id: int | None = None):
        cid = company_id or self.s.id
        return tuple(
            db_rows(f"SELECT count(*) FROM {tbl} WHERE company = $1", cid)[0][0]
            for tbl in ("doc", "doc_line", "retail_ticket", "stock", "stock_move", "party_move", "fund_move", "cash", "log")
        )

    def test_template_contract_cells_and_no_money_leak(self):
        """模板声明真实 XLSX、只列可退行、标明小票号/原单行号/商品与单位及可退数、保留前导零且绝不泄露金额和成本。"""
        from erp.main import app

        op = app.openapi()["paths"]["/api/return-import/template"]["get"]
        content = op["responses"]["200"]["content"]
        self.assertEqual(list(content), [XLSX])
        self.assertEqual(next(iter(content.values()))["schema"]["format"], "binary")

        s = self.s
        # 原单 5 行：1 正常山泉水(3瓶)、2 赠品山泉水(1瓶)、3 大单位山泉水(2箱)、4 绿茶(2瓶，稍后退完)、5 公式名商品(2瓶)
        sale = self.checkout(
            lines=[
                dict(product=self.p1, qty="3", price="2.50"),
                dict(product=self.p1, qty="1", price="0", gift=True),
                dict(product=self.p1, unit="箱", qty="2", price="28.00"),
                dict(product=self.p2, qty="2", price="3.33"),
                dict(product=self.p_formula, qty="2", price="8.00"),
            ],
            discount="0.16",
            paid="86.00",
        )
        # 先部分退货：退掉第 3 行 0.5 箱、第 4 行全部 2 瓶
        self.return_sale(sale["id"], [dict(src_line=3, qty="0.5"), dict(src_line=4, qty="2")])

        before = self.snapshot()
        resp = self.template_resp(s, sale["id"])
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(resp.headers["content-type"], XLSX)
        self.assertIn(f"filename*=UTF-8''{quote('原单退货模板-' + sale['no'])}.xlsx", resp.headers["content-disposition"])

        _, ws, data = read_book(resp.content)
        self.assertEqual(ws.title, f"原单退货模板-{sale['no']}"[:31])
        note_text = str(data[0][0])
        self.assertIn(sale["no"], note_text)
        self.assertNotRegex(note_text, "成本|进价|毛利|单价|金额|实收|实退|优惠")

        head = data[1]
        self.assertEqual(
            head,
            ["原小票号*", "原单行号*", "商品编号", "条码", "商品名称", "规格", "原单单位*", "赠品", "原购数量", "可退数量", "本次退货数量*"],
        )
        self.assertNotRegex(str(head), "成本|进价|毛利|单价|金额|实收|实退|优惠")

        # 第 4 行已退完，不出现在模板中；仅剩第 1、2、3、5 行
        idx = {h: i for i, h in enumerate(head)}
        body_rows = data[2:]
        self.assertEqual([int(num_cell(r[idx["原单行号*"]])) for r in body_rows], [1, 2, 3, 5])

        # 检查关键单元格：前导零文本、赠品标记、大单位剩余可退、公式文字防护、本次退货数量留空
        r1 = body_rows[0]
        self.assertEqual(r1[idx["原小票号*"]], sale["no"])
        self.assertEqual(ws.cell(3, idx["原小票号*"] + 1).data_type, "s")
        self.assertEqual(r1[idx["商品编号"]], "00007")
        self.assertEqual(ws.cell(3, idx["商品编号"] + 1).data_type, "s")
        self.assertEqual(r1[idx["条码"]], "0069012345678")
        self.assertEqual(ws.cell(3, idx["条码"] + 1).data_type, "s")
        self.assertEqual(r1[idx["原单单位*"]], "瓶")
        self.assertEqual(r1[idx["赠品"]] or "", "")
        self.assertEqual(num_cell(r1[idx["原购数量"]]), D("3"))
        self.assertEqual(num_cell(r1[idx["可退数量"]]), D("3"))
        self.assertIsNone(r1[idx["本次退货数量*"]])

        r2 = body_rows[1]
        self.assertEqual(r2[idx["赠品"]], "是")
        self.assertEqual(num_cell(r2[idx["可退数量"]]), D("1"))

        r3 = body_rows[2]
        self.assertEqual(r3[idx["原单单位*"]], "箱")
        self.assertEqual(num_cell(r3[idx["原购数量"]]), D("2"))
        self.assertEqual(num_cell(r3[idx["可退数量"]]), D("1.5"))

        r5 = body_rows[3]
        self.assertEqual(r5[idx["商品名称"]], "=SUM(A1:A2)")
        self.assertEqual(ws.cell(6, idx["商品名称"] + 1).data_type, "s")
        self.assertEqual(r5[idx["规格"]], "=1+2")
        self.assertEqual(ws.cell(6, idx["规格"] + 1).data_type, "s")

        # 模板内容里不得出现进价、成本、售价、金额（如 1.20 / 2.50 / 28.00 / 86.00）
        all_cells = [c for row in body_rows for c in row]
        for forbidden_val in (2.5, 28, 28.0, 86, 86.0, 1.2, 4, 4.0, 8, 8.0):
            self.assertNotIn(forbidden_val, all_cells)

        # 未填任何退货数量直接回传 -> 422
        self.refused(422, "本次退货数量", self.preview, s, sale["id"], resp.content)
        self.assertEqual(self.snapshot(), before)
        check(self, s.id)

    def test_full_flow_preview_quote_return_and_readonly(self):
        """下载模板 -> 仅填部分行本次退货数量 -> 只读预览 -> 手动核算退款 -> 提交退货 -> 核对总账与剩余可退数。"""
        s = self.s
        sale = self.checkout(
            lines=[
                dict(product=self.p1, qty="3", price="2.50"),
                dict(product=self.p1, qty="1", price="0", gift=True),
                dict(product=self.p1, unit="箱", qty="2", price="28.00"),
                dict(product=self.p_formula, qty="2", price="8.00"),
            ],
            discount="0.50",
            paid="79.00",
        )

        raw_tpl = self.template_resp(s, sale["id"]).content
        wb = load_workbook(io.BytesIO(raw_tpl))
        ws = wb.active
        head = [c.value for c in ws[2]]
        qty_col = head.index("本次退货数量*") + 1
        # 第 3 行(原单#1 正常山泉水)填 2，第 4 行(原单#2 赠品山泉水)留空跳过，第 5 行(原单#3 箱装山泉水)填 0.5，第 6 行(原单#5→#4 公式名商品)填 1
        ws.cell(3, qty_col, 2)
        ws.cell(5, qty_col, "0.5")
        ws.cell(6, qty_col, 1)
        buf = io.BytesIO()
        wb.save(buf)

        before = self.snapshot()
        res = self.preview(s, sale["id"], buf.getvalue())
        self.assertEqual(self.snapshot(), before)

        self.assertTrue(res["ok"], res)
        self.assertEqual(res["errors"], [])
        self.assertEqual(res["src"], sale["id"])
        self.assertEqual(res["ticket_no"], sale["no"])
        self.assertEqual((res["filled_count"], res["skipped_count"], res["valid_count"], res["error_count"]), (3, 1, 3, 0))
        self.assertFalse(all_keys(res) & FORBIDDEN_KEYS, f"预览返回泄露敏感字段：{all_keys(res) & FORBIDDEN_KEYS}")

        got = [(r["row"], r["src_line"], r["product"], r["unit"], r["qty"], r["max_qty"], r["gift"]) for r in res["rows"]]
        self.assertEqual(
            got,
            [
                (3, 1, self.p1, "瓶", "2", "3", False),
                (5, 3, self.p1, "箱", "0.5", "2", False),
                (6, 4, self.p_formula, "瓶", "1", "2", False),
            ],
        )
        self.assertEqual(res["rows"][0]["code"], "00007")
        self.assertEqual(res["rows"][0]["barcode"], "0069012345678")
        self.assertEqual(res["rows"][2]["name"], "=SUM(A1:A2)")

        # 仅含 4 个必填列的精简工作簿 + 夹杂空行和示例行同样可通过
        minimal = make_xlsx(
            ("原小票号*", "原单行号*", "原单单位*", "本次退货数量*"),
            (sale["no"], 2, "瓶", 1),
            (None, None, None, None),
            (sale["no"], 1, "瓶", SAMPLE),
            (sale["no"], 1, "瓶", ""),
        )
        min_res = self.preview(s, sale["id"], minimal)
        self.assertTrue(min_res["ok"], min_res)
        self.assertEqual([(r["src_line"], r["qty"], r["gift"]) for r in min_res["rows"]], [(2, "1", True)])
        self.assertEqual(self.snapshot(), before)

        # 用预览结果走通真实的核算退款与提交退货
        ret_lines = [{"src_line": r["src_line"], "qty": r["qty"]} for r in res["rows"]]
        q, ret = self.return_sale(sale["id"], ret_lines, fund="微信", note="表格导入退货")
        self.assertGreater(D(q["paid"]), 0)
        self.assertLess(D(q["points"]), 0)
        self.assertEqual(ret["status"], "done")
        check(self, s.id)

        # 再次下载模板：剩余可退数量实时扣减
        _, _, data_after = read_book(self.template_resp(s, sale["id"]).content)
        idx = {h: i for i, h in enumerate(data_after[1])}
        left_map = {int(num_cell(r[idx["原单行号*"]])): num_cell(r[idx["可退数量"]]) for r in data_after[2:]}
        self.assertEqual(left_map, {1: D("1"), 2: D("1"), 3: D("1.5"), 4: D("1")})

        # 全部退清后，下载模板与预览导入均被 409 拒绝
        self.return_sale(sale["id"], [
            {"src_line": 1, "qty": "1"},
            {"src_line": 2, "qty": "1"},
            {"src_line": 3, "qty": "1.5"},
            {"src_line": 4, "qty": "1"},
        ])
        self.refused(409, "全部退完", self.template_resp, s, sale["id"])
        self.refused(409, "全部退完", self.preview, s, sale["id"], buf.getvalue())
        check(self, s.id)

    def test_error_rows_formulas_duplicates_wrong_ticket_inactive_and_limits(self):
        """错误行、重复行、跨小票、错单位、错商品、超余量、已退完、停用商品、公式与异常文件整批拦截，绝不部分通过或写库。"""
        s = self.s
        p_off = s.product(
            "待停用饮料",
            code="OFF01",
            barcode="0690999999991",
            unit="瓶",
            buy_price="2",
            trade_price="3",
            retail_price="4",
            opening=[{"warehouse": s.wh, "qty": "2", "price": "2"}],
        )
        sale1 = self.checkout(
            lines=[
                dict(product=self.p1, qty="3", price="2.50"),
                dict(product=self.p1, unit="箱", qty="1", price="28.00"),
                dict(product=self.p2, qty="2", price="3.33"),
                dict(product=p_off, qty="2", price="4.00"),
            ],
            paid="50.16",
        )
        sale2 = self.checkout(lines=[dict(product=self.p1, qty="2", price="2.50")], paid="5.00")
        # 退完 sale1 的第 3 行（绿茶），并停用已售空的待停用饮料（stock=0）
        self.return_sale(sale1["id"], [dict(src_line=3, qty="2")])
        s.put(f"/products/{p_off}", {"name": "待停用饮料", "code": "OFF01", "barcode": "0690999999991", "unit": "瓶", "retail_price": "4", "active": False})

        before = self.snapshot()

        # 1) 汇总各类数据错误行：有任意错误时 ok=False 且 rows=[]
        head = ("原小票号*", "原单行号*", "商品编号", "条码", "商品名称", "原单单位*", "赠品", "本次退货数量*")
        raw_bad = make_xlsx(
            head,
            (sale1["no"], 1, "00007", "0069012345678", "山泉水", "瓶", "", 1),           # 第 2 行：合格
            (sale1["no"], 1, "00007", "0069012345678", "山泉水", "瓶", "", 1),           # 第 3 行：重复原单行号
            (sale2["no"], 1, "00007", "0069012345678", "山泉水", "瓶", "", 1),           # 第 4 行：其他小票
            (sale1["no"], 99, "", "", "", "瓶", "", 1),                                  # 第 5 行：行号不存在
            (sale1["no"], "1.5", "", "", "", "瓶", "", 1),                               # 第 6 行：行号非整数
            (sale1["no"], 2, "00007", "", "山泉水", "瓶", "", 1),                        # 第 7 行：单位与原单箱不一致
            (sale1["no"], 2, "00008", "", "绿茶", "箱", "", 1),                          # 第 8 行：编号/名称与原单行商品不一致
            (sale1["no"], 2, "00007", "", "山泉水", "箱", "是", 1),                      # 第 9 行：赠品标记不一致
            (sale1["no"], 2, "", "", "", "箱", "", "1.5"),                               # 第 10 行：超过剩余可退数 1
            (sale1["no"], 3, "", "", "", "瓶", "", 1),                                   # 第 11 行：原单第 3 行已全部退完
            (sale1["no"], 4, "OFF01", "", "待停用饮料", "瓶", "", 1),                    # 第 12 行：原单商品已停用
            (sale1["no"], 2, "", "", "", "箱", "", 0),                                   # 第 13 行：数量为 0
            (sale1["no"], 2, "", "", "", "箱", "", -1),                                  # 第 14 行：负数数量
            (sale1["no"], 2, "", "", "", "箱", "", "0.1234567"),                         # 第 15 行：超过 6 位小数
            (sale1["no"], 2, "", "", "", "箱", "", "1e1"),                               # 第 16 行：科学计数法
            (sale1["no"], 2, "", "", "", "箱", "", "=1+1"),                              # 第 17 行：文本公式
            ("", 2, "", "", "", "", "", 1),                                              # 第 18 行：缺失小票号与单位
            (sale1["no"], 2, 7, "", "山泉水", "箱", "", 1),                              # 第 19 行：编号丢前导零
        )
        res = self.preview(s, sale1["id"], raw_bad)
        self.assertFalse(res["ok"])
        self.assertEqual(res["rows"], [])
        by_row = {}
        for err in res["errors"]:
            by_row.setdefault(err["row"], []).append(err["message"])

        self.assertNotIn(2, by_row)
        self.assertIn("重复", " ".join(by_row[3]))
        self.assertIn("第 2 行", " ".join(by_row[3]))
        self.assertIn("不一致", " ".join(by_row[4]))
        self.assertIn("不存在", " ".join(by_row[5]))
        self.assertIn("整数", " ".join(by_row[6]))
        self.assertIn("箱", " ".join(by_row[7]))
        self.assertIn("商品编号", " ".join(by_row[8]))
        self.assertIn("商品名称", " ".join(by_row[8]))
        self.assertIn("赠品", " ".join(by_row[9]))
        self.assertIn("超过", " ".join(by_row[10]))
        self.assertIn("已全部退完", " ".join(by_row[11]))
        self.assertIn("已停用", " ".join(by_row[12]))
        self.assertIn("大于 0", " ".join(by_row[13]))
        self.assertIn("负数", " ".join(by_row[14]))
        self.assertIn("6 位小数", " ".join(by_row[15]))
        self.assertIn("科学计数法", " ".join(by_row[16]))
        self.assertIn("公式", " ".join(by_row[17]))
        self.assertIn("没有填", " ".join(by_row[18]))
        self.assertIn("前导零", " ".join(by_row[19]))

        # 2) 用另一张小票的未填模板直接上传给 sale1 -> 立即指出小票号不一致
        tpl2 = self.template_resp(s, sale2["id"]).content
        res_wrong_tpl = self.preview(s, sale1["id"], tpl2)
        self.assertFalse(res_wrong_tpl["ok"])
        self.assertEqual(res_wrong_tpl["rows"], [])
        self.assertIn(sale2["no"], res_wrong_tpl["errors"][0]["message"])

        # 3) 真实 Excel 公式单元格 / 数组公式 / 错误值 -> 422 拒绝
        wb_f = Workbook()
        ws_f = wb_f.active
        ws_f.append(["原小票号*", "原单行号*", "原单单位*", "本次退货数量*"])
        ws_f.append([sale1["no"], 1, "瓶", "=1+1"])
        b_f = io.BytesIO()
        wb_f.save(b_f)
        self.refused(422, "公式", self.preview, s, sale1["id"], b_f.getvalue())

        wb_arr = Workbook()
        ws_arr = wb_arr.active
        ws_arr.append(["原小票号*", "原单行号*", "原单单位*", "本次退货数量*"])
        ws_arr.append([sale1["no"], 1, "瓶", 1])
        ws_arr["D2"] = ArrayFormula("D2", "=1+1")
        b_arr = io.BytesIO()
        wb_arr.save(b_arr)
        self.refused(422, "公式", self.preview, s, sale1["id"], b_arr.getvalue())

        # 4) 多工作表、未识别列、缺表头、重复表头、坏文件、超限、压缩炸弹
        wb_multi = Workbook()
        wb_multi.active.append(["原小票号*", "原单行号*", "原单单位*", "本次退货数量*"])
        wb_multi.active.append([sale1["no"], 1, "瓶", 1])
        wb_multi.create_sheet().append([sale1["no"], 2, "箱", 1])
        b_multi = io.BytesIO()
        wb_multi.save(b_multi)
        self.refused(422, "一张工作表", self.preview, s, sale1["id"], b_multi.getvalue())

        self.refused(422, "未识别", self.preview, s, sale1["id"], make_xlsx(("原小票号*", "原单行号*", "原单单位*", "本次退货数量*", "额外列"), (sale1["no"], 1, "瓶", 1, "x")))
        self.refused(422, "找不到表头", self.preview, s, sale1["id"], make_xlsx(("原小票号*", "原单行号*", "本次退货数量*"), (sale1["no"], 1, 1)))
        self.refused(422, "重复", self.preview, s, sale1["id"], make_xlsx(("原小票号*", "原单行号*", "原单单位*", "本次退货数量*", "退货数量"), (sale1["no"], 1, "瓶", 1, 1)))
        self.refused(415, "打不开", self.preview, s, sale1["id"], b"not-xlsx")
        self.refused(415, "打不开", self.preview, s, sale1["id"], b"")
        self.refused(413, "文件太大", self.preview, s, sale1["id"], b"0" * (8 * 1024 * 1024 + 1))
        self.refused(413, "文件太大", self.preview, s, sale1["id"], make_zip_bomb())
        self.refused(413, "5000", self.preview, s, sale1["id"], make_xlsx(("原小票号*", "原单行号*", "原单单位*", "本次退货数量*"), *[(sale1["no"], 1, "瓶", 1)] * 5001))
        self.assertEqual(self.snapshot(), before)

        # 5) 失效原单：非零售销售单、零售退货单、兑换单、作废小票、不存在或非法 src
        wholesale = s.doc("sale", [(self.p1, 2, "2.00")], party=self.c1)
        draft_sale = s.doc("sale", [(self.p1, 2, "2.00")], party=self.c1, approve=False)
        _, ret_ticket = self.return_sale(sale2["id"], [dict(src_line=1, qty="1")])
        void_sale = self.checkout(lines=[dict(product=self.p1, qty="1", price="2.50")], paid="2.50")
        s.act(void_sale["id"], "void")
        ex_doc = s.doc("stock_out", [(self.p1, 1)], reason="gift")
        db_rows(
            "INSERT INTO retail_ticket(company, doc, party, kind, points, line_points, native, hash) "
            "VALUES ($1, $2, $3, 'exchange', -1, '{}', false, 'ex-ri')",
            s.id, ex_doc, self.c1,
        )
        before_invalid = self.snapshot()
        valid_xlsx = make_xlsx(("原小票号*", "原单行号*", "原单单位*", "本次退货数量*"), (sale1["no"], 1, "瓶", 1))
        for bad_src in (wholesale, draft_sale, ret_ticket["id"], void_sale["id"], ex_doc):
            self.refused(409, "零售", self.template_resp, s, bad_src)
            self.refused(409, "零售", self.preview, s, bad_src, valid_xlsx)
        self.refused(404, "找不到", self.template_resp, s, 99999999)
        self.refused(404, "找不到", self.preview, s, 99999999, valid_xlsx)
        self.refused(422, "", self.template_resp, s, 0)
        self.refused(422, "", self.preview, s, 0, valid_xlsx)
        self.assertEqual(self.snapshot(), before_invalid)

        # 全部只读，验证无账务错误
        check(self, s.id)

    def test_permissions_scope_and_direct_call_guard(self):
        """校验 sale.view+sale.edit、仅本人、授权仓、空仓、停用员工、成本保密及直接函数调用入口权限。"""
        s = self.s
        boss_wh1 = self.checkout(party=self.c1, warehouse=s.wh, lines=[dict(product=self.p1, qty="2", price="2.50")], paid="5.00")
        boss_wh2 = self.checkout(party=self.c1, warehouse=self.wh2, lines=[dict(product=self.p1, qty="2", price="2.50")], paid="5.00")

        valid_wh1 = make_xlsx(("原小票号*", "原单行号*", "原单单位*", "本次退货数量*"), (boss_wh1["no"], 1, "瓶", 1))
        valid_wh2 = make_xlsx(("原小票号*", "原单行号*", "原单单位*", "本次退货数量*"), (boss_wh2["no"], 1, "瓶", 1))

        def disable(who: Client, role: str):
            s.put(f"/members/{who.account}", {"name": role, "role": role, "active": False})

        # 1) 未登录与缺权限（buyer/keeper/finance/仅 sale.edit）全部拒绝
        self.refused(401, "请先登录", self.template_resp, Client(), boss_wh1["id"])
        self.refused(401, "请先登录", self.preview, Client(), boss_wh1["id"], valid_wh1)

        for role, kw in (
            ("buyer", {}),
            ("keeper", {}),
            ("finance", {}),
            ("sales", {"perms": ["sale.edit"], "own_only": False}),
            ("sales", {"perms": ["sale.view"], "own_only": False}),
        ):
            u = s.staff(role, **kw)
            self.refused(403, "权限", self.template_resp, u, boss_wh1["id"])
            self.refused(403, "权限", self.preview, u, boss_wh1["id"], valid_wh1)
            disable(u, role)

        # 2) 仅本人销售员：可操作自己的小票且绝不泄露金额/成本；不能操作老板或同事的小票
        sales1 = s.staff("sales", perms=["sale.view", "sale.edit"], own_only=True)
        sales2 = s.staff("sales", perms=["sale.view", "sale.edit"], own_only=True)
        own_ticket = self.checkout(who=sales1, party=self.c1, warehouse=s.wh, lines=[dict(product=self.p1, qty="2", price="2.50")], paid="5.00")
        own_xlsx = make_xlsx(("原小票号*", "原单行号*", "原单单位*", "本次退货数量*"), (own_ticket["no"], 1, "瓶", 1))

        own_tpl = self.template_resp(sales1, own_ticket["id"])
        _, _, own_rows = read_book(own_tpl.content)
        self.assertNotRegex(str(own_rows), "成本|进价|毛利|单价|金额|实收|实退|优惠")
        own_prev = self.preview(sales1, own_ticket["id"], own_xlsx)
        self.assertTrue(own_prev["ok"])
        self.assertFalse(all_keys(own_prev) & FORBIDDEN_KEYS)

        self.refused(403, "不是你经手的", self.template_resp, sales1, boss_wh1["id"])
        self.refused(403, "不是你经手的", self.preview, sales1, boss_wh1["id"], valid_wh1)
        self.refused(403, "不是你经手的", self.template_resp, sales2, own_ticket["id"])
        self.refused(403, "不是你经手的", self.preview, sales2, own_ticket["id"], own_xlsx)

        # 停用后立即拒绝
        disable(sales1, "sales")
        self.refused(403, "已停用", self.template_resp, sales1, own_ticket["id"])
        self.refused(403, "已停用", self.preview, sales1, own_ticket["id"], own_xlsx)
        disable(sales2, "sales")

        # 3) 授权仓库与空仓库列表
        branch = s.staff("manager", warehouses=[self.wh2])
        self.assertTrue(self.preview(branch, boss_wh2["id"], valid_wh2)["ok"])
        self.template_resp(branch, boss_wh2["id"])
        self.refused(403, "仓库不在你的范围内", self.template_resp, branch, boss_wh1["id"])
        self.refused(403, "仓库不在你的范围内", self.preview, branch, boss_wh1["id"], valid_wh1)
        disable(branch, "manager")

        empty_wh = s.staff("manager", warehouses=[])
        self.refused(403, "仓库不在你的范围内", self.template_resp, empty_wh, boss_wh1["id"])
        self.refused(403, "仓库不在你的范围内", self.preview, empty_wh, boss_wh1["id"], valid_wh1)
        disable(empty_wh, "manager")

        # 4) 绕过 @route 直接调用处理函数仍显式核对 sale.view + sale.edit
        from erp.return_import import preview as direct_preview, template as direct_template
        from erp.rules import Stop

        class ViewOnlyWork:
            def need(self, *perms):
                if "sale.edit" in perms:
                    raise Stop(403, "缺少 sale.edit")

        with self.assertRaises(Stop) as e1:
            asyncio.run(direct_template(ViewOnlyWork(), src=boss_wh1["id"]))
        self.assertEqual(e1.exception.status, 403)
        with self.assertRaises(Stop) as e2:
            asyncio.run(direct_preview(ViewOnlyWork(), request=None, src=boss_wh1["id"]))
        self.assertEqual(e2.exception.status, 403)
        check(self, s.id)

    def test_cross_company_concurrency_and_no_write_lock(self):
        """跨企业隔离、兼职切换、并发模板/预览、无原单写锁，以及并发退货后预览即时反映余量。"""
        a = self.s
        b = Shop("蓝海商贸")
        b_cust = b.party("customer", "乙客户")
        b_prod = b.product(
            "乙商品",
            code="00007",
            barcode="0069012345678",
            unit="瓶",
            retail_price="9.00",
            opening=[{"warehouse": b.wh, "qty": "50", "price": "3.00"}],
        )

        ta = self.checkout(party=self.c1, warehouse=a.wh, lines=[dict(product=self.p1, qty="3", price="2.50")], paid="7.50")
        tb = b.post(
            "/retail/checkout",
            dict(
                key=uuid.uuid4().hex,
                type="sale",
                party=b_cust,
                warehouse=b.wh,
                lines=[dict(product=b_prod, qty="4", price="9.00")],
                discount="0",
                paid="36.00",
                paid_fund=b.funds["现金"],
            ),
        )
        raw_a = make_xlsx(("原小票号*", "原单行号*", "原单单位*", "本次退货数量*"), (ta["no"], 1, "瓶", 2))
        raw_b = make_xlsx(("原小票号*", "原单行号*", "原单单位*", "本次退货数量*"), (tb["no"], 1, "瓶", 3))

        # 1) 跨企业隔离
        self.refused(404, "找不到", self.template_resp, b, ta["id"])
        self.refused(404, "找不到", self.preview, b, ta["id"], raw_a)
        self.refused(404, "找不到", self.template_resp, a, tb["id"])
        self.refused(404, "找不到", self.preview, a, tb["id"], raw_b)

        # 兼职员工切企业后只看当前企业
        mgr = a.staff("manager")
        code = b.post("/members", {"phone": mgr.phone, "name": "兼职店长", "role": "manager"})["code"]
        mgr.post("/join", {"company": b.id, "code": code, "password": "onlyme123"})
        mgr = Client().login(mgr.phone, "onlyme123")
        mgr.post("/choose", {"company": a.id})
        self.assertTrue(self.preview(mgr, ta["id"], raw_a)["ok"])
        self.refused(404, "找不到", self.preview, mgr, tb["id"], raw_b)
        mgr.post("/choose", {"company": b.id})
        self.assertTrue(self.preview(mgr, tb["id"], raw_b)["ok"])
        self.refused(404, "找不到", self.preview, mgr, ta["id"], raw_a)

        # 2) 纯查询不对原单加写锁：数据库事务持有原单 FOR UPDATE 时，模板与预览依然无阻塞立刻完成
        locked = threading.Event()
        release = threading.Event()
        lock_errors = []

        def hold_doc_lock():
            async def run():
                import asyncpg
                conn = await asyncpg.connect(DB.url("postgres", "biz0"))
                try:
                    async with conn.transaction():
                        await conn.fetchval("SELECT id FROM doc WHERE id = $1 FOR UPDATE", ta["id"])
                        locked.set()
                        await asyncio.to_thread(release.wait, 10)
                finally:
                    await conn.close()

            try:
                asyncio.run(run())
            except Exception as exc:
                lock_errors.append(exc)
                locked.set()

        holder = threading.Thread(target=hold_doc_lock, daemon=True)
        holder.start()
        self.assertTrue(locked.wait(5), "未能拿到原单行锁")
        try:
            t0 = time.monotonic()
            tpl_during_lock = self.template_resp(a, ta["id"])
            prev_during_lock = self.preview(a, ta["id"], raw_a)
            elapsed = time.monotonic() - t0
            self.assertLess(elapsed, 4.0, f"纯查询疑似等待了原单写锁，耗时 {elapsed:.2f}s")
            self.assertEqual(tpl_during_lock.headers["content-type"], XLSX)
            self.assertTrue(prev_during_lock["ok"])
        finally:
            release.set()
            holder.join(5)
        self.assertEqual(lock_errors, [])

        # 3) 多线程并发模板与预览，两家企业互不串数且零写库
        before_a = self.snapshot(a.id)
        before_b = self.snapshot(b.id)
        with ThreadPoolExecutor(6) as pool:
            futs = [
                pool.submit(self.template_resp, a, ta["id"]),
                pool.submit(self.preview, a, ta["id"], raw_a),
                pool.submit(self.template_resp, b, tb["id"]),
                pool.submit(self.preview, b, tb["id"], raw_b),
                pool.submit(self.preview, a, ta["id"], raw_a),
                pool.submit(self.preview, b, tb["id"], raw_b),
            ]
            results = [f.result() for f in futs]

        self.assertIn(ta["no"], str(read_book(results[0].content)[2]))
        self.assertEqual((results[1]["rows"][0]["product"], results[1]["rows"][0]["qty"]), (self.p1, "2"))
        self.assertIn(tb["no"], str(read_book(results[2].content)[2]))
        self.assertEqual((results[3]["rows"][0]["product"], results[3]["rows"][0]["qty"]), (b_prod, "3"))
        self.assertEqual(results[4]["rows"][0]["product"], self.p1)
        self.assertEqual(results[5]["rows"][0]["product"], b_prod)
        self.assertEqual(self.snapshot(a.id), before_a)
        self.assertEqual(self.snapshot(b.id), before_b)

        # 4) 并发预览与真实退货同时进行不死锁，退货生效后原全量表格立即被判超余量
        raw_full = make_xlsx(("原小票号*", "原单行号*", "原单单位*", "本次退货数量*"), (ta["no"], 1, "瓶", 3))
        with ThreadPoolExecutor(4) as pool:
            f_ret = pool.submit(self.return_sale, ta["id"], [dict(src_line=1, qty="2")])
            f_prevs = [pool.submit(self.preview, a, ta["id"], raw_full) for _ in range(3)]
            f_ret.result()
            for fp in f_prevs:
                r = fp.result()
                self.assertIn("ok", r)

        after_prev = self.preview(a, ta["id"], raw_full)
        self.assertFalse(after_prev["ok"])
        self.assertEqual(after_prev["rows"], [])
        self.assertIn("超过", after_prev["errors"][0]["message"])

        check(self, a.id)
        check(self, b.id)


if __name__ == "__main__":
    unittest.main()
