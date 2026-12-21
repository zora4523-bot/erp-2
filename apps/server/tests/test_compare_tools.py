"""进销对比分析扩展：品牌/制单人/备注组合筛选、Excel 导出与分仓/仅本人/日期/全退/禁成本越权回归。"""
import datetime as dt
import io
import math
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from urllib.parse import quote

from openpyxl import load_workbook

from .support import Client, D, Fail, Shop, check

XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

PRODUCT_HEAD = [
    "商品编号",
    "商品名称",
    "品牌",
    "规格",
    "基本单位",
    "销售单数",
    "销售原量",
    "销售退货量",
    "销售净量",
    "销售退货率(%)",
    "销售原单额",
    "销售退货额",
    "销售均价",
    "销售净额",
    "进货单数",
    "进货原量",
    "进货退货量",
    "进货净量",
    "进货退货率(%)",
    "进货原单额",
    "进货退货额",
    "进货均价",
    "进货净额",
    "销售成本",
    "销售毛利",
    "毛利率(%)",
]

METRIC_HEAD = PRODUCT_HEAD[5:]


def read_book(raw: bytes):
    wb = load_workbook(io.BytesIO(raw))
    ws = wb.active
    rows = [list(r) for r in ws.iter_rows(values_only=True)]
    return wb, ws, rows


def num_cell(val) -> D:
    assert val is not None, "预期数值单元格，实际为空"
    assert isinstance(val, (int, float)), f"预期数值类型，实际为 {type(val).__name__}: {val!r}"
    if isinstance(val, float):
        assert not (val == 0.0 and math.copysign(1.0, val) < 0), f"发现 -0.0: {val!r}"
    return D(str(val))


def pct_from_api(val: str | None) -> D | None:
    if val is None:
        return None
    out = (D(val) * D("100")).quantize(D("0.01"))
    return D("0") if out == 0 else out


def opt_num(val: str | None) -> D | None:
    return None if val is None else D(val)


def parse_compare_sheet(rows: list[list], group: str, *, stock: bool):
    """解析进销对比导出表：返回说明、表头、数据行字典列表、合计行字典。"""
    assert len(rows) >= 3, f"导出行数不足: {len(rows)}"
    note = rows[0][0]
    head = rows[1]
    want_head = PRODUCT_HEAD if group == "product" else (["日期", *METRIC_HEAD] if group == "day" else ["月份", *METRIC_HEAD])
    if stock:
        assert group == "product"
        want_head = [*want_head, "当前库存"]
    assert head == want_head, f"表头不符：{head} != {want_head}"
    body = [dict(zip(head, r)) for r in rows[2:-1]]
    total = dict(zip(head, rows[-1]))
    return note, head, body, total


def assert_metrics_match_row(case: unittest.TestCase, sheet_row: dict, api_row: dict, label: str = ""):
    """逐列核对导出行与接口 JSON 的全部指标：数值相等且空指标为 None（绝不变成 0）。"""
    exact = (
        ("销售单数", D(str(api_row["sale_docs"]))),
        ("销售原量", D(api_row["sale_qty"])),
        ("销售退货量", D(api_row["sale_return_qty"])),
        ("销售净量", D(api_row["sale_net_qty"])),
        ("销售原单额", D(api_row["sale_gross_amount"])),
        ("销售退货额", D(api_row["sale_return_amount"])),
        ("销售净额", D(api_row["sale_net_amount"])),
        ("进货单数", D(str(api_row["buy_docs"]))),
        ("进货原量", D(api_row["buy_qty"])),
        ("进货退货量", D(api_row["buy_return_qty"])),
        ("进货净量", D(api_row["buy_net_qty"])),
        ("进货原单额", D(api_row["buy_gross_amount"])),
        ("进货退货额", D(api_row["buy_return_amount"])),
        ("进货净额", D(api_row["buy_net_amount"])),
        ("销售成本", D(api_row["sale_cost"])),
        ("销售毛利", D(api_row["gross_profit"])),
    )
    for col, want in exact:
        case.assertEqual(num_cell(sheet_row[col]), want, f"{label} {col}: 导出 {sheet_row[col]!r} != 期望 {want}")

    nullable = (
        ("销售退货率(%)", pct_from_api(api_row["sale_return_rate"])),
        ("销售均价", opt_num(api_row["sale_avg_price"])),
        ("进货退货率(%)", pct_from_api(api_row["buy_return_rate"])),
        ("进货均价", opt_num(api_row["buy_avg_price"])),
        ("毛利率(%)", pct_from_api(api_row["gross_margin"])),
    )
    for col, want in nullable:
        got = sheet_row[col]
        if want is None:
            case.assertIsNone(got, f"{label} {col} 应为空（不可变成 0），实际为 {got!r}")
        else:
            case.assertEqual(num_cell(got), want, f"{label} {col}: 导出 {got!r} != 期望 {want}")


