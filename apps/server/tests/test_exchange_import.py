"""积分兑换商品批量导入：模板下载、只读预览核对、仅基本单位、权限/限仓/限本人、无账务变化与跨企业并发隔离。"""
import io
import unittest
import uuid
import zipfile
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote

from openpyxl import Workbook, load_workbook
from openpyxl.worksheet.formula import ArrayFormula

from .support import Client, D, Fail, Shop, check, rows as db_rows
from erp.main import app
from erp.sheets import SAMPLE

SECRET = {
    "cost",
    "buy_price",
    "profit",
    "gross",
    "stock_value",
    "all_value",
    "last",
    "trade_price",
    "retail_price",
    "min_price",
    "last_price",
    "tier_price",
}


def all_keys(x) -> set[str]:
    if isinstance(x, dict):
        return set(x) | {k for v in x.values() for k in all_keys(v)}
    return {k for v in x for k in all_keys(v)} if isinstance(x, list) else set()


def make_xlsx(head, *data_rows, raw_cells=False, formats=None) -> bytes:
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


class ExchangeImportTest(unittest.TestCase):
    def refused(self, status, words, fn, *a, **k):
        with self.assertRaises(Fail) as e:
            fn(*a, **k)
        self.assertEqual(e.exception.status, status, e.exception)
        if words:
            self.assertIn(words, e.exception.body["error"])
        return e.exception

    def template_resp(self, client: Client):
        r = client.http.get("/exchange-import/template")
        if r.status_code >= 400:
            raise Fail(r)
        return r

    def preview(self, client: Client, content: bytes, **params):
        return client.call(
            "POST",
            "/exchange-import/preview",
            params={k: v for k, v in params.items() if v is not None},
            content=content,
        )

    def earn(self, shop: Shop, party: int, product: int, qty=10, price="10", warehouse=None):
        tot = str(D(qty) * D(price))
        return shop.post(
            "/retail/checkout",
            {
                "key": uuid.uuid4().hex,
                "type": "sale",
                "party": party,
                "warehouse": warehouse or shop.wh,
                "lines": [{"product": product, "qty": str(qty), "price": str(price)}],
                "paid": tot,
                "paid_fund": shop.funds["现金"],
            },
        )

    def snapshot(self, company_id: int):
        tables = (
            "doc",
            "doc_line",
            "exchange",
            "exchange_line",
            "retail_ticket",
            "stock_move",
            "party_move",
            "fund_move",
            "log",
            "product",
            "party",
        )
        return tuple(db_rows(f"SELECT count(*) FROM {tbl} WHERE company = $1", company_id)[0][0] for tbl in tables)

    def test_template_download_contract_and_roundtrip(self):
        """模板声明真实 XLSX 响应、保留前导零文本、不含成本/单价列，未改示例被拒，改后可回导，无权被拒。"""
        op = app.openapi()["paths"]["/api/exchange-import/template"]["get"]
        content = op["responses"]["200"]["content"]
        self.assertEqual(list(content), ["application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"])
        self.assertEqual(next(iter(content.values()))["schema"]["format"], "binary")

        s = Shop("兑换模板测试")
        s.put("/settings", {"points_rate": "1"})
        c = s.party("customer", "会员张三")
        p = s.product(
            "保温杯",
            code="00001",
            barcode="0690000000001",
            unit="个",
            buy_price="8",
            trade_price="18",
            retail_price="25",
            opening=[{"warehouse": s.wh, "qty": "50", "price": "8"}],
        )
        self.earn(s, c, p, qty=10, price="10")

        resp = self.template_resp(s)
        self.assertEqual(resp.headers["content-type"], "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        self.assertIn(f"filename*=UTF-8''{quote('积分兑换商品导入模板')}.xlsx", resp.headers["content-disposition"])

        wb = load_workbook(io.BytesIO(resp.content))
        ws = wb.active
        head = [cell.value for cell in ws[2]]
        self.assertEqual(head, ["商品编号或条码*", "数量*", "基本单位", "每件兑换积分*", "行备注"])
        for forbidden in ("单价", "进价", "成本", "批发价", "零售价"):
            self.assertNotIn(forbidden, str(head))
        self.assertEqual(ws["A3"].value, "00001")
        self.assertEqual(ws["A3"].data_type, "s")
        self.assertEqual(ws["E3"].value, SAMPLE)

        # 未修改示例行直接上传 -> 跳过示例行 -> 422 表格里没有数据
        self.refused(422, "没有数据", self.preview, s, resp.content, party=c, warehouse=s.wh)

        # 改掉示例备注后可直接通过预览
        ws["E3"].value = "会员回馈"
        buf = io.BytesIO()
        wb.save(buf)
        res = self.preview(s, buf.getvalue(), party=c, warehouse=s.wh)
        self.assertTrue(res["ok"], res)
        self.assertFalse(all_keys(res) & SECRET)
        self.assertEqual(len(res["rows"]), 1)
        row0 = res["rows"][0]
        self.assertEqual(
            (row0["row"], row0["product"]["id"], row0["unit"], D(row0["qty"]), D(row0["unit_points"]), D(row0["points"]), row0["note"]),
            (3, p, "个", D("2"), D("15"), D("30"), "会员回馈"),
        )
        self.assertEqual((D(res["doc_points"]), D(res["available_points"]), res["insufficient_points"]), (D("30"), D("100"), False))

        # 模板权限：未登录 401，缺任一权限或空仓 403，停用 403，具备四权且限仓仅本人允许
        self.refused(401, "请先登录", self.template_resp, Client())
        for role in ("sales", "keeper", "finance", "buyer"):
            staff = s.staff(role)
            self.refused(403, "", self.template_resp, staff)
            s.put(f"/members/{staff.account}", {"name": role, "role": role, "active": False})
        empty_wh = s.staff("manager", warehouses=[])
        self.refused(403, "仓库", self.template_resp, empty_wh)
        s.put(f"/members/{empty_wh.account}", {"name": "manager", "role": "manager", "active": False})

        clerk = s.staff(
            "sales",
            perms=["sale.view", "sale.edit", "stock.view", "stock.edit"],
            see_cost=False,
            own_only=True,
            warehouses=[s.wh],
        )
        self.assertEqual(self.template_resp(clerk).status_code, 200)
        s.put(f"/members/{clerk.account}", {"name": "sales", "role": "sales", "active": False})
        self.refused(403, "已停用", self.template_resp, clerk)

    def test_exact_match_points_summary_readonly_and_submit_flow(self):
        """编号/条码精确匹配、积分合计与差额核算、多仓实时库存、零成本泄露、全程零写库，回填后可正常开兑换单。"""
        s = Shop("兑换精准匹配")
        s.put("/settings", {"points_rate": "1"})
        wh2 = s.warehouse("分仓")
        c = s.party("customer", "老客户王总")
        p1 = s.product(
            "赠品可乐",
            code="00001",
            barcode="0690000000001",
            unit="瓶",
            buy_price="2",
            trade_price="3",
            retail_price="4",
            units=[{"name": "箱", "factor": "12", "barcode": "0790000000001"}],
            opening=[{"warehouse": s.wh, "qty": "80", "price": "2"}, {"warehouse": wh2, "qty": "15", "price": "2"}],
        )
        p2 = s.product(
            "赠品饼干",
            code="BG-02",
            barcode="6921168509256",
            unit="袋",
            buy_price="3",
            trade_price="5",
            retail_price="6",
            opening=[{"warehouse": s.wh, "qty": "40", "price": "3"}],
        )
        self.earn(s, c, p1, qty=10, price="10")  # 获得 100 积分，主仓 p1 余 70

        before = self.snapshot(s.id)
        before_pts = D(s.get(f"/retail/points/{c}")["points"])
        before_stock = (s.stock(p1), s.stock(p2))

        # 1) 合并列：前导零文本编号 + 13 位数字条码 + 留空/显式基本单位 + 4 位小数积分 + 等号开头文本备注
        raw = make_xlsx(
            ("商品编号或条码*", "数量*", "基本单位", "每件兑换积分*", "行备注"),
            ("00001", "2.5", "", "12.3456", "前导零编号"),
            (6921168509256, 3, "袋", "10", "=SUM(A1:A2)活动赠品"),
        )
        res = self.preview(s, raw, party=c, warehouse=s.wh)
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["errors"], [])
        self.assertFalse(all_keys(res) & SECRET)
        self.assertEqual((res["party"], res["party_name"], res["warehouse"], res["warehouse_name"]), (c, "老客户王总", s.wh, "主仓库"))
        self.assertEqual((D(res["doc_points"]), D(res["available_points"]), res["insufficient_points"], D(res["shortfall_points"])), (D("60.86"), D("100"), False, D("0")))
        r0, r1 = res["rows"]
        self.assertEqual((r0["row"], r0["product"]["id"], r0["unit"], D(r0["qty"]), D(r0["unit_points"]), D(r0["points"]), D(r0["product"]["stock"])), (2, p1, "瓶", D("2.5"), D("12.3456"), D("30.86"), D("70")))
        self.assertEqual((r1["row"], r1["product"]["id"], r1["unit"], D(r1["qty"]), D(r1["unit_points"]), D(r1["points"]), r1["note"], D(r1["product"]["stock"])), (3, p2, "袋", D("3"), D("10"), D("30"), "=SUM(A1:A2)活动赠品", D("40")))

        # 切换到分仓预览：库存切换为分仓实时库存（p1=15, p2=0）
        res_wh2 = self.preview(s, raw, party=c, warehouse=wh2)
        self.assertTrue(res_wh2["ok"])
        self.assertEqual((D(res_wh2["rows"][0]["product"]["stock"]), D(res_wh2["rows"][1]["product"]["stock"])), (D("15"), D("0")))

        # 2) 分列（商品编号 + 条码）同样精确匹配
        raw_split = make_xlsx(
            ("商品编号", "条码", "数量*", "基本单位", "每件兑换积分*", "行备注"),
            ("00001", "", 1, "瓶", "20", "仅编号"),
            ("", "6921168509256", 2, "", "15", "仅条码"),
        )
        res_split = self.preview(s, raw_split, party=c, warehouse=s.wh)
        self.assertTrue(res_split["ok"], res_split)
        self.assertEqual(D(res_split["doc_points"]), D("50"))

        # 3) 超出可用积分时：仍返回核对明细并明确标出 insufficient_points 和差额，由用户核对后决定存草稿或调整
        raw_over = make_xlsx(("商品编号或条码*", "数量*", "每件兑换积分*"), ("00001", 3, 50))
        res_over = self.preview(s, raw_over, party=c, warehouse=s.wh)
        self.assertTrue(res_over["ok"], res_over)
        self.assertEqual((D(res_over["doc_points"]), D(res_over["available_points"]), res_over["insufficient_points"], D(res_over["shortfall_points"])), (D("150"), D("100"), True, D("50")))

        # 确认预览全程零写库、零账务与零积分变化
        self.assertEqual(self.snapshot(s.id), before)
        self.assertEqual(D(s.get(f"/retail/points/{c}")["points"]), before_pts)
        self.assertEqual((s.stock(p1), s.stock(p2)), before_stock)

        # 用预览结果走通真实兑换单保存并审核，核对账目与总账不变式
        created = s.post(
            "/exchanges",
            {
                "key": uuid.uuid4().hex,
                "party": c,
                "warehouse": s.wh,
                "approve": True,
                "lines": [
                    {
                        "product": r["product"]["id"],
                        "unit": r["unit"],
                        "qty": r["qty"],
                        "unit_points": r["unit_points"],
                        "note": r["note"],
                    }
                    for r in res["rows"]
                ],
            },
        )
        self.assertEqual((created["status"], D(created["doc_points"]), D(created["paid_points"])), ("done", D("60.86"), D("60.86")))
        self.assertEqual(D(s.get(f"/retail/points/{c}")["points"]), D("39.14"))
        self.assertEqual((s.stock(p1)[0], s.stock(p2)[0]), (D("82.5"), D("37")))
        check(self, s.id)

    def test_only_base_unit_and_whole_batch_rejections(self):
        """仅基本单位、停用、重复、歧义、前导零、非正数、精度越界、公式、未知列、多工作表均整批拒绝且无账务变化。"""
        s = Shop("兑换异常校验")
        c = s.party("customer", "客户甲")
        p1 = s.product(
            "零头水",
            code="00001",
            barcode="0690000000001",
            unit="瓶",
            units=[{"name": "箱", "factor": "12", "barcode": "0790000000001"}],
        )
        p_off = s.product("停用茶", code="OFF01", unit="瓶")
        s.put(f"/products/{p_off}", {"name": "停用茶", "code": "OFF01", "unit": "瓶", "active": False})
        s.product("冲突甲", code="888888", unit="瓶")
        s.product("冲突乙", code="C2", barcode="888888", unit="瓶")
        p_self = s.product("自冲突", code="777777", unit="瓶", units=[{"name": "箱", "factor": "10", "barcode": "777777"}])

        before = self.snapshot(s.id)

        # 1) 汇总一批多类型异常行：只要有一处不合规，整批 ok=False 且 rows=[]，精确指出每一行行号
        raw_bad = make_xlsx(
            ("商品编号或条码*", "数量*", "基本单位", "每件兑换积分*", "行备注"),
            ("00001", 2, "", 10, "合格行"),                        # 第 2 行：合格
            (None, None, None, None, None),                          # 第 3 行：空行跳过
            (1, 2, "", 10, "前导零被去"),                            # 第 4 行：前导零丢失
            (1, 2, "", 10, "数字补零格式"),                          # 第 5 行：number_format="00000"
            ("0790000000001", 1, "", 10, "大单位条码"),              # 第 6 行：大单位条码被拒
            ("00001", 1, "箱", 10, "填了大单位"),                    # 第 7 行：填写大单位名 + 与第2行重复
            ("00001", 1, "打", 10, "不存在的单位"),                  # 第 8 行：单位不一致 + 重复
            ("OFF01", 1, "", 10, "停用商品"),                        # 第 9 行：停用
            ("888888", 1, "", 10, "歧义编码"),                       # 第 10 行：多商品歧义
            ("0690000000001", 3, "瓶", 10, "同商品不同标识重复"),     # 第 11 行：与第 2 行重复
            ("00001", 0, "", 10, "数量为0"),                         # 第 12 行：数量非正
            ("00001", -2, "", -5, "负数"),                           # 第 13 行：负数量负积分
            ("00001", 1, "", 0, "积分为0"),                          # 第 14 行：积分非正
            ("00001", "1.1234567", "", "1.12345", "小数超位"),       # 第 15 行：小数位超限
            ("00001", "0.0001", "", "0.0001", "行积分舍入为0"),      # 第 16 行：行积分 cents 为 0
            ("00001", "=1+1", "", "=2*5", "文本等号公式"),           # 第 17 行：数字列等号公式
            ("00001", 1, "", 10, "x" * 201),                         # 第 18 行：备注超长
            formats={"A5": "00000"},
        )
        res = self.preview(s, raw_bad, party=c, warehouse=s.wh)
        self.assertFalse(res["ok"])
        self.assertEqual(res["rows"], [])
        by_row: dict[int, list[str]] = {}
        for err in res["errors"]:
            by_row.setdefault(err["row"], []).append(err["message"])

        self.assertNotIn(2, by_row)
        self.assertNotIn(3, by_row)
        self.assertIn("前导零", " ".join(by_row[4]))
        self.assertIn("前导零", " ".join(by_row[5]))
        self.assertIn("基本单位", " ".join(by_row[6]))
        self.assertIn("大单位", " ".join(by_row[7]))
        self.assertIn("基本单位", " ".join(by_row[8]))
        self.assertIn("已停用", " ".join(by_row[9]))
        self.assertIn("歧义", " ".join(by_row[10]))
        self.assertIn("重复", " ".join(by_row[11]))
        self.assertIn("第 2 行", " ".join(by_row[11]))
        self.assertIn("大于 0", " ".join(by_row[12]))
        self.assertIn("负数", " ".join(by_row[13]))
        self.assertIn("大于 0", " ".join(by_row[14]))
        self.assertIn("6 位小数", " ".join(by_row[15]))
        self.assertIn("4 位小数", " ".join(by_row[15]))
        self.assertIn("行兑换积分须大于 0", " ".join(by_row[16]))
        self.assertIn("公式", " ".join(by_row[17]))
        self.assertIn("200", " ".join(by_row[18]))

        # 2) 分列场景：编号与条码不是同一商品；条码列填大单位条码均被拒
        raw_split_clash = make_xlsx(("商品编号", "条码", "数量*", "每件兑换积分*"), ("00001", "888888", 1, 10))
        r_clash = self.preview(s, raw_split_clash, party=c, warehouse=s.wh)
        self.assertFalse(r_clash["ok"])
        self.assertIn("不是同一个商品", r_clash["errors"][0]["message"])

        raw_split_big = make_xlsx(("商品编号", "条码", "数量*", "每件兑换积分*"), ("", "0790000000001", 1, 10))
        r_big = self.preview(s, raw_split_big, party=c, warehouse=s.wh)
        self.assertFalse(r_big["ok"])
        self.assertIn("基本单位", r_big["errors"][0]["message"])

        # 3) 自身编号与自身大单位条码相同：留空单位报歧义，填大单位被拒，明确填基本单位通过
        r_self_amb = self.preview(s, make_xlsx(("商品编号或条码*", "数量*", "基本单位", "每件兑换积分*"), ("777777", 1, "", 10)), party=c, warehouse=s.wh)
        self.assertFalse(r_self_amb["ok"])
        self.assertIn("基本单位", r_self_amb["errors"][0]["message"])

        r_self_big = self.preview(s, make_xlsx(("商品编号或条码*", "数量*", "基本单位", "每件兑换积分*"), ("777777", 1, "箱", 10)), party=c, warehouse=s.wh)
        self.assertFalse(r_self_big["ok"])
        self.assertIn("大单位", r_self_big["errors"][0]["message"])

        r_self_ok = self.preview(s, make_xlsx(("商品编号或条码*", "数量*", "基本单位", "每件兑换积分*"), ("777777", 2, "瓶", 10)), party=c, warehouse=s.wh)
        self.assertTrue(r_self_ok["ok"], r_self_ok)
        self.assertEqual((r_self_ok["rows"][0]["product"]["id"], r_self_ok["rows"][0]["unit"]), (p_self, "瓶"))

        # 4) 真实 Excel 公式单元格、数组公式、错误值、未识别列、多工作表均 422 整批拒绝
        raw_formula = make_xlsx(("商品编号或条码*", "数量*", "每件兑换积分*"), ("00001", "=1+1", 10), raw_cells=True)
        self.refused(422, "公式", self.preview, s, raw_formula, party=c, warehouse=s.wh)

        wb_arr = Workbook()
        wb_arr.active.append(["商品编号或条码*", "数量*", "每件兑换积分*"])
        wb_arr.active.append(["00001", 1, 10])
        wb_arr.active["A2"].data_type = "s"
        wb_arr.active["C2"] = ArrayFormula("C2", "=5*2")
        buf_arr = io.BytesIO()
        wb_arr.save(buf_arr)
        self.refused(422, "公式", self.preview, s, buf_arr.getvalue(), party=c, warehouse=s.wh)

        raw_err = make_xlsx(("商品编号或条码*", "数量*", "每件兑换积分*"), ("00001", 1, "#REF!"), raw_cells=True)
        self.refused(422, "错误值", self.preview, s, raw_err, party=c, warehouse=s.wh)

        raw_unknown_col = make_xlsx(("商品编号或条码*", "数量*", "每件兑换积分*", "单价"), ("00001", 1, 10, 5))
        self.refused(422, "未识别的列", self.preview, s, raw_unknown_col, party=c, warehouse=s.wh)

        wb_multi = Workbook()
        wb_multi.active.append(["商品编号或条码*", "数量*", "每件兑换积分*"])
        wb_multi.active.append(["00001", 1, 10])
        wb_multi.create_sheet().append(["00001", 1, 10])
        buf_multi = io.BytesIO()
        wb_multi.save(buf_multi)
        self.refused(422, "一张工作表", self.preview, s, buf_multi.getvalue(), party=c, warehouse=s.wh)

        r_p1 = self.preview(s, make_xlsx(("商品编号或条码*", "数量*", "每件兑换积分*"), ("00001", 1, 10)), party=c, warehouse=s.wh)
        self.assertTrue(r_p1["ok"], r_p1)
        self.assertEqual(r_p1["rows"][0]["product"]["id"], p1)
        self.assertEqual(self.snapshot(s.id), before)

    def test_shared_barcode_is_never_guessed(self):
        """开了“允许不同商品条码重复”以后，一个条码对得上几个商品就要停下来问，不能挑最后一个。"""
        s = Shop("重码兑换")
        c = s.party("customer", "客户甲")
        s.put("/settings", dict(duplicate_barcode=True))
        first = s.product("旧包装", code="A1", barcode="6900000000017", unit="瓶")
        second = s.product("新包装", code="A2", barcode="6900000000017", unit="瓶",
                           units=[{"name": "箱", "factor": "12", "barcode": "6900000000024"}])
        box = s.product("礼盒", code="A3", barcode="6900000000024", unit="盒")
        for bar, names in (("6900000000017", ("旧包装", "新包装")), ("6900000000024", ("新包装", "礼盒"))):
            for head in ("商品编号或条码*", "条码"):
                res = self.preview(s, make_xlsx((head, "数量*", "每件兑换积分*"), (bar, 1, 10)), warehouse=s.wh, party=c)
                self.assertFalse(res["ok"], (head, bar, res["rows"]))
                self.assertEqual((res["errors"][0]["row"], res["errors"][0]["code"]), (2, "ambiguous"))
                for name in names:
                    self.assertIn(name, res["errors"][0]["message"])
        for code, product in (("A1", first), ("A2", second)):
            res = self.preview(s, make_xlsx(("商品编号", "条码", "数量*", "每件兑换积分*"), (code, "6900000000017", 1, 10)), warehouse=s.wh, party=c)
            self.assertTrue(res["ok"], res)
            self.assertEqual(res["rows"][0]["product"]["id"], product)
        # 写明的是大单位条码，仍按“只能用基本单位”拒绝
        res = self.preview(s, make_xlsx(("商品编号", "条码", "数量*", "每件兑换积分*"), ("A2", "6900000000024", 1, 10)), warehouse=s.wh, party=c)
        self.assertEqual(res["errors"][0]["code"], "non_base_unit")
        # 旧包装停用以后，这个条码就只剩新包装在用，直接认出来
        s.put(f"/products/{first}", dict(name="旧包装", code="A1", barcode="6900000000017", unit="瓶", active=False))
        for head in ("商品编号或条码*", "条码"):
            res = self.preview(s, make_xlsx((head, "数量*", "每件兑换积分*"), ("6900000000017", 1, 10)), warehouse=s.wh, party=c)
            self.assertTrue(res["ok"], res)
            self.assertEqual(res["rows"][0]["product"]["id"], second)
        # 停用商品的编号恰好等于在用商品的条码，也只看在用的
        s.put(f"/products/{first}", dict(name="旧包装", code="6900000000017", unit="瓶", active=False))
        res = self.preview(s, make_xlsx(("商品编号或条码*", "数量*", "每件兑换积分*"), ("6900000000017", 1, 10)), warehouse=s.wh, party=c)
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["rows"][0]["product"]["id"], second)
        # 几个都停用了，就说停用，不让人白白去改填编号
        s.put(f"/products/{second}", dict(name="新包装", code="A2", barcode="6900000000017", unit="瓶", active=False,
                                          units=[{"name": "箱", "factor": "12", "barcode": "6900000000024"}]))
        s.put(f"/products/{box}", dict(name="礼盒", code="A3", barcode="6900000000024", unit="盒", active=False))
        for head in ("商品编号或条码*", "条码"):
            res = self.preview(s, make_xlsx((head, "数量*", "每件兑换积分*"), ("6900000000024", 1, 10)), warehouse=s.wh, party=c)
            self.assertEqual([e["code"] for e in res["errors"]], ["inactive"], res["errors"])
            self.assertRegex(res["errors"][0]["message"], "都已停用（(新包装、礼盒|礼盒、新包装)）")

    def test_limits_and_malformed_files(self):
        """校验 remaining 上限、单据 500 行上限、5000 行上限、8MB/200MB 防护及损坏/缺列文件。"""
        s = Shop("兑换上限测试")
        c = s.party("customer", "客户上限")
        for i in range(1, 5):
            s.product(f"赠品{i}", code=f"G{i:04d}", unit="个")

        raw3 = make_xlsx(("商品编号或条码*", "数量*", "每件兑换积分*"), ("G0001", 1, 10), ("G0002", 1, 10), ("G0003", 1, 10))
        res_rem = self.preview(s, raw3, party=c, warehouse=s.wh, remaining=2)
        self.assertFalse(res_rem["ok"])
        self.assertEqual(res_rem["rows"], [])
        self.assertEqual(res_rem["limit"], 2)
        self.assertTrue(any(e["row"] == 4 and "上限" in e["message"] for e in res_rem["errors"]), res_rem["errors"])

        raw1 = make_xlsx(("商品编号或条码*", "数量*", "每件兑换积分*"), ("G0001", 1, 10))
        res_zero = self.preview(s, raw1, party=c, warehouse=s.wh, remaining=0)
        self.assertFalse(res_zero["ok"])
        self.assertEqual(res_zero["rows"], [])
        self.assertTrue(any(e["row"] == 2 and "上限" in e["message"] for e in res_zero["errors"]), res_zero["errors"])

        rows_501 = [(f"MISS{i:04d}", 1, 10) for i in range(501)]
        res_501 = self.preview(s, make_xlsx(("商品编号或条码*", "数量*", "每件兑换积分*"), *rows_501), party=c, warehouse=s.wh)
        self.assertFalse(res_501["ok"])
        self.assertEqual(res_501["rows"], [])
        self.assertTrue(any(e["row"] == 502 and "500" in e["message"] for e in res_501["errors"]), res_501["errors"][:5])

        rows_5001 = [("G0001", 1, 10)] * 5001
        self.refused(413, "5000", self.preview, s, make_xlsx(("商品编号或条码*", "数量*", "每件兑换积分*"), *rows_5001), party=c, warehouse=s.wh)
        self.refused(413, "文件太大", self.preview, s, b"0" * (8 * 1024 * 1024 + 1), party=c, warehouse=s.wh)
        self.refused(413, "文件太大", self.preview, s, make_zip_bomb(), party=c, warehouse=s.wh)

        self.refused(415, "打不开", self.preview, s, b"not an xlsx", party=c, warehouse=s.wh)
        self.refused(415, "打不开", self.preview, s, b"", party=c, warehouse=s.wh)
        self.refused(422, "找不到表头", self.preview, s, make_xlsx(("甲", "乙"), (1, 2)), party=c, warehouse=s.wh)
        self.refused(422, "找不到商品编号或条码列", self.preview, s, make_xlsx(("数量*", "每件兑换积分*"), (1, 10)), party=c, warehouse=s.wh)
        self.refused(422, "重复", self.preview, s, make_xlsx(("商品编号或条码*", "数量*", "每件兑换积分*", "积分"), ("G0001", 1, 10, 10)), party=c, warehouse=s.wh)
        self.refused(422, "冲突", self.preview, s, make_xlsx(("商品编号或条码*", "商品编号", "数量*", "每件兑换积分*"), ("G0001", "G0001", 1, 10)), party=c, warehouse=s.wh)
        self.refused(422, "没有数据", self.preview, s, make_xlsx(("商品编号或条码*", "数量*", "每件兑换积分*")), party=c, warehouse=s.wh)
        self.refused(422, "", self.preview, s, raw1, party=c, warehouse=s.wh, remaining=-1)
        self.refused(422, "", self.preview, s, raw1, party=c, warehouse=s.wh, remaining=501)
        self.refused(422, "", self.preview, s, raw1, warehouse=s.wh)  # 缺少 party
        self.refused(422, "", self.preview, s, raw1, party=c)  # 缺少 warehouse

    def test_permissions_scope_customer_and_warehouse_rules(self):
        """权限四件套、限仓、限本人、空仓、停用员工、散客、停用客户/仓库与成本字段隔离。"""
        s = Shop("兑换导入权限")
        s.put("/settings", {"points_rate": "1"})
        wh2 = s.warehouse("分仓")
        wh_off = s.warehouse("停用仓")
        s.put(f"/warehouses/{wh_off}", {"name": "停用仓", "active": False})
        sup = s.party("supplier", "供应商甲")
        p = s.product("积分礼盒", code="LH01", unit="盒", buy_price="9", trade_price="19", retail_price="29",
                      opening=[{"warehouse": s.wh, "qty": "30", "price": "9"}])
        raw = make_xlsx(("商品编号或条码*", "数量*", "每件兑换积分*"), ("LH01", 2, 15))

        clerk1 = s.staff(
            "sales",
            perms=["sale.view", "sale.edit", "stock.view", "stock.edit", "customer.edit"],
            see_cost=False,
            own_only=True,
            warehouses=[s.wh],
        )
        clerk2 = s.staff(
            "sales",
            perms=["sale.view", "sale.edit", "stock.view", "stock.edit", "customer.edit"],
            see_cost=False,
            own_only=True,
            warehouses=[s.wh],
        )
        c1 = clerk1.post("/parties", {"kind": "customer", "name": "甲专属客户"})["id"]
        c2 = clerk2.post("/parties", {"kind": "customer", "name": "乙专属客户"})["id"]
        c_off = s.party("customer", "停用客户")
        s.put(f"/parties/{c_off}", {"kind": "customer", "name": "停用客户", "active": False})
        self.earn(s, c1, p, qty=5, price="10")

        # 1) 未登录与缺任一项权限均拒绝
        self.refused(401, "请先登录", self.preview, Client(), raw, party=c1, warehouse=s.wh)
        for perms in (
            ["sale.edit", "stock.view", "stock.edit"],
            ["sale.view", "stock.view", "stock.edit"],
            ["sale.view", "sale.edit", "stock.edit"],
            ["sale.view", "sale.edit", "stock.view"],
        ):
            staff = s.staff("sales", perms=perms, own_only=False, warehouses=[s.wh])
            self.refused(403, "", self.preview, staff, raw, party=c1, warehouse=s.wh)
            s.put(f"/members/{staff.account}", {"name": "sales", "role": "sales", "active": False})

        # 2) 本人 + 授权仓 + 无成本权：通过且绝不泄露任何成本或价格字段
        res_ok = self.preview(clerk1, raw, party=c1, warehouse=s.wh)
        self.assertTrue(res_ok["ok"], res_ok)
        self.assertFalse(all_keys(res_ok) & SECRET)
        self.assertEqual((D(res_ok["doc_points"]), D(res_ok["available_points"])), (D("30"), D("50")))

        # 能在主仓开单但只能查分仓库存：照常核对，不返回主仓数量，也不显示成零
        split = s.staff("sales", perms=["sale.view", "sale.edit", "stock.view", "stock.edit"], own_only=False, scopes={"stock": [wh2]})
        res_split = self.preview(split, raw, party=c1, warehouse=s.wh)
        self.assertTrue(res_split["ok"], res_split)
        self.assertNotIn("stock", all_keys(res_split))
        self.assertIn("stock", all_keys(res_ok))
        s.put(f"/members/{split.account}", {"name": "sales", "role": "sales", "active": False})

        # 3) 限仓与限本人拦截
        self.refused(403, "仓库不在你的范围内", self.preview, clerk1, raw, party=c1, warehouse=wh2)
        self.refused(403, "不在你的范围内", self.preview, clerk1, raw, party=c2, warehouse=s.wh)

        # 4) 空仓与停用账号拦截
        empty_wh = s.staff("manager", warehouses=[])
        self.refused(403, "仓库", self.preview, empty_wh, raw, party=c1, warehouse=s.wh)
        s.put(f"/members/{empty_wh.account}", {"name": "manager", "role": "manager", "active": False})
        s.put(f"/members/{clerk1.account}", {"name": "sales", "role": "sales", "active": False})
        self.refused(403, "已停用", self.preview, clerk1, raw, party=c1, warehouse=s.wh)

        # 5) 散客、停用客户、供应商、停用仓库、不存在仓库全部拦截
        self.refused(422, "散客", self.preview, s, raw, party=s.walkin, warehouse=s.wh)
        self.refused(409, "停用", self.preview, s, raw, party=c_off, warehouse=s.wh)
        self.refused(404, "找不到这个客户", self.preview, s, raw, party=sup, warehouse=s.wh)
        self.refused(409, "停用", self.preview, s, raw, party=c1, warehouse=wh_off)
        self.refused(422, "仓库不存在或已停用", self.preview, s, raw, party=c1, warehouse=999999)

    def test_cross_company_isolation_and_concurrency(self):
        """跨企业完全隔离：不能匹配他企商品、客户、仓库，并发预览互不串数且零账务变动。"""
        a, b = Shop("甲兑换企业"), Shop("乙兑换企业")
        a.put("/settings", {"points_rate": "1"})
        b.put("/settings", {"points_rate": "1"})
        pa = a.product("甲专属水", code="00001", unit="瓶", buy_price="5", opening=[{"warehouse": a.wh, "qty": "21", "price": "5"}])
        pb = b.product("乙专属茶", code="00001", unit="盒", buy_price="7", opening=[{"warehouse": b.wh, "qty": "32", "price": "7"}])
        b.product("乙独有商品", code="ONLYB", unit="个")
        ca = a.party("customer", "甲会员")
        cb = b.party("customer", "乙会员")
        self.earn(a, ca, pa, qty=10, price="10")  # 甲会员 100 分，甲库存余 11
        self.earn(b, cb, pb, qty=10, price="20")  # 乙会员 200 分，乙库存余 22

        raw_same = make_xlsx(("商品编号或条码*", "数量*", "每件兑换积分*"), ("00001", 2, 15))
        raw_only_b = make_xlsx(("商品编号或条码*", "数量*", "每件兑换积分*"), ("ONLYB", 1, 10))

        before_a = self.snapshot(a.id)
        before_b = self.snapshot(b.id)

        # 甲无法看到乙的商品、仓库、客户
        res_cross = self.preview(a, raw_only_b, party=ca, warehouse=a.wh)
        self.assertFalse(res_cross["ok"])
        self.assertEqual(res_cross["rows"], [])
        self.assertIn("找不到", res_cross["errors"][0]["message"])

        self.refused(422, "仓库", self.preview, a, raw_same, party=ca, warehouse=b.wh)
        self.refused(404, "客户", self.preview, a, raw_same, party=cb, warehouse=a.wh)

        # 多线程并发预览两家企业，各拿各的商品、单位、库存与客户可用积分
        def run(idx: int):
            if idx % 2 == 0:
                return self.preview(a, raw_same, party=ca, warehouse=a.wh)
            return self.preview(b, raw_same, party=cb, warehouse=b.wh)

        with ThreadPoolExecutor(8) as pool:
            results = list(pool.map(run, range(8)))

        for i, res in enumerate(results):
            self.assertTrue(res["ok"], res)
            self.assertFalse(all_keys(res) & SECRET)
            prod = res["rows"][0]["product"]
            if i % 2 == 0:
                self.assertEqual((prod["id"], prod["name"], prod["unit"], D(prod["stock"]), D(res["available_points"])), (pa, "甲专属水", "瓶", D("11"), D("100")))
            else:
                self.assertEqual((prod["id"], prod["name"], prod["unit"], D(prod["stock"]), D(res["available_points"])), (pb, "乙专属茶", "盒", D("22"), D("200")))

        self.assertEqual(self.snapshot(a.id), before_a)
        self.assertEqual(self.snapshot(b.id), before_b)
        check(self, a.id)
        check(self, b.id)


if __name__ == "__main__":
    unittest.main()
