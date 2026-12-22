"""开单页 Excel 商品行导入：模板下载、只读预览校验、权限、成本隔离与跨企业隔离。"""
import io
import unittest
import zipfile
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote

from openpyxl import Workbook, load_workbook
from openpyxl.worksheet.formula import ArrayFormula

from .support import Client, D, Fail, Shop, check, rows as db_rows
from erp.sheets import SAMPLE  # 要排在 support 后面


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
    """构造压缩体积很小但解压后超过 200 MB 的恶意压缩包。"""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("xl/worksheets/sheet1.xml", b"0" * size_bytes)
    return buf.getvalue()


class LineImportTest(unittest.TestCase):
    def refused(self, status, words, fn, *a, **k):
        with self.assertRaises(Fail) as e:
            fn(*a, **k)
        self.assertEqual(e.exception.status, status, e.exception)
        if words:
            self.assertIn(words, e.exception.body["error"])
        return e.exception

    def preview(self, client: Client, content: bytes, **params):
        return client.call("POST", "/line-import/preview", params={k: v for k, v in params.items() if v is not None}, content=content)

    def template_resp(self, client: Client, **params):
        r = client.http.get("/line-import/template", params={k: v for k, v in params.items() if v is not None})
        if r.status_code >= 400:
            raise Fail(r)
        return r

    def test_template_download_and_contract(self):
        """模板接口声明真实 XLSX 响应、按类型和权限决定单价列，未改示例不能直接通过，改掉示例可回导。"""
        from erp.main import app

        op = app.openapi()["paths"]["/api/line-import/template"]["get"]
        content = op["responses"]["200"]["content"]
        self.assertEqual(list(content), ["application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"])
        self.assertEqual(next(iter(content.values()))["schema"]["format"], "binary")

        s = Shop("模板测试")
        p = s.product("矿泉水", code="00001", trade_price="2.5", retail_price="3", buy_price="1.5")

        # 老板下载通用模板与销售/进货模板包含单价列，调拨/盘点不含单价列
        for doc_type, expect_price, title in (
            (None, True, "开单商品导入模板"),
            ("sale", True, "销售单商品导入模板"),
            ("purchase", True, "进货单商品导入模板"),
            ("transfer", False, "调拨单商品导入模板"),
            ("count", False, "盘点单商品导入模板"),
        ):
            resp = self.template_resp(s, type=doc_type)
            self.assertEqual(resp.headers["content-type"], "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
            self.assertIn(f"filename*=UTF-8''{quote(title)}.xlsx", resp.headers["content-disposition"])
            wb = load_workbook(io.BytesIO(resp.content))
            ws = wb.active
            head = [c.value for c in ws[2]]
            self.assertIn("商品编号或条码*", head)
            self.assertIn("数量*", head)
            self.assertEqual("单价" in head, expect_price, doc_type)
            self.assertEqual(ws["A3"].value, "00001")
            self.assertEqual(ws["A3"].data_type, "s")
            self.assertEqual(ws.cell(row=3, column=len(head)).value, SAMPLE)

        # 未修改示例直接预览：跳过示例行 -> 422 表格里没有数据
        raw = self.template_resp(s, type="sale").content
        self.refused(422, "没有数据", self.preview, s, raw, type="sale", warehouse=s.wh)

        # 改掉示例备注后可直接通过预览
        wb = load_workbook(io.BytesIO(raw))
        ws = wb.active
        ws.cell(row=3, column=5).value = "模板回导"
        buf = io.BytesIO()
        wb.save(buf)
        res = self.preview(s, buf.getvalue(), type="sale", warehouse=s.wh, party=s.walkin)
        self.assertTrue(res["ok"])
        self.assertEqual(len(res["rows"]), 1)
        self.assertEqual(res["rows"][0]["product"]["id"], p)
        self.assertEqual(res["rows"][0]["qty"], "2")
        self.assertIsNone(res["rows"][0].get("price"))
        self.assertEqual(res["rows"][0]["note"], "模板回导")

        # 权限裁剪：销售员无改价权下载 sale 模板不含单价列；店长无成本权下载 purchase 模板不含单价列
        seller = s.staff("sales")
        manager = s.staff("manager")
        finance = s.staff("finance")
        wb_s = load_workbook(io.BytesIO(self.template_resp(seller, type="sale").content))
        self.assertNotIn("单价", [c.value for c in wb_s.active[2]])
        wb_m = load_workbook(io.BytesIO(self.template_resp(manager, type="purchase").content))
        self.assertNotIn("单价", [c.value for c in wb_m.active[2]])

        # 权限拒绝
        self.refused(401, "请先登录", self.template_resp, Client(), type="sale")
        self.refused(403, "开进货单", self.template_resp, seller, type="purchase")
        self.refused(403, "开销售单", self.template_resp, finance)
        self.refused(422, "没有这种单据", self.template_resp, s, type="debt")
        self.refused(422, "没有这种单据", self.template_resp, s, type="nope")

    def test_exact_match_units_prices_and_readonly(self):
        """按编号/条码精确匹配基本单位与大单位，留空单价不冒充零，返回完整商品信息且绝不改库。"""
        s = Shop("匹配测试")
        wh2 = s.warehouse("二仓")
        cust = s.party("customer", "王记超市", level="trade")
        sup = s.party("supplier", "总代理")
        p1 = s.product(
            "可乐",
            code="00001",
            barcode="0690000000001",
            unit="瓶",
            buy_price="2",
            trade_price="3",
            retail_price="4",
            units=[
                {"name": "提", "factor": "6", "barcode": "", "buy_price": "11.5", "trade_price": "17", "retail_price": "22"},
                {"name": "箱", "factor": "12", "barcode": "0790000000001", "buy_price": "22", "trade_price": "33", "retail_price": "42"},
            ],
        )
        p2 = s.product("雪碧", code="SP-02", barcode="6921168509256", unit="瓶", buy_price="2.1", trade_price="3.2", retail_price="4.2")
        s.doc("purchase", [(p1, 100, "2"), (p2, 20, "2.1")], party=sup)
        s.doc("transfer", [(p1, 15)], to_warehouse=wh2)
        s.doc("sale", [(p2, 2, "3.1")], party=cust)

        # 给王记超市配客户等级价
        tier = s.post("/customer-prices/tiers", {"name": "大客户"})["id"]
        s.put(f"/customer-prices/customers/{cust}", {"tier": tier})
        s.put(f"/customer-prices/tiers/{tier}/items", {"items": [{"product": p1, "price": "2.8", "mode": "price"}]})

        # 记录预览前库内各表行数，验证预览绝不改库或写日志
        def snapshot():
            return tuple(
                db_rows(f"SELECT count(*) FROM {tbl} WHERE company = $1", s.id)[0][0]
                for tbl in ("doc", "doc_line", "stock_move", "party_move", "fund_move", "log", "product", "party")
            )

        before = snapshot()

        # 1) 合并列：文本前导零编号、同商品不同单位（瓶+箱+提）、大单位条码自动带大单位、数字13位条码、留空单价/显式0/显式单价
        raw = make_xlsx(
            ("商品编号或条码*", "数量*", "单位", "单价", "备注"),
            ("00001", 3, "", "", "基本单位留空价"),
            ("0790000000001", "2.5", "", "31.5", "大单位条码自动带箱"),
            ("0690000000001", 1, "提", "0", "显式零元单价"),
            (6921168509256, 4, "", "", "13位数字条码"),
        )
        res = self.preview(s, raw, type="sale", warehouse=s.wh, party=cust)
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["errors"], [])
        self.assertEqual(res["total"], 4)
        self.assertEqual(len(res["rows"]), 4)

        r0, r1, r2, r3 = res["rows"]
        self.assertEqual((r0["row"], r0["product"]["id"], r0["unit"], r0["qty"], r0.get("price"), r0["note"]), (2, p1, "瓶", "3", None, "基本单位留空价"))
        self.assertEqual((r1["row"], r1["product"]["id"], r1["unit"], r1["qty"], r1.get("price"), r1["note"]), (3, p1, "箱", "2.5", "31.5", "大单位条码自动带箱"))
        self.assertEqual((r2["row"], r2["product"]["id"], r2["unit"], r2["qty"], r2.get("price"), r2["note"]), (4, p1, "提", "1", "0", "显式零元单价"))
        self.assertEqual((r3["row"], r3["product"]["id"], r3["unit"], r3["qty"], r3.get("price"), r3["note"]), (5, p2, "瓶", "4", None, "13位数字条码"))

        # 验证 product 信息包含当前仓库库存、等级价、上次成交价
        self.assertEqual(D(r0["product"]["stock"]), D("85"))
        self.assertEqual(D(r0["product"]["tier_price"]["瓶"]["price"]), D("2.8"))
        self.assertEqual(D(r3["product"]["last_price"]["瓶"]), D("3.1"))

        # 切换到二仓预览：stock 反映二仓库存 15
        res_wh2 = self.preview(s, raw, type="sale", warehouse=wh2, party=cust)
        self.assertTrue(res_wh2["ok"])
        self.assertEqual(D(res_wh2["rows"][0]["product"]["stock"]), D("15"))

        # 2) 分列（商品编号 + 条码）同样支持精确匹配
        raw_split = make_xlsx(
            ("商品编号", "条码", "单位", "数量*", "单价", "行备注"),
            ("00001", "", "", 2, "", "只填编号"),
            ("", "0790000000001", "", 1, "", "只填大单位条码"),
            ("SP-02", "6921168509256", "瓶", 3, "3.5", "编号条码一致"),
        )
        res_split = self.preview(s, raw_split, type="sale_order", warehouse=s.wh, party=cust)
        self.assertTrue(res_split["ok"], res_split)
        self.assertEqual([(x["product"]["id"], x["unit"], x["qty"], x.get("price")) for x in res_split["rows"]], [
            (p1, "瓶", "2", None),
            (p1, "箱", "1", None),
            (p2, "瓶", "3", "3.5"),
        ])

        # 确认预览全程零写库
        self.assertEqual(snapshot(), before)

        # 用预览结果走通实际开单（留空单价按等级价/上次成交价带出），核对全套总账不变式
        doc_lines = []
        for row in res["rows"]:
            prod, unit = row["product"], row["unit"]
            if row.get("price") is not None:
                price, rate = row["price"], "100"
            elif prod.get("tier_price", {}).get(unit):
                price, rate = prod["tier_price"][unit]["price"], prod["tier_price"][unit]["rate"]
            elif prod.get("last_price", {}).get(unit):
                price, rate = prod["last_price"][unit], "100"
            else:
                price, rate = prod["trade_price"], "100"
            doc_lines.append({"product": prod["id"], "unit": unit, "qty": row["qty"], "price": price, "rate": rate, "note": row["note"]})
        s.doc("sale", doc_lines, party=cust)
        check(self, s.id)

    def test_leading_zeros_formulas_duplicates_ambiguity_inactive_invalid(self):
        """前导零、公式、重复、歧义、停用商品、各类非法行都必须指出准确行号且整批不可部分提交。"""
        s = Shop("异常核对")
        p1 = s.product(
            "零头水",
            code="00001",
            barcode="0690000000001",
            unit="瓶",
            trade_price="5",
            units=[{"name": "箱", "factor": "12", "barcode": "0790000000001"}],
        )
        p_off = s.product("停用茶", code="OFF01", unit="瓶", trade_price="6")
        s.put(f"/products/{p_off}", {"name": "停用茶", "code": "OFF01", "unit": "瓶", "trade_price": "6", "active": False})
        # 制造编号与另一商品条码冲突的歧义场景，以及自身编号与自身大单位条码相同的歧义场景
        s.product("冲突甲", code="888888", unit="瓶", trade_price="5")
        s.product("冲突乙", code="C2", barcode="888888", unit="瓶", trade_price="5")
        p_self = s.product("自冲突", code="777777", unit="瓶", trade_price="5", units=[{"name": "箱", "factor": "10", "barcode": "777777"}])

        wb = Workbook()
        ws = wb.active
        ws.append(["商品编号或条码*", "数量*", "单位", "单价", "备注", "额外列"])  # 第 1 行：表头
        ws.append(["00001", 2, "", "", "合格行", ""])                               # 第 2 行：合格
        ws.append([None, None, None, None, None, None])                             # 第 3 行：空行跳过
        ws.append([1, 2, "", "", "前导零被去掉", ""])                                # 第 4 行：前导零丢失
        ws.append([1, 2, "", "", "数字补零格式", ""])                                # 第 5 行：number_format="00000"
        ws.append(["OFF01", 1, "", "", "停用商品", ""])                             # 第 6 行：停用商品
        ws.append(["888888", 1, "", "", "歧义编码", ""])                            # 第 7 行：歧义
        ws.append(["0790000000001", 1, "瓶", "", "大单位条码配错单位", ""])          # 第 8 行：大单位条码与单位冲突
        ws.append(["0690000000001", 3, "瓶", "", "同商品同单位重复", ""])            # 第 9 行：与第 2 行重复
        ws.append(["00001", "=1+1", "", "", "数量公式", ""])                        # 第 10 行：数量公式
        ws.append(["00001", 1, "箱", "=2*5", "单价公式", ""])                       # 第 11 行：单价公式
        ws.append(["00001", 1, "箱", "", "=HYPERLINK(\"x\")", ""])                  # 第 12 行：备注公式
        ws.append(["00001", 0, "箱", "", "非盘点数量为0", ""])                      # 第 13 行：qty=0
        ws.append(["00001", "1.1234567", "箱", "1.12345", "小数超位", ""])          # 第 14 行：小数位超限
        ws.append(["00001", 1, "打", "-2", "x" * 201, ""])                          # 第 15 行：单位不存在、负单价、备注超长
        ws.append([None, None, None, None, None, "漏填核心列"])                      # 第 16 行：额外列有内容但未填核心列（不能漏行）
        ws.append([6.901234567890123e15, True, "", "#REF!", "", ""])               # 第 17 行：精度丢失、布尔、错误值
        ws["A2"].data_type = "s"
        ws["A5"].number_format = "00000"
        ws["A8"].data_type = "s"
        ws["A9"].data_type = "s"
        ws["B12"] = ArrayFormula("B12", "=1+2")
        buf = io.BytesIO()
        wb.save(buf)

        res = self.preview(s, buf.getvalue(), type="sale", warehouse=s.wh)
        self.assertFalse(res["ok"])
        self.assertEqual(res["rows"], [])  # 有任何错误时绝不返回可应用行，避免部分提交或带入禁令商品
        by_row = {}
        for err in res["errors"]:
            by_row.setdefault(err["row"], []).append(err["message"])

        self.assertNotIn(2, by_row)
        self.assertNotIn(3, by_row)
        self.assertIn("前导零", " ".join(by_row[4]))
        self.assertIn("前导零", " ".join(by_row[5]))
        self.assertIn("已停用", " ".join(by_row[6]))
        self.assertIn("歧义", " ".join(by_row[7]))
        self.assertIn("箱", " ".join(by_row[8]))
        self.assertIn("重复", " ".join(by_row[9]))
        self.assertIn("第 2 行", " ".join(by_row[9]))
        self.assertIn("公式", " ".join(by_row[10]))
        self.assertIn("公式", " ".join(by_row[11]))
        self.assertIn("公式", " ".join(by_row[12]))
        self.assertIn("大于 0", " ".join(by_row[13]))
        self.assertIn("6 位小数", " ".join(by_row[14]))
        self.assertIn("4 位小数", " ".join(by_row[14]))
        self.assertIn("没有“打”", " ".join(by_row[15]))
        self.assertIn("负数", " ".join(by_row[15]))
        self.assertIn("200", " ".join(by_row[15]))
        self.assertIn("没有填", " ".join(by_row[16]))
        self.assertIn(17, by_row)

        # 分列编号与条码指向不同商品 -> 明确报冲突行号
        raw_clash = make_xlsx(("商品编号", "条码", "数量*"), ("00001", "888888", 1))
        res_clash = self.preview(s, raw_clash, type="sale", warehouse=s.wh)
        self.assertFalse(res_clash["ok"])
        self.assertEqual(res_clash["errors"][0]["row"], 2)
        self.assertIn("不是同一个商品", res_clash["errors"][0]["message"])

        # 自身编号与自身大单位条码相同时：留空单位报歧义，写明单位则通过
        raw_self_amb = make_xlsx(("商品编号或条码*", "数量*", "单位"), ("777777", 1, ""))
        res_self_amb = self.preview(s, raw_self_amb, type="sale", warehouse=s.wh)
        self.assertFalse(res_self_amb["ok"])
        self.assertIn("明确填写单位", res_self_amb["errors"][0]["message"])

        raw_self_ok = make_xlsx(("商品编号或条码*", "数量*", "单位"), ("777777", 2, "箱"))
        res_self_ok = self.preview(s, raw_self_ok, type="sale", warehouse=s.wh)
        self.assertTrue(res_self_ok["ok"], res_self_ok)
        self.assertEqual((res_self_ok["rows"][0]["product"]["id"], res_self_ok["rows"][0]["unit"]), (p_self, "箱"))

        # 盘点单规则：数量可为 0，但同一商品不同单位也算重复
        raw_count_ok = make_xlsx(("商品编号或条码*", "数量*"), ("00001", 0))
        res_count_ok = self.preview(s, raw_count_ok, type="count", warehouse=s.wh)
        self.assertTrue(res_count_ok["ok"], res_count_ok)
        self.assertEqual(res_count_ok["rows"][0]["qty"], "0")

        raw_count_dup = make_xlsx(("商品编号或条码*", "数量*", "单位"), ("00001", 1, "瓶"), ("00001", 2, "箱"))
        res_count_dup = self.preview(s, raw_count_dup, type="count", warehouse=s.wh)
        self.assertFalse(res_count_dup["ok"])
        self.assertEqual(res_count_dup["errors"][0]["row"], 3)
        self.assertIn("盘点单", res_count_dup["errors"][0]["message"])
        self.assertEqual(p1, res_count_ok["rows"][0]["product"]["id"])

    def test_shared_barcode_is_never_guessed(self):
        """开了“允许不同商品条码重复”以后，一个条码对得上几个商品就要停下来问，不能挑最后一个。"""
        s = Shop("重码开单")
        s.put("/settings", dict(duplicate_barcode=True))
        first = s.product("旧包装", code="A1", barcode="6900000000017", unit="瓶", trade_price="5")
        second = s.product("新包装", code="A2", barcode="6900000000017", unit="瓶", trade_price="5",
                           units=[{"name": "箱", "factor": "12", "barcode": "6900000000024"}])
        third = s.product("礼盒", code="A3", unit="盒", trade_price="5",
                          units=[{"name": "提", "factor": "6", "barcode": "6900000000024"}])
        for bar, names in (("6900000000017", ("旧包装", "新包装")), ("6900000000024", ("新包装", "礼盒"))):
            for head in ("商品编号或条码*", "条码"):
                res = self.preview(s, make_xlsx((head, "数量*"), (bar, 1)), type="sale", warehouse=s.wh)
                self.assertFalse(res["ok"], (head, bar, res["rows"]))
                self.assertEqual((res["errors"][0]["row"], res["errors"][0]["code"]), (2, "ambiguous"))
                for name in names:
                    self.assertIn(name, res["errors"][0]["message"])
        # 编号和条码都写了就能分清，单位也跟着这个商品走
        both = ("商品编号", "条码", "数量*")
        for code, bar, product, unit in (
            ("A1", "6900000000017", first, "瓶"), ("A2", "6900000000017", second, "瓶"),
            ("A2", "6900000000024", second, "箱"), ("A3", "6900000000024", third, "提"),
        ):
            res = self.preview(s, make_xlsx(both, (code, bar, 1)), type="sale", warehouse=s.wh)
            self.assertTrue(res["ok"], res)
            self.assertEqual((res["rows"][0]["product"]["id"], res["rows"][0]["unit"]), (product, unit))
        res = self.preview(s, make_xlsx(both, ("A3", "6900000000017", 1)), type="sale", warehouse=s.wh)
        self.assertIn("不是同一个商品", res["errors"][0]["message"])
        # 旧包装停用以后，这个条码就只剩新包装在用，和扫码开单一样直接认出来；指名要停用的那个，仍说它停用了
        s.put(f"/products/{first}", dict(name="旧包装", code="A1", barcode="6900000000017", unit="瓶", trade_price="5", active=False))
        for head in ("商品编号或条码*", "条码"):
            res = self.preview(s, make_xlsx((head, "数量*"), ("6900000000017", 1)), type="sale", warehouse=s.wh)
            self.assertTrue(res["ok"], res)
            self.assertEqual(res["rows"][0]["product"]["id"], second)
        res = self.preview(s, make_xlsx(both, ("A1", "6900000000017", 1)), type="sale", warehouse=s.wh)
        self.assertEqual(res["errors"][0]["code"], "inactive")
        # 停用商品的编号恰好等于在用商品的条码，也只看在用的
        s.put(f"/products/{first}", dict(name="旧包装", code="6900000000017", unit="瓶", trade_price="5", active=False))
        res = self.preview(s, make_xlsx(("商品编号或条码*", "数量*"), ("6900000000017", 1)), type="sale", warehouse=s.wh)
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["rows"][0]["product"]["id"], second)
        # 几个都停用了，就说停用，不让人白白去改填编号
        s.put(f"/products/{second}", dict(name="新包装", code="A2", barcode="6900000000017", unit="瓶", trade_price="5", active=False,
                                          units=[{"name": "箱", "factor": "12", "barcode": "6900000000024"}]))
        s.put(f"/products/{third}", dict(name="礼盒", code="A3", unit="盒", trade_price="5", active=False,
                                         units=[{"name": "提", "factor": "6", "barcode": "6900000000024"}]))
        for head in ("商品编号或条码*", "条码"):
            res = self.preview(s, make_xlsx((head, "数量*"), ("6900000000024", 1)), type="sale", warehouse=s.wh)
            self.assertEqual([e["code"] for e in res["errors"]], ["inactive"], res["errors"])
            self.assertRegex(res["errors"][0]["message"], "都已停用（(新包装、礼盒|礼盒、新包装)）")

    def test_only_one_sheet_and_no_extra_formula(self):
        shop = Shop("表格范围")
        book = Workbook()
        book.active.append(["商品编号", "数量"])
        book.active.append(["A", 1])
        book.create_sheet().append(["B", 1])
        raw = io.BytesIO()
        book.save(raw)
        self.refused(422, "一张工作表", self.preview, shop, raw.getvalue(), type="sale", warehouse=shop.wh)
        raw = make_xlsx(("商品编号", "数量", "忽略列"), ("A", 1, "=1+1"), raw_cells=True)
        self.refused(422, "公式", self.preview, shop, raw, type="sale", warehouse=shop.wh)

    def test_limits_and_malformed_files(self):
        """校验单据 500 行上限、remaining 上限、5000 行安全上限、8MB/200MB 防护及损坏文件。"""
        s = Shop("上限测试")
        for i in range(1, 5):
            s.product(f"货{i}", code=f"P{i:04d}", unit="个", trade_price="1")

        # remaining=2 时传 3 行：指出第 4 行超限，不部分提交
        raw3 = make_xlsx(("商品编号或条码*", "数量*"), ("P0001", 1), ("P0002", 1), ("P0003", 1))
        res_rem = self.preview(s, raw3, type="sale", warehouse=s.wh, remaining=2)
        self.assertFalse(res_rem["ok"])
        self.assertEqual(res_rem["rows"], [])
        self.assertEqual(res_rem["limit"], 2)
        self.assertTrue(any(e["row"] == 4 and "上限" in e["message"] for e in res_rem["errors"]), res_rem["errors"])

        # remaining=0 时传 1 行：指出第 2 行超限
        raw1 = make_xlsx(("商品编号或条码*", "数量*"), ("P0001", 1))
        res_zero = self.preview(s, raw1, type="sale", warehouse=s.wh, remaining=0)
        self.assertFalse(res_zero["ok"])
        self.assertTrue(any(e["row"] == 2 and "上限" in e["message"] for e in res_zero["errors"]), res_zero["errors"])

        # 501 行超出每单 500 行上限：明确指出第 502 行
        rows_501 = [(f"MISS{i:04d}", 1) for i in range(501)]
        res_501 = self.preview(s, make_xlsx(("商品编号或条码*", "数量*"), *rows_501), type="sale", warehouse=s.wh)
        self.assertFalse(res_501["ok"])
        self.assertEqual(res_501["rows"], [])
        self.assertTrue(any(e["row"] == 502 and "500" in e["message"] for e in res_501["errors"]), res_501["errors"][:5])

        # 超过 sheets.LIMIT (5000) 行直接 413 拒绝
        rows_5001 = [("P0001", 1)] * 5001
        self.refused(413, "5000", self.preview, s, make_xlsx(("商品编号或条码*", "数量*"), *rows_5001), type="sale", warehouse=s.wh)

        # 超过 8MB 拒绝 413
        self.refused(413, "文件太大", self.preview, s, b"0" * (8 * 1024 * 1024 + 1), type="sale", warehouse=s.wh)

        # 解压超过 200MB 压缩炸弹拒绝 413
        self.refused(413, "文件太大", self.preview, s, make_zip_bomb(), type="sale", warehouse=s.wh)

        # 损坏文件 / 非 xlsx -> 415；无表头 / 重复表头 / 空表 -> 422
        self.refused(415, "打不开", self.preview, s, b"not an xlsx", type="sale", warehouse=s.wh)
        self.refused(415, "打不开", self.preview, s, b"", type="sale", warehouse=s.wh)
        self.refused(422, "找不到表头", self.preview, s, make_xlsx(("甲", "乙"), (1, 2)), type="sale", warehouse=s.wh)
        self.refused(422, "重复", self.preview, s, make_xlsx(("商品编号或条码*", "数量*", "数量"), ("P0001", 1, 2)), type="sale", warehouse=s.wh)
        self.refused(422, "冲突", self.preview, s, make_xlsx(("商品编号或条码*", "商品编号", "数量*"), ("P0001", "P0001", 1)), type="sale", warehouse=s.wh)
        self.refused(422, "没有数据", self.preview, s, make_xlsx(("商品编号或条码*", "数量*")), type="sale", warehouse=s.wh)

    def test_permissions_cost_price_warehouse_party(self):
        """校验 sale/buy/stock.edit、成本权限、改价与最低售价权限、仓库范围与客户可见性。"""
        s = Shop("权限测试")
        wh2 = s.warehouse("分仓")
        p = s.product(
            "红茶",
            code="T001",
            unit="瓶",
            buy_price="4",
            trade_price="10",
            retail_price="12",
            min_price="9",
            units=[{"name": "箱", "factor": "10", "trade_price": "95", "retail_price": "110", "buy_price": "38"}],
        )
        sup = s.party("supplier", "茶厂")
        s.doc("purchase", [(p, 30, "4")], party=sup)

        sales1 = s.staff("sales", warehouses=[s.wh])
        sales2 = s.staff("sales", warehouses=[s.wh])
        buyer_nocost = s.staff("manager", warehouses=[s.wh])  # manager 有 buy.edit/sale.edit/price.edit，无 see_cost 和 price.low
        finance = s.staff("finance")

        def disable(who: Client, role: str):
            s.put(f"/members/{who.account}", {"name": role, "role": role, "active": False})

        c1 = sales1.post("/parties", {"kind": "customer", "name": "甲的客户"})["id"]
        c2 = sales2.post("/parties", {"kind": "customer", "name": "乙的客户"})["id"]
        c_price_tier = sales1.post("/parties", {"kind": "customer", "name": "甲直降客户"})["id"]
        c_off = s.party("customer", "停用客户")
        s.put(f"/parties/{c_off}", {"kind": "customer", "name": "停用客户", "active": False})

        # 给甲的客户设置折后等级价（10 @ 80% = 8），给另一客户设置直接单价等级（9.2）
        tier_disc = s.post("/customer-prices/tiers", {"name": "折扣级"})["id"]
        s.put(f"/customer-prices/tiers/{tier_disc}/items", {"items": [{"product": p, "price": "8", "mode": "discounted"}]})
        s.put(f"/customer-prices/customers/{c1}", {"tier": tier_disc})
        tier_direct = s.post("/customer-prices/tiers", {"name": "直降级"})["id"]
        s.put(f"/customer-prices/tiers/{tier_direct}/items", {"items": [{"product": p, "price": "9.2", "mode": "price"}]})
        s.put(f"/customer-prices/customers/{c_price_tier}", {"tier": tier_direct})

        raw_blank = make_xlsx(("商品编号或条码*", "数量*", "单价"), ("T001", 2, ""))
        raw_listed = make_xlsx(("商品编号或条码*", "数量*", "单价"), ("T001", 2, "10"))
        raw_custom = make_xlsx(("商品编号或条码*", "数量*", "单价"), ("T001", 2, "9.5"))
        raw_low = make_xlsx(("商品编号或条码*", "数量*", "单价"), ("T001", 2, "8.5"))
        raw_zero_price = make_xlsx(("商品编号或条码*", "数量*", "单价"), ("T001", 2, "0"))

        # 1) 模块开单权限
        self.refused(401, "请先登录", self.preview, Client(), raw_blank, type="sale", warehouse=s.wh)
        self.refused(403, "开进货单", self.preview, sales1, raw_blank, type="purchase", warehouse=s.wh)
        self.refused(403, "开销售单", self.preview, finance, raw_blank, type="sale", warehouse=s.wh)
        self.refused(403, "开出入库", self.preview, sales1, raw_blank, type="transfer", warehouse=s.wh)
        disable(finance, "finance")
        self.refused(403, "已停用", self.preview, finance, raw_blank, type="sale", warehouse=s.wh)
        price_low_staff = s.staff("sales", perms=["sale.view", "sale.edit", "price.edit", "price.low"], see_cost=False, own_only=False)

        # 2) 仓库权限与有效仓库校验
        self.refused(403, "仓库不在你的范围内", self.preview, sales1, raw_blank, type="sale", warehouse=wh2)
        self.refused(422, "仓库不存在或已停用", self.preview, s, raw_blank, type="sale", warehouse=999999)

        # 3) 客户/供应商可见性与种类校验
        self.refused(403, "这个客户不归你管", self.preview, sales1, raw_blank, type="sale", warehouse=s.wh, party=c2)
        self.refused(409, "已停用", self.preview, s, raw_blank, type="sale", warehouse=s.wh, party=c_off)
        self.refused(422, "客户", self.preview, s, raw_blank, type="sale", warehouse=s.wh, party=sup)
        self.refused(422, "供应商", self.preview, s, raw_blank, type="purchase", warehouse=s.wh, party=c1)

        # 4) 成本权限隔离：无 see_cost 时商品不得暴露成本/进价/进货上次成交价，且进货/其他入库不能填单价
        res_sale_nocost = self.preview(sales1, raw_blank, type="sale", warehouse=s.wh, party=c1)
        self.assertTrue(res_sale_nocost["ok"])
        prod_s = res_sale_nocost["rows"][0]["product"]
        for hidden in ("buy_price", "cost", "value", "last"):
            self.assertNotIn(hidden, prod_s)
        for u in prod_s["units"]:
            self.assertNotIn("buy_price", u)

        res_buy_nocost = self.preview(buyer_nocost, raw_blank, type="purchase", warehouse=s.wh, party=sup)
        self.assertTrue(res_buy_nocost["ok"])
        prod_b = res_buy_nocost["rows"][0]["product"]
        for hidden in ("buy_price", "cost", "value", "last", "last_price"):
            self.assertNotIn(hidden, prod_b)
        for u in prod_b["units"]:
            self.assertNotIn("buy_price", u)

        # 无成本权限在进货单、进货订单、进货退货单、其他入库单填写任何单价（含 0）均被拒
        for blind_type, party_id in (("purchase", sup), ("purchase_order", sup), ("purchase_return", sup), ("stock_in", None)):
            for payload in (raw_custom, raw_zero_price):
                res_blind = self.preview(buyer_nocost, payload, type=blind_type, warehouse=s.wh, party=party_id)
                self.assertFalse(res_blind["ok"], blind_type)
                self.assertEqual(res_blind["rows"], [])
                self.assertEqual(res_blind["errors"][0]["row"], 2)
                self.assertIn("成本", res_blind["errors"][0]["message"])

        # 无单价单据（调拨、其他出库、盘点）填写单价被拒
        for unpriced in ("transfer", "stock_out", "count"):
            res_u = self.preview(s, raw_custom, type=unpriced, warehouse=s.wh)
            self.assertFalse(res_u["ok"], unpriced)
            self.assertEqual(res_u["rows"], [])
            self.assertEqual(res_u["errors"][0]["row"], 2)
            self.assertIn("单价", res_u["errors"][0]["message"])

        # 5) 改价权限与最低售价校验
        # 无 price.edit：无等级价客户（散客）下填自定义价被拒，填资料价 10 或留空允许
        res_no_pe = self.preview(sales1, raw_custom, type="sale", warehouse=s.wh, party=s.walkin)
        self.assertFalse(res_no_pe["ok"])
        self.assertEqual(res_no_pe["rows"], [])
        self.assertIn("改价", res_no_pe["errors"][0]["message"])

        res_pe_listed = self.preview(sales1, raw_listed, type="sale", warehouse=s.wh, party=s.walkin)
        self.assertTrue(res_pe_listed["ok"])
        self.assertEqual(res_pe_listed["rows"][0]["price"], "10")

        # 无 price.edit + 客户有折扣模式等级价（10 @ 80%）：手填 10 或 8 都与 (10, 80) 不符而被拒，留空允许
        res_tier_bad = self.preview(sales1, raw_listed, type="sale", warehouse=s.wh, party=c1)
        self.assertFalse(res_tier_bad["ok"])
        self.assertIn("等级价", res_tier_bad["errors"][0]["message"])

        # 无 price.edit + 客户有直接单价等级（9.2）：填 9.2 通过，填 10 被拒，留空通过
        raw_direct = make_xlsx(("商品编号或条码*", "数量*", "单价"), ("T001", 2, "9.2"))
        self.assertTrue(self.preview(sales1, raw_direct, type="sale", warehouse=s.wh, party=c_price_tier)["ok"])
        self.assertFalse(self.preview(sales1, raw_listed, type="sale", warehouse=s.wh, party=c_price_tier)["ok"])
        self.assertTrue(self.preview(sales1, raw_blank, type="sale", warehouse=s.wh, party=c_price_tier)["ok"])

        # 无 price.edit + 尚未选择客户（party=None）：留空允许，填自定义价被拒
        self.assertTrue(self.preview(sales1, raw_blank, type="sale", warehouse=s.wh)["ok"])
        self.assertFalse(self.preview(sales1, raw_custom, type="sale", warehouse=s.wh)["ok"])

        # 有 price.edit 但无 price.low：低于最低售价 9 的销售单/订单被拒，退货单允许，有 price.low 允许
        for t in ("sale", "sale_order"):
            res_low = self.preview(buyer_nocost, raw_low, type=t, warehouse=s.wh, party=s.walkin)
            self.assertFalse(res_low["ok"], t)
            self.assertEqual(res_low["rows"], [])
            self.assertIn("最低售价", res_low["errors"][0]["message"])

        res_ret_low = self.preview(buyer_nocost, raw_low, type="sale_return", warehouse=s.wh, party=s.walkin)
        self.assertTrue(res_ret_low["ok"])
        self.assertEqual(res_ret_low["rows"][0]["price"], "8.5")

        res_has_low = self.preview(price_low_staff, raw_low, type="sale", warehouse=s.wh, party=s.walkin)
        self.assertTrue(res_has_low["ok"])
        self.assertEqual(res_has_low["rows"][0]["price"], "8.5")

        # 大单位最低售价按换算倍数折算：1 箱 = 10 瓶，最低售价 90，填 89 应被拒
        raw_box_low = make_xlsx(("商品编号或条码*", "数量*", "单位", "单价"), ("T001", 1, "箱", "89"))
        res_box_low = self.preview(buyer_nocost, raw_box_low, type="sale", warehouse=s.wh, party=s.walkin)
        self.assertFalse(res_box_low["ok"])
        self.assertIn("最低售价", res_box_low["errors"][0]["message"])

    def test_cross_company_isolation_and_concurrency(self):
        """跨企业完全隔离：无法匹配对方商品、仓库、客户，且并发预览互不串数。"""
        a, b = Shop("甲公司"), Shop("乙公司")
        pa = a.product("甲专属水", code="00001", trade_price="10", buy_price="5")
        pb = b.product("乙专属饼干", code="00001", trade_price="20", buy_price="11")
        b.product("乙独有", code="ONLYB", trade_price="30")
        ca = a.party("customer", "甲客户")
        cb = b.party("customer", "乙客户")
        a.doc("stock_in", [(pa, 11, "5")], reason="other")
        b.doc("stock_in", [(pb, 22, "11")], reason="other")

        raw_same = make_xlsx(("商品编号或条码*", "数量*"), ("00001", 2))
        raw_only_b = make_xlsx(("商品编号或条码*", "数量*"), ("ONLYB", 1))

        # 甲无法看到乙的商品、仓库、客户
        res_cross_prod = self.preview(a, raw_only_b, type="sale", warehouse=a.wh, party=ca)
        self.assertFalse(res_cross_prod["ok"])
        self.assertEqual(res_cross_prod["rows"], [])
        self.assertIn("找不到", res_cross_prod["errors"][0]["message"])

        self.refused(422, "仓库", self.preview, a, raw_same, type="sale", warehouse=b.wh, party=ca)
        self.refused(422, "客户", self.preview, a, raw_same, type="sale", warehouse=a.wh, party=cb)

        # 并发预览两家企业，各拿各的商品与库存
        def run(who, party_id):
            return self.preview(who, raw_same, type="sale", warehouse=who.wh, party=party_id)

        with ThreadPoolExecutor(6) as pool:
            futs = [pool.submit(run, a, ca) if i % 2 == 0 else pool.submit(run, b, cb) for i in range(6)]
            results = [f.result() for f in futs]

        for i, res in enumerate(results):
            self.assertTrue(res["ok"])
            prod = res["rows"][0]["product"]
            if i % 2 == 0:
                self.assertEqual((prod["id"], prod["name"], D(prod["stock"])), (pa, "甲专属水", D("11")))
            else:
                self.assertEqual((prod["id"], prod["name"], D(prod["stock"])), (pb, "乙专属饼干", D("22")))


if __name__ == "__main__":
    unittest.main()