class CompareTools(unittest.TestCase):
    def refused(self, status, words, fn, *a, **k):
        with self.assertRaises(Fail) as e:
            fn(*a, **k)
        self.assertEqual(e.exception.status, status, e.exception)
        if words:
            self.assertIn(words, e.exception.body["error"])

    def export_raw(self, client: Client, **params):
        clean = {k: v for k, v in params.items() if v is not None}
        r = client.http.get("/export/compare", params=clean)
        if r.status_code >= 400:
            raise Fail(r)
        return r

    def assert_export_matches_api(self, client: Client, **params):
        group = params.get("group", "product")
        api_res = client.get("/reports/compare", size=500, **params)
        resp = self.export_raw(client, **params)
        self.assertEqual(resp.headers["content-type"], XLSX_MIME)
        self.assertIn(f"filename*=UTF-8''{quote('进销对比分析')}.xlsx", resp.headers["content-disposition"])

        _, ws, rows = read_book(resp.content)
        self.assertEqual(ws.title, "进销对比分析")
        note, head, body, total = parse_compare_sheet(rows, group, stock="stock" in api_res)
        self.assertIn(f"{params['since']} 至 {params['until']}", note)
        self.assertIn("%", note)

        self.assertEqual(len(body), len(api_res["rows"]))
        for idx, (srow, arow) in enumerate(zip(body, api_res["rows"])):
            if group == "product":
                self.assertEqual(srow["商品编号"] or "", arow["code"])
                self.assertEqual(srow["商品名称"] or "", arow["name"])
                self.assertEqual(srow["品牌"] or "", arow["brand"])
                self.assertEqual(srow["规格"] or "", arow["spec"])
                self.assertEqual(srow["基本单位"] or "", arow["unit"])
                if "stock" in api_res:
                    self.assertEqual(num_cell(srow["当前库存"]), D(arow["stock"]))
            else:
                dim = "日期" if group == "day" else "月份"
                self.assertEqual(srow[dim] or "", arow["name"])
            assert_metrics_match_row(self, srow, arow, f"{group}[{idx}] {arow['name']}")

        dim0 = head[0]
        self.assertEqual(total[dim0], f"合计（{api_res['count']} 项）")
        assert_metrics_match_row(self, total, api_res["totals"], f"{group} 合计")
        if "stock" in api_res:
            self.assertEqual(num_cell(total["当前库存"]), D(api_res["stock"]))
        return api_res, ws, note, body, total

    def test_download_contract_and_no_circular_import(self):
        """OpenAPI 正确声明真实 XLSX 二进制响应，且模块顶层未提前引用 sheets。"""
        import erp.trade_compare as tc
        from erp.main import app

        self.assertNotIn("sheets", vars(tc))
        op = app.openapi()["paths"]["/api/export/compare"]["get"]
        content = op["responses"]["200"]["content"]
        self.assertEqual(list(content), [XLSX_MIME])
        self.assertEqual(next(iter(content.values()))["schema"]["format"], "binary")

    def test_brand_maker_note_combined_filters_across_all_dimensions(self):
        """品牌、制单人（按业务制单归属）、单据/行备注与商品/分类/仓库/日期组合筛选，且商品/天/月与总计完全共享条件。"""
        s = Shop("组合筛选测试")
        wh1, wh2 = s.wh, s.warehouse("分仓")
        cat_drink = s.post("/categories", {"name": "饮料"})["id"]
        cat_tea = s.post("/categories", {"name": "茶饮"})["id"]

        today = dt.date.fromisoformat(s.today)
        prev_month_day = (today.replace(day=1) - dt.timedelta(days=1)).isoformat()
        cur_day = today.isoformat()

        # 两个有进销权限的制单员工，另建一名纯业务员以区分制单人与业务员
        maker_a = s.staff("admin")
        maker_b = s.staff("admin")
        sales_c = s.staff("sales")

        # 商品：区分品牌与商品名（p_fake 名字含“农夫”但品牌不是“农夫山泉”）
        p_nf = s.product("天然水", code="00101", spec="550ml", brand="农夫山泉", barcode="006910000101", category=cat_drink, unit="瓶")
        p_nf_tea = s.product("东方树叶", code="00102", spec="500ml", brand="农夫山泉", barcode="006910000102", category=cat_tea, unit="瓶")
        p_fake = s.product("农夫风味水", code="00103", spec="550ml", brand="怡宝", barcode="006910000103", category=cat_drink, unit="瓶")

        cust, sup = s.party("customer", "连锁超市"), s.party("supplier", "品牌总代")

        # 上月：maker_a 制单、sales_c 为业务员，单据备注“春季团购”，两行不同行备注
        s.doc(
            "purchase",
            [
                {"product": p_nf, "qty": "20", "price": "2", "note": "首单赠贴纸"},
                {"product": p_nf_tea, "qty": "10", "price": "3", "note": "常温批次"},
            ],
            party=sup,
            warehouse=wh1,
            who=maker_a,
            date=prev_month_day,
            note="春季团购备货",
        )
        s.doc(
            "sale",
            [
                {"product": p_nf, "qty": "8", "price": "5", "note": "加急配送"},
                {"product": p_nf_tea, "qty": "4", "price": "7", "note": "常规发货"},
            ],
            party=cust,
            warehouse=wh1,
            who=maker_a,
            salesman=sales_c.account,
            date=prev_month_day,
            note="春季团购首单",
        )

        # 本月：maker_b 制单，wh2 仓库，单据无“团购”，但 p_nf 行备注含“加急”
        s.doc(
            "purchase",
            [
                {"product": p_nf, "qty": "10", "price": "2", "note": "补货"},
                {"product": p_fake, "qty": "15", "price": "2", "note": "常规"},
            ],
            party=sup,
            warehouse=wh2,
            who=maker_b,
            date=cur_day,
            note="本月常规采购",
        )
        s.doc(
            "sale",
            [
                {"product": p_nf, "qty": "5", "price": "6", "note": "客户加急要货"},
                {"product": p_fake, "qty": "6", "price": "4", "note": "普通门店"},
            ],
            party=cust,
            warehouse=wh2,
            who=maker_b,
            date=cur_day,
            note="门店补货",
        )

        span = {"since": prev_month_day, "until": cur_day}

        # 1. 仅按品牌筛选：“农夫”只命中品牌为“农夫山泉”的两品，不命中品名含“农夫”但品牌为“怡宝”的 p_fake
        r_brand = s.get("/reports/compare", brand="农夫", **span)
        self.assertEqual({r["key"] for r in r_brand["rows"]}, {p_nf, p_nf_tea})
        self.assertEqual(D(r_brand["totals"]["buy_qty"]), D("40"))   # 20 + 10 + 10
        self.assertEqual(D(r_brand["totals"]["sale_qty"]), D("17"))  # 8 + 4 + 5

        # 2. 按制单人筛选：只认制单归属，不把业务员 sales_c 混作制单人
        r_ma = s.get("/reports/compare", maker=maker_a.account, **span)
        self.assertEqual({r["key"] for r in r_ma["rows"]}, {p_nf, p_nf_tea})
        self.assertEqual((D(r_ma["totals"]["buy_qty"]), D(r_ma["totals"]["sale_qty"])), (D("30"), D("12")))

        r_mb = s.get("/reports/compare", maker=maker_b.account, **span)
        self.assertEqual({r["key"] for r in r_mb["rows"]}, {p_nf, p_fake})
        self.assertEqual((D(r_mb["totals"]["buy_qty"]), D(r_mb["totals"]["sale_qty"])), (D("25"), D("11")))

        r_sc = s.get("/reports/compare", maker=sales_c.account, **span)
        self.assertEqual((r_sc["count"], r_sc["rows"]), (0, []))

        # 3. 按备注筛选：单据备注与行备注均生效，且仅命中对应明细行
        # 3a. 单据备注“春季团购”命中 maker_a 的两张单全部四行
        r_doc_note = s.get("/reports/compare", note="春季团购", **span)
        self.assertEqual({r["key"] for r in r_doc_note["rows"]}, {p_nf, p_nf_tea})
        self.assertEqual((D(r_doc_note["totals"]["buy_qty"]), D(r_doc_note["totals"]["sale_qty"])), (D("30"), D("12")))

        # 3b. 行备注“加急”只命中两张销售单的 p_nf 行，不带入同单另一行（p_nf_tea / p_fake）或进货单
        r_line_note = s.get("/reports/compare", note="加急", **span)
        self.assertEqual([r["key"] for r in r_line_note["rows"]], [p_nf])
        self.assertEqual((D(r_line_note["totals"]["buy_qty"]), D(r_line_note["totals"]["sale_qty"])), (D("0"), D("13")))  # 8 + 5
        self.assertEqual(D(r_line_note["totals"]["sale_net_amount"]), D("70"))  # 40 + 30

        # 3c. 多词跨单据备注与行备注组合：“春季 加急”只命中上月销售单里的 p_nf 行
        r_both_note = s.get("/reports/compare", note="春季 加急", **span)
        self.assertEqual([r["key"] for r in r_both_note["rows"]], [p_nf])
        self.assertEqual((D(r_both_note["totals"]["sale_qty"]), D(r_both_note["totals"]["sale_net_amount"])), (D("8"), D("40")))

        # 4. 全条件组合：品牌 + 制单人 + 备注 + 分类 + 仓库 + 条码关键词(q)，三个维度总计完全一致
        combo = dict(
            **span,
            brand="农夫山泉",
            maker=maker_a.account,
            note="团购",
            category=cat_drink,
            warehouse=wh1,
            q="006910000101",
        )
        c_prod = s.get("/reports/compare", group="product", **combo)
        c_day = s.get("/reports/compare", group="day", **combo)
        c_month = s.get("/reports/compare", group="month", **combo)
        self.assertEqual([r["key"] for r in c_prod["rows"]], [p_nf])
        self.assertEqual((D(c_prod["totals"]["buy_qty"]), D(c_prod["totals"]["sale_qty"])), (D("20"), D("8")))
        self.assertEqual(c_prod["totals"], c_day["totals"])
        self.assertEqual(c_prod["totals"], c_month["totals"])
        self.assertEqual([r["key"] for r in c_day["rows"]], [prev_month_day])
        self.assertEqual([r["key"] for r in c_month["rows"]], [prev_month_day[:7]])

        # 导出同样严格沿用全部组合筛选与分组维度
        for grp in ("product", "day", "month"):
            _, _, note_text, _, _ = self.assert_export_matches_api(s, group=grp, **combo)
            self.assertIn("农夫山泉", note_text)
            self.assertIn("团购", note_text)

        # 空白字符串不影响结果，特殊字符安全不报错
        all_plain = s.get("/reports/compare", **span)
        all_spaces = s.get("/reports/compare", brand="   ", note="  ", q=" ", **span)
        self.assertEqual(all_plain["totals"], all_spaces["totals"])
        weird_brand = s.get("/reports/compare", brand="%_'\\; DROP TABLE doc;--", **span)
        weird_note = s.get("/reports/compare", note="%_'\\; DROP TABLE doc;--", **span)
        self.assertEqual((weird_brand["count"], weird_note["count"]), (0, 0))

        # 离职停用的制单人历史单据仍可按制单人筛选并导出
        s.put(f"/members/{maker_a.account}", {"name": "已离职制单人", "role": "admin", "active": False})
        _, _, deactivated_note, deactivated_body, _ = self.assert_export_matches_api(s, maker=maker_a.account, **span)
        self.assertEqual({r["商品编号"] for r in deactivated_body}, {"00101", "00102"})
        self.assertIn("已离职制单人", deactivated_note)
        check(self, s.id)

    def test_export_workbook_metrics_ratios_empty_cells_leading_zeros_and_formula_safety(self):
        """导出完整覆盖所有指标、比率(%)、空指标留空（非 0）、前导零编号、等号防公式注入及多页/超限控制。"""
        import erp.trade_compare as tc

        s = Shop("导出核心核对")
        s.put("/settings", {"print_title": "宏达商贸中心"})
        day1 = (dt.date.fromisoformat(s.today) - dt.timedelta(days=1)).isoformat()
        day2 = s.today
        cust, sup = s.party("customer", "客户甲"), s.party("supplier", "厂家乙")

        # 1. 双边正常品（带前导零编号、正退货率、正毛利率）
        p_norm = s.product("矿泉水", code="00042", spec="500ml", brand="山泉", unit="瓶")
        # 2. 只进未销（销售均价/退货率/毛利率均为空，进货退货率为 0）
        p_buy = s.product("=SUM(1,2)", code="00099", spec="1L", brand="=1+1", unit="瓶")
        # 3. 全退品（day2 卖 5 退 5 -> 销售退货率 100%，销售均价 10，净额 0，毛利率为空）
        p_full = s.product("全退饮料", code="00100", spec="330ml", brand="汽水", unit="罐")
        # 4. 纯赠品（销售均价为 0，净额 0，毛利 -6，毛利率为空）
        p_gift = s.product("赠品小包", code="00101", spec="50g", brand="试吃", unit="袋")
        # 5. 仅退货（day1 进+销，day2 仅退货 -> 全部比率与均价均为空）
        p_ret = s.product("跨期退货品", code="00102", spec="200g", brand="点心", unit="盒")

        # day1 备货与前置销售
        s.doc("purchase", [(p_full, 10, 4), (p_gift, 10, 3), (p_ret, 10, 5)], party=sup, date=day1)
        ret_sale = s.doc("sale", [(p_ret, 6, 10)], party=cust, date=day1)

        # day2 交易
        s.doc("purchase", [(p_norm, 20, 4), (p_buy, 10, 3)], party=sup, date=day2)
        s.doc("purchase_return", [(p_norm, 4, 4)], party=sup, date=day2)
        norm_sale = s.doc("sale", [(p_norm, 10, 10)], party=cust, date=day2)
        s.doc("sale_return", [{"product": p_norm, "qty": "2", "price": "10", "src_line": 1}], party=cust, src=norm_sale, date=day2)

        full_sale = s.doc("sale", [(p_full, 5, 10)], party=cust, date=day2)
        s.doc("sale_return", [{"product": p_full, "qty": "5", "price": "10", "src_line": 1}], party=cust, src=full_sale, date=day2)
        s.doc("sale", [{"product": p_gift, "qty": "2", "gift": True}], party=cust, date=day2)
        s.doc("sale_return", [{"product": p_ret, "qty": "2", "price": "10", "src_line": 1}], party=cust, src=ret_sale, date=day2)
        s.doc("purchase_return", [(p_ret, 3, 5)], party=sup, date=day2)

        # 核对按商品、按天、按月三种导出与接口逐项一致
        _, ws, note, body, _ = self.assert_export_matches_api(s, since=day2, until=day2, group="product")
        self.assertIn("宏达商贸中心", note)
        self.assert_export_matches_api(s, since=day1, until=day2, group="day")
        self.assert_export_matches_api(s, since=day1, until=day2, group="month")

        by_code = {r["商品编号"]: r for r in body}

        # 编号保留前导零且为文字类型；等号开头名称与品牌按文字写入，不当公式
        code_cell = next(c for row in ws.iter_rows() for c in row if c.value == "00042")
        self.assertEqual(code_cell.data_type, "s")
        for formula_text in ("=SUM(1,2)", "=1+1"):
            fcell = next(c for row in ws.iter_rows() for c in row if c.value == formula_text)
            self.assertEqual(fcell.data_type, "s")

        # 双边品比率为百分数口径：进货退货率 4/20 = 20%，销售退货率 2/10 = 20%，毛利率 (80-32)/80 = 60%
        rn = by_code["00042"]
        self.assertEqual(num_cell(rn["进货退货率(%)"]), D("20"))
        self.assertEqual(num_cell(rn["销售退货率(%)"]), D("20"))
        self.assertEqual(num_cell(rn["毛利率(%)"]), D("60"))

        # 只进未销：进货退货率是真 0；销售退货率/销售均价/毛利率为空（不是 0）
        rb = by_code["00099"]
        self.assertEqual(num_cell(rb["进货退货率(%)"]), D("0"))
        self.assertIsNone(rb["销售退货率(%)"])
        self.assertIsNone(rb["销售均价"])
        self.assertIsNone(rb["毛利率(%)"])

        # 全退品：销售退货率 100%，销售均价 10，销售净额 0，毛利 0，毛利率为空（不是 0）
        rf = by_code["00100"]
        self.assertEqual(num_cell(rf["销售退货率(%)"]), D("100"))
        self.assertEqual(num_cell(rf["销售均价"]), D("10"))
        self.assertEqual(num_cell(rf["销售净额"]), D("0"))
        self.assertEqual(num_cell(rf["销售毛利"]), D("0"))
        self.assertIsNone(rf["毛利率(%)"])

        # 纯赠品：销售均价为真 0，销售毛利 -6，毛利率为空（不是 0）
        rg = by_code["00101"]
        self.assertEqual(num_cell(rg["销售均价"]), D("0"))
        self.assertEqual(num_cell(rg["销售毛利"]), D("-6"))
        self.assertIsNone(rg["毛利率(%)"])

        # 仅退货：全部比率与均价均为空
        rr = by_code["00102"]
        for col in ("销售退货率(%)", "销售均价", "进货退货率(%)", "进货均价", "毛利率(%)"):
            self.assertIsNone(rr[col])

        # 空期间：0 数据行 + 合计（0 项）行，空指标仍留空不可变 0
        _, _, _, empty_body, empty_total = self.assert_export_matches_api(s, since="2020-01-01", until="2020-01-31", group="product")
        self.assertEqual(empty_body, [])
        self.assertEqual(empty_total["商品编号"], "合计（0 项）")
        for col in ("销售退货率(%)", "销售均价", "进货退货率(%)", "进货均价", "毛利率(%)"):
            self.assertIsNone(empty_total[col])

        # 分页取齐（不能只导当前页）：强制每页 2 条，5 条商品全部按原排序完整导出且无重复
        with patch.object(tc, "EXPORT_PAGE_SIZE", 2):
            _, _, _, paged_body, _ = self.assert_export_matches_api(s, since=day2, until=day2, group="product")
            self.assertEqual([r["商品编号"] for r in paged_body], [r["商品编号"] for r in body])

        # 超限拒绝（不可静默删行）：上限设为 3 条时 5 条数据必须返回 413
        with patch.object(tc, "EXPORT_LIMIT", 3):
            self.refused(413, "最多导出 3 条", self.export_raw, s, since=day2, until=day2, group="product")
        check(self, s.id)

    def test_regression_warehouse_own_date_and_permission_denials(self):
        """分仓、仅本人、日期边界、禁成本越权及其他缺权账号回归验证。"""
        s = Shop("分仓仅本人与越权回归")
        wh1, wh2 = s.wh, s.warehouse("二仓")
        day1 = (dt.date.fromisoformat(s.today) - dt.timedelta(days=2)).isoformat()
        day2 = s.today
        p1 = s.product("主仓货", code="W001", brand="甲牌")
        p2 = s.product("二仓货", code="W002", brand="乙牌")
        cust, sup = s.party("customer"), s.party("supplier")

        def disable(who: Client, role: str):
            s.put(f"/members/{who.account}", {"name": role, "role": role, "active": False})

        # 老板在两仓、两天开单
        s.doc("purchase", [(p1, 20, 4)], party=sup, warehouse=wh1, date=day1, note="主仓进")
        s.doc("sale", [(p1, 5, 10)], party=cust, warehouse=wh1, date=day1, note="主仓销")
        s.doc("purchase", [(p2, 10, 6)], party=sup, warehouse=wh2, date=day2, note="二仓进")
        s.doc("sale", [(p2, 4, 15)], party=cust, warehouse=wh2, date=day2, note="二仓销")

        # 1. 日期校验：起止填反、缺开始日期、缺结束日期均拒绝 422
        self.refused(422, "开始日期不能晚于结束日期", self.export_raw, s, since=day2, until=day1)
        self.refused(422, "没有填", self.export_raw, s, since=day1)
        self.refused(422, "没有填", self.export_raw, s, until=day2)
        # 日期窗口严格隔离：查 day1 不含 day2
        _, _, _, d1_body, _ = self.assert_export_matches_api(s, since=day1, until=day1)
        self.assertEqual([r["商品编号"] for r in d1_body], ["W001"])

        # 2. 分仓隔离：限仓账号只导允许仓库；传越权仓库返回空且不泄露未授权仓名
        wh1_user = s.staff("finance", warehouses=[wh1])
        _, _, _, w1_body, _ = self.assert_export_matches_api(wh1_user, since=day1, until=day2)
        self.assertEqual([r["商品编号"] for r in w1_body], ["W001"])
        _, _, leak_note, leak_body, leak_total = self.assert_export_matches_api(wh1_user, since=day1, until=day2, warehouse=wh2)
        self.assertEqual(leak_body, [])
        self.assertEqual(num_cell(leak_total["销售净额"]), D("0"))
        self.assertNotIn("二仓", leak_note)
        disable(wh1_user, "finance")

        # 空仓库列表 [] 不可导出任何数据
        no_wh_user = s.staff("finance", warehouses=[])
        _, _, _, nowh_body, _ = self.assert_export_matches_api(no_wh_user, since=day1, until=day2)
        self.assertEqual(nowh_body, [])
        disable(no_wh_user, "finance")

        # 3. 仅本人（own_only=True）+ 制单人筛选：只导自己经手（制单或业务员），传老板为 maker 时仍只看业务员归属自己的单
        own_user = s.staff(
            "finance",
            own_only=True,
            warehouses=[wh1],
            perms=["report.view", "sale.view", "sale.edit", "buy.view", "buy.edit", "stock.view"],
        )
        s.doc("purchase", [(p1, 10, 4)], party=sup, warehouse=wh1, date=day2, who=own_user, note="本人进")
        s.doc("sale", [(p1, 2, 10)], party=cust, warehouse=wh1, date=day2, who=own_user, note="本人销")
        # 老板制单但业务员是 own_user（wh1 应可见，wh2 因限仓不可见）
        s.doc("sale", [(p1, 3, 10)], party=cust, warehouse=wh1, date=day2, salesman=own_user.account, note="分配单")
        s.doc("sale", [(p2, 2, 15)], party=cust, warehouse=wh2, date=day2, salesman=own_user.account, note="越仓分配")

        _, _, _, own_all, own_tot = self.assert_export_matches_api(own_user, since=day1, until=day2)
        self.assertEqual([r["商品编号"] for r in own_all], ["W001"])
        self.assertEqual((num_cell(own_tot["进货原量"]), num_cell(own_tot["销售原量"])), (D("10"), D("5")))

        # 仅本人再按 maker=老板 筛：只能看到老板制单且业务员归属自己的 3 件，绝不能看到老板自己的 day1 销售 5 件
        _, _, _, own_boss_made, own_bm_tot = self.assert_export_matches_api(own_user, since=day1, until=day2, maker=s.account)
        self.assertEqual([r["商品编号"] for r in own_boss_made], ["W001"])
        self.assertEqual((num_cell(own_bm_tot["进货原量"]), num_cell(own_bm_tot["销售原量"])), (D("0"), D("3")))

        # 仅本人再按 maker=自己 筛：只看到自己制单的 10 进 / 2 销
        _, _, _, _, own_self_tot = self.assert_export_matches_api(own_user, since=day1, until=day2, maker=own_user.account)
        self.assertEqual((num_cell(own_self_tot["进货原量"]), num_cell(own_self_tot["销售原量"])), (D("10"), D("2")))
        disable(own_user, "finance")

        # 4. 禁成本越权、缺权限、停用与未登录全部拒绝，不可借导出获取任何成本/毛利/金额
        self.refused(401, "请先登录", self.export_raw, Client(), since=day1, until=day2)

        denied_cases = (
            ("manager", {}, "成本和利润"),
            ("sales", {"perms": ["report.view", "sale.view", "buy.view"], "see_cost": False, "own_only": False}, "成本和利润"),
            ("sales", {"perms": ["sale.view", "buy.view"], "see_cost": True, "own_only": False}, "查看报表"),
            ("sales", {"perms": ["report.view", "buy.view"], "see_cost": True, "own_only": False}, "查看销售单"),
            ("sales", {"perms": ["report.view", "sale.view"], "see_cost": True, "own_only": False}, "查看进货单"),
        )
        for role, kw, msg in denied_cases:
            who = s.staff(role, **kw)
            self.refused(403, msg, who.get, "/reports/compare", since=day1, until=day2)
            self.refused(403, msg, self.export_raw, who, since=day1, until=day2)
            disable(who, role)

        # 停用后立即拒绝
        fin = s.staff("finance")
        self.assert_export_matches_api(fin, since=day1, until=day2)
        disable(fin, "finance")
        self.refused(403, "已停用", self.export_raw, fin, since=day1, until=day2)

        # 直接调用 export_compare 函数（不经 @route 装饰器）也必须显式检查全部权限
        import asyncio
        from types import SimpleNamespace
        from erp.db import Work
        from erp.rules import Stop
        from erp.trade_compare import export_compare

        today_d = dt.date.fromisoformat(day2)
        for perms, see_cost, words in (
            (["sale.view", "buy.view"], True, "查看报表"),
            (["report.view", "buy.view"], True, "查看销售单"),
            (["report.view", "sale.view"], True, "查看进货单"),
            (["report.view", "sale.view", "buy.view"], False, "成本和利润"),
        ):
            fake_w = Work(
                SimpleNamespace(),
                s.id,
                999,
                {"role": "sales", "perms": perms, "see_cost": see_cost, "own_only": False, "warehouses": None, "today": today_d, "settings": {}},
            )
            with self.assertRaises(Stop) as ctx:
                asyncio.run(export_compare(fake_w, since=today_d, until=today_d))
            self.assertEqual(ctx.exception.status, 403)
            self.assertIn(words, ctx.exception.message)
        check(self, s.id)

    def test_cross_company_isolation_on_filters_and_export(self):
        """跨企业隔离：并发导出不串数，传别家仓库/分类/制单人编号不泄露，兼职切换企业仅导当前企业。"""
        a, b = Shop("甲饮料贸易"), Shop("乙食品贸易")
        cat_a = a.post("/categories", {"name": "饮料"})["id"]
        cat_b = b.post("/categories", {"name": "饮料"})["id"]
        pa = a.product("甲可乐", code="00001", brand="共享品牌", category=cat_a)
        pb = b.product("乙饼干", code="00001", brand="共享品牌", category=cat_b)

        a.doc("purchase", [(pa, 10, 3)], party=a.party("supplier"), note="同备注")
        a.doc("sale", [(pa, 4, 8)], party=a.party("customer"), note="同备注")
        b.doc("purchase", [(pb, 20, 5)], party=b.party("supplier"), note="同备注")
        b.doc("sale", [(pb, 7, 12)], party=b.party("customer"), note="同备注")

        with ThreadPoolExecutor(4) as pool:
            futs = [
                pool.submit(self.export_raw, who, since=who.today, until=who.today, brand="共享品牌", note="同备注")
                for who in (a, b, a, b)
            ]
            raws = [f.result().content for f in futs]

        for raw, want_name, bad_name, want_sale in (
            (raws[0], "甲可乐", "乙饼干", D("32")),
            (raws[1], "乙饼干", "甲可乐", D("84")),
            (raws[2], "甲可乐", "乙饼干", D("32")),
            (raws[3], "乙饼干", "甲可乐", D("84")),
        ):
            _, _, rows = read_book(raw)
            _, _, body, total = parse_compare_sheet(rows, "product", stock=True)
            self.assertEqual([r["商品名称"] for r in body], [want_name])
            self.assertNotIn(bad_name, str(rows))
            self.assertEqual(num_cell(total["销售净额"]), want_sale)

        # 传乙公司的仓库、分类、制单人编号给甲公司：导出结果为空且不泄露乙公司资料
        for leak_param in ({"warehouse": b.wh}, {"category": cat_b}, {"maker": b.account}):
            _, _, note_text, body, total = self.assert_export_matches_api(a, since=a.today, until=a.today, **leak_param)
            self.assertEqual(body, [])
            self.assertEqual(num_cell(total["销售净额"]), D("0"))
            self.assertNotIn("乙食品贸易", note_text)

        # 兼职财务在两家企业切换导出严格隔离
        fin = a.staff("finance")
        code = b.post("/members", {"phone": fin.phone, "name": "兼职财务", "role": "finance"})["code"]
        fin.post("/join", {"company": b.id, "code": code, "password": "onlyme123"})
        fin = Client().login(fin.phone, "onlyme123")
        fin.post("/choose", {"company": a.id})
        _, _, _, body_a, tot_a = self.assert_export_matches_api(fin, since=a.today, until=a.today)
        self.assertEqual([r["商品名称"] for r in body_a], ["甲可乐"])
        self.assertEqual(num_cell(tot_a["销售净额"]), D("32"))

        fin.post("/choose", {"company": b.id})
        _, _, _, body_b, tot_b = self.assert_export_matches_api(fin, since=b.today, until=b.today)
        self.assertEqual([r["商品名称"] for r in body_b], ["乙饼干"])
        self.assertEqual(num_cell(tot_b["销售净额"]), D("84"))
        check(self, a.id)
        check(self, b.id)


if __name__ == "__main__":
    unittest.main()
