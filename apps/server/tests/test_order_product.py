"""销售和进货订单履约统计：商品备注独立筛选、原商品档案图片与导出验收测试（W049/W050）。"""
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

from .support import DB, Client, D, Fail, Shop, check, rows as db_rows

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
JPG = b"\xff\xd8\xff\xe0" + b"\x00" * 64
WEBP = b"RIFF\x18\x00\x00\x00WEBP" + b"\x00" * 32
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


def cell_text(val) -> str:
    return "" if val is None else str(val)


class OrderProductNoteAndImage(unittest.TestCase):
    def refused(self, status, words, fn, *a, **k):
        with self.assertRaises(Fail) as e:
            fn(*a, **k)
        self.assertEqual(e.exception.status, status, e.exception)
        if words:
            self.assertIn(words, e.exception.body["error"])
        return e.exception

    def upload(self, client: Client, raw: bytes = PNG) -> int:
        return client.call("POST", "/files", content=raw)["id"]

    def export_raw(self, client: Client, **params):
        r = client.http.get("/export/orders", params={k: v for k, v in params.items() if v is not None})
        if r.status_code >= 400:
            raise Fail(r)
        return r

    def assert_no_image_or_formula_in_sheet(self, ws, head: list[str], forbidden_ids: list[int] | None = None):
        """工作簿绝不能嵌入图片、插入图片链接或任何公式单元格。"""
        self.assertEqual(len(getattr(ws, "_images", [])), 0)
        for col in head:
            self.assertNotIn("图片", col)
            self.assertNotIn("image", col.lower())
        for r in ws.iter_rows(min_row=1):
            for c in r:
                self.assertIsNone(c.hyperlink, f"发现超链接: {c.hyperlink}")
                self.assertNotEqual(c.data_type, "f", f"发现公式单元格: {c.value!r}")
                if isinstance(c.value, str):
                    self.assertNotIn("/api/files/", c.value)
                    self.assertNotIn("/files/", c.value)
                    if c.value.startswith("="):
                        self.assertEqual(c.data_type, "s", f"等号文本未按文字写入: {c.value!r}")
                    for fid in forbidden_ids or ():
                        self.assertNotIn(f"/files/{fid}", c.value)

    def test_product_note_filter_distinct_from_line_and_doc_notes_with_wildcards(self):
        """商品备注独立筛选仅匹配 product.note，严格区分 l.note 与 d.note，按词匹配并转义 %、_、\\。"""
        s = Shop("商品备注筛选")
        img_a = self.upload(s, PNG)
        img_c = self.upload(s, JPG)

        p_a = s.product(
            "鲜榨橙汁",
            code="00101",
            barcode="0069000101",
            note="易碎 冷藏 100%原浆",
            image=img_a,
            buy_price="4",
            trade_price="10",
        )
        # 空商品备注，但订单备注与行备注故意填入与 p_a 相同的关键词做干扰
        p_b = s.product(
            "普通矿泉水",
            code="00102",
            barcode="0069000102",
            note="",
            buy_price="2",
            trade_price="5",
        )
        p_c = s.product(
            "特供茶礼",
            code="00103",
            barcode="0069000103",
            note="00123_专供\\批次 VIP",
            image=img_c,
            buy_price="8",
            trade_price="20",
        )
        cus1 = s.party("customer", "朝阳商行")
        cus2 = s.party("customer", "海淀便利")
        sup = s.party("supplier", "饮品总代")

        # 库存：p_a=15, p_b=20, p_c=30，总去重库存=65
        s.doc("purchase", [(p_a, 15, 4), (p_b, 20, 2), (p_c, 30, 8)], party=sup)

        so_a = s.doc(
            "sale_order",
            [{"product": p_a, "qty": "5", "price": "10", "note": "行备注_仅A行"}],
            party=cus1,
            note="单据备注_急单A",
        )
        # cus1 和 cus2 都订了 p_a，验证筛选后按客户汇总时库存去重仍准确
        so_a2 = s.doc(
            "sale_order",
            [{"product": p_a, "qty": "3", "price": "10", "note": "行备注_二单"}],
            party=cus2,
            note="单据备注_二单",
        )
        so_b = s.doc(
            "sale_order",
            [{"product": p_b, "qty": "6", "price": "5", "note": "易碎 冷藏 100%原浆 00123_专供\\批次"}],
            party=cus1,
            note="易碎 冷藏 100%原浆",
        )
        so_c = s.doc(
            "sale_order",
            [{"product": p_c, "qty": "4", "price": "20", "note": "行备注_礼盒"}],
            party=cus2,
            note="单据备注_礼盒",
        )
        # 进货订单也带干扰备注
        po_a = s.doc(
            "purchase_order",
            [{"product": p_a, "qty": "9", "price": "4", "note": "进货行备注A"}],
            party=sup,
            note="进货单备注A",
        )
        po_b = s.doc(
            "purchase_order",
            [{"product": p_b, "qty": "7", "price": "2", "note": "易碎 冷藏 100%原浆"}],
            party=sup,
            note="易碎 冷藏",
        )

        # 1) 空白/空字符串不过滤，包含空商品备注的 p_b
        for empty_kw in ("", "   "):
            r_all = s.get("/reports/orders", side="sales", group="detail", product_note=empty_kw)
            self.assertEqual({x["doc"] for x in r_all["rows"]}, {so_a, so_a2, so_b, so_c})
            self.assertEqual(D(r_all["stock"]), D(65))
            by_doc = {x["doc"]: x for x in r_all["rows"]}
            self.assertEqual(by_doc[so_b]["product_note"], "")
            self.assertIsNone(by_doc[so_b]["image"])
            self.assertEqual(by_doc[so_a]["product_note"], "易碎 冷藏 100%原浆")
            self.assertEqual(by_doc[so_a]["image"], img_a)
            self.assertEqual(by_doc[so_c]["product_note"], "00123_专供\\批次 VIP")
            self.assertEqual(by_doc[so_c]["image"], img_c)

        # 2) 按词匹配 p.note，严禁误中 d.note 或 l.note
        def assert_scope(params: dict, want_docs: set[int], want_order_qty: D, want_stock: D):
            for grp in ("product", "party", "detail"):
                rep = s.get("/reports/orders", group=grp, **params)
                self.assertEqual(rep["docs"], len(want_docs), (grp, params))
                self.assertEqual(D(rep["order_qty"]), want_order_qty, (grp, params))
                self.assertEqual(D(rep["stock"]), want_stock, (grp, params))
                if grp == "detail":
                    self.assertEqual({x["doc"] for x in rep["rows"]}, want_docs, params)
                _, ws, _, head, data, total = parse_book(self.export_raw(s, group=grp, **params).content)
                self.assert_no_image_or_formula_in_sheet(ws, head, [img_a, img_c])
                self.assertEqual(len(data), rep["count"], (grp, params))
                if want_docs:
                    self.assertEqual(num_cell(total["原订数量"]), want_order_qty, (grp, params))
                    self.assertEqual(num_cell(total["当前库存"]), want_stock, (grp, params))
                else:
                    self.assertIsNone(total, (grp, params))

        # 单语、多词倒序、大小写不敏感
        assert_scope({"side": "sales", "product_note": "易碎"}, {so_a, so_a2}, D(8), D(15))
        assert_scope({"side": "sales", "product_note": "冷藏 易碎"}, {so_a, so_a2}, D(8), D(15))
        assert_scope({"side": "sales", "product_note": "vip 专供"}, {so_c}, D(4), D(30))
        assert_scope({"side": "purchases", "product_note": "易碎 冷藏"}, {po_a}, D(9), D(15))

        # 仅存在于 d.note 或 l.note 中的词绝不能命中 product_note
        for wrong_kw in ("单据备注_急单A", "行备注_仅A行", "进货行备注A", "易碎 专供"):
            assert_scope({"side": "sales", "product_note": wrong_kw}, set(), D(0), D(0))
        assert_scope({"side": "purchases", "product_note": "进货单备注A"}, set(), D(0), D(0))
        assert_scope({"side": "purchases", "product_note": "进货行备注A"}, set(), D(0), D(0))

        # 通配符字面量转义：%、_、\ 仅按字面匹配
        assert_scope({"side": "sales", "product_note": "%"}, {so_a, so_a2}, D(8), D(15))
        assert_scope({"side": "sales", "product_note": "100%"}, {so_a, so_a2}, D(8), D(15))
        assert_scope({"side": "sales", "product_note": "_"}, {so_c}, D(4), D(30))
        assert_scope({"side": "sales", "product_note": "00123_专供"}, {so_c}, D(4), D(30))
        assert_scope({"side": "sales", "product_note": "\\"}, {so_c}, D(4), D(30))
        assert_scope({"side": "sales", "product_note": "00123X专供"}, set(), D(0), D(0))
        assert_scope({"side": "sales", "product_note": "%_\\"}, set(), D(0), D(0))

        # 与现有 q（搜单据备注）组合使用互不冲突
        assert_scope({"side": "sales", "q": "单据备注_急单A", "product_note": "100%"}, {so_a}, D(5), D(15))
        assert_scope({"side": "sales", "q": "单据备注_急单A", "product_note": "VIP"}, set(), D(0), D(0))
        # 验证 po_b 未被误命中且可正常不过滤查出
        self.assertEqual({x["doc"] for x in s.get("/reports/orders", side="purchases", group="detail")["rows"]}, {po_a, po_b})
        check(self, s.id)

    def test_workbook_columns_order_delivery_dedup_leading_zero_and_formula_safety(self):
        """保持上一版列名与顺序、金额、交货、终止、去重，商品和明细附文本商品备注列，绝无图片链接或公式。"""
        s = Shop("工作簿与口径核对")
        s.put("/settings", {"print_title": "工作簿抬头"})
        cat = s.post("/categories", {"name": "饮品"})["id"]
        img1 = self.upload(s, PNG)
        img2 = self.upload(s, WEBP)
        day1 = (dt.date.fromisoformat(s.today) - dt.timedelta(days=2)).isoformat()
        day2 = (dt.date.fromisoformat(s.today) - dt.timedelta(days=1)).isoformat()

        p1 = s.product(
            "冰红茶",
            code="00018",
            spec="500ml",
            category=cat,
            brand="茶派",
            barcode="0069000180001",
            note="=HYPERLINK(\"https://evil.example/img\",\"点我\") 100%冷链",
            image=img1,
            buy_price="3",
            trade_price="10",
            units=[{"name": "箱", "factor": "12", "barcode": "0079000180001"}],
        )
        p2 = s.product(
            "苏打水",
            code="00025",
            spec="330ml",
            category=cat,
            brand="元气",
            barcode="0069000250002",
            note="00123",
            image=img2,
            buy_price="4",
            trade_price="12",
        )
        p3 = s.product(
            "矿泉水",
            code="00039",
            spec="550ml",
            category=cat,
            brand="清泉",
            barcode="0069000390003",
            note="",
            buy_price="1",
            trade_price="4",
        )
        c1 = s.party("customer", "东城超市")
        c2 = s.party("customer", "西城便利")
        sup = s.party("supplier", "总供商")

        # 销售订单：p1 订 1 箱（12 瓶）@120，p2 订 5 瓶 @12，p3 订 6 瓶 @4
        so1 = s.doc(
            "sale_order",
            [
                {"product": p1, "unit": "箱", "qty": "1", "price": "120", "note": "行备注不应进入商品备注列"},
                {"product": p2, "qty": "5", "price": "12", "note": "行备注2"},
            ],
            party=c1,
            date=day1,
            note="单据备注不应进入商品备注列",
        )
        so2 = s.doc("sale_order", [(p1, 4, 10), (p3, 6, 4)], party=c2, date=day1)
        # 进货订单：p1 订 10 瓶 @3，p2 订 8 瓶 @4
        po1 = s.doc("purchase_order", [(p1, 10, 3), (p2, 8, 4)], party=sup, date=day1)

        # 进货和部分交货/收货、终止
        s.doc("purchase", [(p1, 20, 3), (p2, 10, 4), (p3, 15, 1)], party=sup, date=day2)
        s.doc("purchase", [{"product": p1, "qty": "3", "price": "3", "src_line": 1}], party=sup, src=po1, date=day2)
        s.doc("sale", [{"product": p1, "qty": "5", "price": "10", "src_line": 1}], party=c1, src=so1, date=day2)
        s.doc("sale", [{"product": p1, "qty": "1", "price": "10", "src_line": 1}], party=c2, src=so2, date=day2)
        s.act(so2, "close")

        # 当前库存：p1=20+3-5-1=17, p2=10, p3=15；三品去重=42
        self.assertEqual((s.stock(p1)[0], s.stock(p2)[0], s.stock(p3)[0]), (D(17), D(10), D(15)))

        expected_heads = {
            ("sales", "product", False, True): [
                "商品编号", "商品名称", "规格", "类别", "品牌", "条码", "基本单位", "单数", "客户数",
                "原订数量", "原订金额", "已交数量", "已交金额", "待交数量", "待交金额", "终止数量", "终止金额", "当前库存",
                "商品备注",
            ],
            ("sales", "party", False, True): [
                "客户", "单数", "商品种数",
                "原订数量", "原订金额", "已交数量", "已交金额", "待交数量", "待交金额", "终止数量", "终止金额", "当前库存",
            ],
            ("sales", "detail", False, True): [
                "订单号", "订单日期", "行号", "状态", "客户", "仓库", "制单人", "销售业务员",
                "商品编号", "商品名称", "规格", "类别", "品牌", "条码", "基本单位",
                "原订数量", "原订金额", "已交数量", "已交金额", "待交数量", "待交金额", "终止数量", "终止金额", "当前库存",
                "商品备注",
            ],
            ("purchases", "product", False, True): [
                "商品编号", "商品名称", "规格", "类别", "品牌", "条码", "基本单位", "单数", "供应商数",
                "原订数量", "原订金额", "已收数量", "已收金额", "待收数量", "待收金额", "终止数量", "终止金额", "当前库存",
                "商品备注",
            ],
            ("purchases", "party", False, True): [
                "供应商", "单数", "商品种数",
                "原订数量", "原订金额", "已收数量", "已收金额", "待收数量", "待收金额", "终止数量", "终止金额", "当前库存",
            ],
            ("purchases", "detail", False, True): [
                "订单号", "订单日期", "行号", "状态", "供应商", "仓库", "制单人",
                "商品编号", "商品名称", "规格", "类别", "品牌", "条码", "基本单位",
                "原订数量", "原订金额", "已收数量", "已收金额", "待收数量", "待收金额", "终止数量", "终止金额", "当前库存",
                "商品备注",
            ],
            ("sales", "product", True, True): [
                "商品编号", "商品名称", "规格", "类别", "品牌", "条码", "基本单位", "单数", "客户数",
                "原订数量", "原订金额", "已交数量", "已交金额", "待交数量", "待交金额", "当前库存",
                "商品备注",
            ],
            ("sales", "detail", True, True): [
                "订单号", "订单日期", "行号", "状态", "客户", "仓库", "制单人", "销售业务员",
                "商品编号", "商品名称", "规格", "类别", "品牌", "条码", "基本单位",
                "原订数量", "原订金额", "已交数量", "已交金额", "待交数量", "待交金额", "当前库存",
                "商品备注",
            ],
        }

        titles = {
            ("sales", "product"): "销售待交-按商品",
            ("sales", "party"): "销售待交-按客户",
            ("sales", "detail"): "销售待交-单行明细",
            ("purchases", "product"): "进货待收-按商品",
            ("purchases", "party"): "进货待收-按供应商",
            ("purchases", "detail"): "进货待收-单行明细",
        }
        for (side, group, open_only, _), want_head in expected_heads.items():
            params = {"side": side, "group": group, "since": day1, "until": day1}
            if open_only:
                params["open_only"] = "true"
            rep = s.get("/reports/orders", **params)
            resp = self.export_raw(s, **params)
            self.assertEqual(resp.headers["content-type"], "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
            self.assertIn(f"filename*=UTF-8''{quote(titles[(side, group)])}.xlsx", resp.headers["content-disposition"])
            _, ws, _, head, data, total = parse_book(resp.content)
            self.assertEqual(head, want_head, (side, group, open_only))
            self.assert_no_image_or_formula_in_sheet(ws, head, [img1, img2])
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
            self.assertEqual(num_cell(total["当前库存"]), D(rep["stock"]))
            if not open_only:
                self.assertEqual(num_cell(total["终止数量"]), D(rep["closed_qty"]))
                self.assertEqual(num_cell(total["终止金额"]), D(rep["closed_amount"]))

            if group in ("product", "detail"):
                self.assertEqual(cell_text(total["商品备注"]), "")
                for row_x, row_r in zip(data, rep["rows"]):
                    self.assertEqual(cell_text(row_x["商品备注"]), row_r["product_note"])
                    self.assertNotIn("行备注不应进入", cell_text(row_x["商品备注"]))
                    self.assertNotIn("单据备注不应进入", cell_text(row_x["商品备注"]))
                # 核对公式文本、前导零备注与空备注单元格类型
                note_col = head.index("商品备注") + 1
                code_col = head.index("商品编号") + 1
                bar_col = head.index("条码") + 1
                for excel_row in ws.iter_rows(min_row=3, max_row=2 + len(data)):
                    c_code, c_bar, c_note = excel_row[code_col - 1], excel_row[bar_col - 1], excel_row[note_col - 1]
                    self.assertEqual(c_code.data_type, "s")
                    self.assertEqual(c_bar.data_type, "s")
                    if c_code.value == "00018":
                        self.assertEqual(c_note.value, "=HYPERLINK(\"https://evil.example/img\",\"点我\") 100%冷链")
                        self.assertEqual(c_note.data_type, "s")
                    elif c_code.value == "00025":
                        self.assertEqual(c_note.value, "00123")
                        self.assertEqual(c_note.data_type, "s")
                    elif c_code.value == "00039":
                        self.assertEqual(cell_text(c_note.value), "")
            else:
                self.assertNotIn("商品备注", head)

        # 按客户汇总去重：c1 含 {p1,p2}=27，c2 含 {p1,p3}=32，合计去重仍为 42
        rep_party = s.get("/reports/orders", side="sales", group="party", since=day1, until=day1)
        by_party = {x["name"]: x for x in rep_party["rows"]}
        self.assertEqual((D(by_party["东城超市"]["stock"]), D(by_party["西城便利"]["stock"]), D(rep_party["stock"])), (D(27), D(32), D(42)))

        # 验证商品备注更新与商品图片更新实时生效（读原商品档案，不保留旧图）
        img3 = self.upload(s, JPG)
        s.put(
            f"/products/{p1}",
            {
                "code": "00018", "name": "冰红茶", "spec": "500ml", "category": cat, "brand": "茶派",
                "unit": "瓶", "barcode": "0069000180001", "buy_price": "3", "trade_price": "10",
                "note": "更新后的商品备注", "image": img3,
                "units": [{"name": "箱", "factor": "12", "barcode": "0079000180001"}],
            },
        )
        s.put(
            f"/products/{p2}",
            {
                "code": "00025", "name": "苏打水", "spec": "330ml", "category": cat, "brand": "元气",
                "unit": "瓶", "barcode": "0069000250002", "buy_price": "4", "trade_price": "12",
                "note": "", "image": None,
            },
        )
        for grp in ("product", "detail"):
            updated = s.get("/reports/orders", side="sales", group=grp, since=day1, until=day1)
            p1_rows = [x for x in updated["rows"] if x["product"] == p1]
            p2_rows = [x for x in updated["rows"] if x["product"] == p2]
            self.assertTrue(p1_rows and all(x["product_note"] == "更新后的商品备注" and x["image"] == img3 for x in p1_rows))
            self.assertTrue(p2_rows and all(x["product_note"] == "" and x["image"] is None for x in p2_rows))
        self.assertEqual(s.get(f"/files/{img3}"), JPG)
        self.assertEqual(s.get("/reports/orders", side="sales", product_note="更新后的商品备注")["docs"], 2)
        self.assertEqual(s.get("/reports/orders", side="sales", product_note="100%冷链")["count"], 0)

        # OpenAPI 下载契约未破坏
        from erp.main import app
        op = app.openapi()["paths"]["/api/export/orders"]["get"]
        self.assertEqual(list(op["responses"]["200"]["content"]), ["application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"])
        self.assertIn("product_note", {p["name"] for p in op["parameters"]})
        check(self, s.id)

    def test_multipage_export_and_limit_with_product_note(self):
        """带商品备注筛选的跨页导出取齐全部行、超限 413 拒绝、日期倒挂 422。"""
        from erp import order_report

        s = Shop("备注跨页导出")
        cus, sup = s.party("customer", "客户甲"), s.party("supplier", "供商甲")
        matched = [
            s.product(f"冷链品{i}", code=f"0090{i}", note=f"冷链专送_批次{i}", buy_price="2", trade_price="10")
            for i in range(5)
        ]
        other = s.product("常温品", code="00999", note="常温放置", buy_price="2", trade_price="10")
        s.doc("purchase", [(p, 10, 2) for p in (*matched, other)], party=sup)
        for i, p in enumerate(matched):
            s.doc("sale_order", [(p, i + 1, 10)], party=cus)
        s.doc("sale_order", [(other, 9, 10)], party=cus)

        rep = s.get("/reports/orders", side="sales", group="product", product_note="冷链专送_", page=1, size=50)
        self.assertEqual(rep["count"], 5)
        with patch.object(order_report, "EXPORT_PAGE_SIZE", 2):
            resp = self.export_raw(s, side="sales", group="product", product_note="冷链专送_")
        _, ws, _, head, data, total = parse_book(resp.content)
        self.assert_no_image_or_formula_in_sheet(ws, head)
        self.assertEqual(len(data), 5)
        self.assertEqual([x["商品名称"] for x in data], [r["name"] for r in rep["rows"]])
        self.assertEqual([cell_text(x["商品备注"]) for x in data], [r["product_note"] for r in rep["rows"]])
        self.assertEqual(num_cell(total["原订数量"]), D(15))
        self.assertEqual(num_cell(total["当前库存"]), D(50))

        with patch.object(order_report, "EXPORT_LIMIT", 3):
            self.refused(413, "一次最多导出 3 条", self.export_raw, s, side="sales", group="product", product_note="冷链专送_")

        self.refused(422, "开始日期不能晚于结束日期", s.get, "/reports/orders", product_note="冷链", since="2026-06-10", until="2026-06-01")
        self.refused(422, "开始日期不能晚于结束日期", self.export_raw, s, product_note="冷链", since="2026-06-10", until="2026-06-01")
        check(self, s.id)

    def test_permissions_own_only_warehouses_no_cost_and_no_stock(self):
        """仅本人、限仓、空仓、禁看成本、无库存权与直接调用 export_orders 均严格受控。"""
        from erp import db, order_report
        from erp.rules import Stop

        s = Shop("权限与商品备注")
        wh2 = s.warehouse("二仓")
        img1 = self.upload(s, PNG)
        img2 = self.upload(s, JPG)

        p1 = s.product("主仓专品", code="00501", note="VIP主仓专用 50%", image=img1, buy_price="3", trade_price="10")
        p2 = s.product("二仓专品", code="00502", note="VIP二仓专用 50%", image=img2, buy_price="4", trade_price="12")
        c1 = s.party("customer", "公共客户")
        sup = s.party("supplier", "主供应商")
        s.doc("purchase", [(p1, 10, 3)], party=sup, warehouse=s.wh)
        s.doc("purchase", [(p2, 25, 4)], party=sup, warehouse=wh2)

        def disable(who: Client, role: str):
            s.put(f"/members/{who.account}", {"name": role, "role": role, "active": False})

        # 老板在两仓各建销售和进货订单
        s.doc("sale_order", [(p1, 5, 10)], party=c1, warehouse=s.wh)
        s.doc("sale_order", [(p2, 6, 12)], party=c1, warehouse=wh2)
        s.doc("purchase_order", [(p1, 8, 3)], party=sup, warehouse=s.wh)
        s.doc("purchase_order", [(p2, 9, 4)], party=sup, warehouse=wh2)

        # 1) 未登录与无报表权拒绝
        self.refused(401, "请先登录", Client().get, "/reports/orders", product_note="VIP")
        self.refused(401, "请先登录", Client().get, "/export/orders", product_note="VIP")

        no_rep = s.staff("sales", perms=["sale.view", "buy.view", "stock.view"], see_cost=True, own_only=False)
        self.refused(403, "查看报表", no_rep.get, "/reports/orders", side="sales", product_note="VIP")
        self.refused(403, "查看报表", self.export_raw, no_rep, side="sales", product_note="VIP")
        disable(no_rep, "sales")

        # 2) 禁看成本且无库存权：进货拒绝，销售允许且读图/读商品备注正常，不泄成本与库存列
        no_cost = s.staff("manager", perms=["report.view", "sale.view", "buy.view"], see_cost=False, own_only=False)
        self.refused(403, "成本和利润", no_cost.get, "/reports/orders", side="purchases", product_note="VIP")
        self.refused(403, "成本和利润", self.export_raw, no_cost, side="purchases", product_note="VIP")
        for grp in ("product", "detail"):
            r_nc = no_cost.get("/reports/orders", side="sales", group=grp, product_note="50%")
            self.assertEqual(r_nc["docs"], 2)
            self.assertFalse(keys(r_nc) & (SECRET_KEYS | {"stock"}))
            by_prod = {x["product"]: x for x in r_nc["rows"]}
            self.assertEqual((by_prod[p1]["image"], by_prod[p1]["product_note"]), (img1, "VIP主仓专用 50%"))
            self.assertEqual(no_cost.get(f"/files/{img1}"), PNG)
            _, ws_nc, note_nc, head_nc, data_nc, total_nc = parse_book(
                self.export_raw(no_cost, side="sales", group=grp, product_note="50%").content
            )
            self.assert_no_image_or_formula_in_sheet(ws_nc, head_nc, [img1, img2])
            self.assertNotIn("当前库存", head_nc)
            self.assertNotIn("库存", note_nc)
            for bad in SECRET_COLS:
                self.assertNotIn(bad, head_nc)
            self.assertEqual(head_nc[-1], "商品备注")
            self.assertEqual(len(data_nc), 2)
            self.assertEqual(cell_text(total_nc["商品备注"]), "")
        disable(no_cost, "manager")
        self.refused(403, "已停用", self.export_raw, no_cost, side="sales", product_note="VIP")

        # 3) 仅本人 own_only：不可靠商品备注筛出同事的单
        me_a = s.staff("sales", name="小甲", perms=["report.view", "sale.view", "sale.edit", "stock.view"], see_cost=False, own_only=True)
        me_b = s.staff("sales", name="小乙", perms=["report.view", "sale.view", "sale.edit", "stock.view"], see_cost=False, own_only=True)
        p_only_b = s.product("乙独有品", code="00503", note="仅小乙私密备注", buy_price="3", trade_price="9")
        own_so = s.doc("sale_order", [(p1, 2, 10)], who=me_a, party=c1, warehouse=s.wh)
        s.doc("sale_order", [(p_only_b, 7, 9)], who=me_b, party=c1, warehouse=s.wh)

        r_a_hit = me_a.get("/reports/orders", side="sales", group="detail", product_note="VIP主仓")
        self.assertEqual({x["doc"] for x in r_a_hit["rows"]}, {own_so})
        self.assertEqual(D(r_a_hit["order_qty"]), D(2))
        self.assertEqual(me_a.get("/reports/orders", side="sales", group="detail", product_note="仅小乙私密备注")["count"], 0)
        _, _, _, _, data_a_miss, total_a_miss = parse_book(
            self.export_raw(me_a, side="sales", group="detail", product_note="仅小乙私密备注").content
        )
        self.assertEqual((data_a_miss, total_a_miss), ([], None))
        disable(me_a, "sales")
        disable(me_b, "sales")

        # 4) 限仓与空仓：二仓财务搜主仓商品备注返回 0，搜二仓商品备注仅见二仓单与二仓库存
        wh2_staff = s.staff("finance", perms=["report.view", "sale.view", "buy.view", "stock.view"], see_cost=True, own_only=False, warehouses=[wh2])
        self.assertEqual(wh2_staff.get("/reports/orders", side="sales", product_note="VIP主仓")["count"], 0)
        _, _, _, _, d_wh1_miss, t_wh1_miss = parse_book(
            self.export_raw(wh2_staff, side="sales", group="product", product_note="VIP主仓").content
        )
        self.assertEqual((d_wh1_miss, t_wh1_miss), ([], None))
        r_wh2_hit = wh2_staff.get("/reports/orders", side="sales", group="product", product_note="VIP二仓")
        self.assertEqual((r_wh2_hit["docs"], D(r_wh2_hit["order_qty"]), D(r_wh2_hit["stock"])), (1, D(6), D(25)))
        self.assertEqual(r_wh2_hit["rows"][0]["image"], img2)
        _, _, _, _, d_wh2_hit, t_wh2_hit = parse_book(
            self.export_raw(wh2_staff, side="sales", group="product", product_note="VIP二仓").content
        )
        self.assertEqual((len(d_wh2_hit), num_cell(t_wh2_hit["原订数量"]), num_cell(t_wh2_hit["当前库存"])), (1, D(6), D(25)))
        self.assertEqual(d_wh2_hit[0]["商品备注"], "VIP二仓专用 50%")
        self.assertEqual(wh2_staff.get("/reports/orders", side="sales", warehouse=s.wh, product_note="VIP")["count"], 0)
        disable(wh2_staff, "finance")

        empty_wh = s.staff("finance", perms=["report.view", "sale.view", "buy.view", "stock.view"], see_cost=True, own_only=False, warehouses=[])
        self.assertEqual(empty_wh.get("/reports/orders", side="sales", product_note="VIP")["count"], 0)
        _, _, _, _, d_ew, t_ew = parse_book(self.export_raw(empty_wh, side="sales", product_note="VIP").content)
        self.assertEqual((d_ew, t_ew), ([], None))

        # 5) 直接调用 export_orders 仍校验权限且遵守 product_note 与异仓库存
        async def direct_check():
            conn = await asyncpg.connect(DB.url("erp_app", "biz0"))
            await db._prepare(conn)
            try:
                async with conn.transaction():
                    me = dict(await conn.fetchrow("SELECT * FROM enter($1, $2)", s.id, s.account))
                    w = db.Work(conn, s.id, s.account, me)
                    w.full = False
                    w.perms = {"sale.view", "stock.view"}
                    with self.assertRaises(Stop) as err:
                        await order_report.export_orders(w, side="sales", product_note="VIP")
                    self.assertEqual(err.exception.status, 403)
                    self.assertIn("查看报表", err.exception.message)

                    w.perms = {"report.view", "sale.view", "stock.view"}
                    w.warehouses = [s.wh]
                    w.stock_warehouses = [wh2]
                    resp = await order_report.export_orders(w, side="sales", group="product", product_note="VIP")
                    _, ws, _, head, data, total = parse_book(resp.body)
                    self.assert_no_image_or_formula_in_sheet(ws, head, [img1, img2])
                    # s.wh 下 p1 有老板 5 件 + 小甲 2 件 = 7 件；库存限 wh2 时 p1 在 wh2 库存为 0
                    self.assertEqual((len(data), num_cell(total["原订数量"]), num_cell(total["当前库存"])), (1, D(7), D(0)))
                    self.assertEqual(data[0]["商品备注"], "VIP主仓专用 50%")

                    w.stock_warehouses = [s.wh]
                    resp2 = await order_report.export_orders(w, side="sales", group="product", product_note="VIP")
                    _, _, _, _, data2, total2 = parse_book(resp2.body)
                    self.assertEqual((len(data2), num_cell(total2["原订数量"]), num_cell(total2["当前库存"])), (1, D(7), D(10)))
            finally:
                await conn.close()

        asyncio.run(direct_check())
        check(self, s.id)

    def test_cross_company_isolation_for_product_note_and_images(self):
        """跨企业严格隔离：备注筛选、导出、图片接口均不串企业，恶意或旧图 ID 不得暴露他企文件。"""
        a, b = Shop("甲饮料"), Shop("乙食品")
        img_a = self.upload(a, PNG)
        img_b = self.upload(b, JPG)

        pa = a.product("甲可乐", code="00001", note="甲企独有备注 100%", image=img_a, buy_price="2", trade_price="10")
        # 保存时就拒绝乙企的 file.id 和不存在的 file.id
        for bad in (img_b, 99999999):
            self.refused(422, "重新上传商品图片", a.product, "甲冒用图品", image=bad)
        # 旧数据里可能已有这样的记录，直接写库模拟。报表仍不得暴露他企/无效图片 ID
        pa_bad_img = a.product("甲异常图品", code="00002", note="甲异常图备注", buy_price="2", trade_price="8")
        pa_missing_img = a.product("甲缺失图品", code="00003", note="甲缺失图备注", buy_price="2", trade_price="6")
        for ref, bad in ((pa_bad_img, img_b), (pa_missing_img, 99999999)):
            self.assertEqual(len(db_rows("UPDATE product SET image=$2 WHERE id=$1 RETURNING id", ref, bad)), 1)
        pb = b.product("乙饼干", code="00001", note="乙企机密备注 100%", image=img_b, buy_price="3", trade_price="20")

        ca, sa = a.party("customer", "甲客户"), a.party("supplier", "甲供商")
        cb, sb = b.party("customer", "乙客户"), b.party("supplier", "乙供商")
        a.doc("purchase", [(pa, 12, 2), (pa_bad_img, 5, 2), (pa_missing_img, 4, 2)], party=sa)
        b.doc("purchase", [(pb, 88, 3)], party=sb)
        a.doc("sale_order", [(pa, 5, 10), (pa_bad_img, 2, 8), (pa_missing_img, 1, 6)], party=ca)
        b.doc("sale_order", [(pb, 9, 20)], party=cb)

        # 1) 图片接口 RLS 隔离保持不变：甲不能读乙图，乙不能读甲图
        self.assertEqual(a.get(f"/files/{img_a}"), PNG)
        self.assertEqual(b.get(f"/files/{img_b}"), JPG)
        self.refused(404, "图片不存在", a.get, f"/files/{img_b}")
        self.refused(404, "图片不存在", b.get, f"/files/{img_a}")

        # 2) 甲企报表不得返回乙企图片 ID 或不存在的图片 ID
        for grp in ("product", "detail"):
            ra = a.get("/reports/orders", side="sales", group=grp)
            by_p = {x["product"]: x for x in ra["rows"]}
            self.assertEqual(by_p[pa]["image"], img_a)
            self.assertIsNone(by_p[pa_bad_img]["image"])
            self.assertIsNone(by_p[pa_missing_img]["image"])
            self.assertNotIn("乙企机密备注", str(ra))

        # 3) 甲按乙备注筛为 0，乙按甲备注筛为 0
        self.assertEqual(a.get("/reports/orders", side="sales", product_note="乙企机密备注")["count"], 0)
        self.assertEqual(b.get("/reports/orders", side="sales", product_note="甲企独有备注")["count"], 0)
        _, _, _, _, d_zero, t_zero = parse_book(self.export_raw(a, side="sales", product_note="乙企机密备注").content)
        self.assertEqual((d_zero, t_zero), ([], None))

        # 4) 并发按相同关键词 "100%" 查询和导出，两家企业互不串数串备注
        with ThreadPoolExecutor(4) as pool:
            futs = [
                pool.submit(self.export_raw, who, side="sales", group="detail", product_note="100%")
                for who in (a, b, a, b)
            ]
            raws = [f.result().content for f in futs]

        for raw, good_note, bad_note, want_qty, want_stock in (
            (raws[0], "甲企独有备注 100%", "乙企机密备注", D(5), D(12)),
            (raws[1], "乙企机密备注 100%", "甲企独有备注", D(9), D(88)),
            (raws[2], "甲企独有备注 100%", "乙企机密备注", D(5), D(12)),
            (raws[3], "乙企机密备注 100%", "甲企独有备注", D(9), D(88)),
        ):
            _, ws, _, head, data, total = parse_book(raw)
            self.assert_no_image_or_formula_in_sheet(ws, head, [img_a, img_b])
            self.assertEqual(len(data), 1)
            self.assertEqual(data[0]["商品备注"], good_note)
            self.assertNotIn(bad_note, str(data))
            self.assertEqual((num_cell(total["原订数量"]), num_cell(total["当前库存"])), (want_qty, want_stock))

        # 5) 兼职员工切换企业后，报表、备注、图片 ID 和图片接口全部随之切换，严禁旧图串企业
        fin = a.staff("finance")
        code = b.post("/members", {"phone": fin.phone, "name": "兼职财务", "role": "finance"})["code"]
        fin.post("/join", {"company": b.id, "code": code, "password": "onlyme123"})
        fin = Client().login(fin.phone, "onlyme123")

        fin.post("/choose", {"company": a.id})
        ra_fin = fin.get("/reports/orders", side="sales", group="product", product_note="100%")
        self.assertEqual((len(ra_fin["rows"]), ra_fin["rows"][0]["image"], ra_fin["rows"][0]["product_note"]), (1, img_a, "甲企独有备注 100%"))
        self.assertEqual(fin.get(f"/files/{img_a}"), PNG)
        self.refused(404, "图片不存在", fin.get, f"/files/{img_b}")

        fin.post("/choose", {"company": b.id})
        rb_fin = fin.get("/reports/orders", side="sales", group="product", product_note="100%")
        self.assertEqual((len(rb_fin["rows"]), rb_fin["rows"][0]["image"], rb_fin["rows"][0]["product_note"]), (1, img_b, "乙企机密备注 100%"))
        self.assertEqual(fin.get(f"/files/{img_b}"), JPG)
        self.refused(404, "图片不存在", fin.get, f"/files/{img_a}")
        _, ws_b, _, head_b, data_b, total_b = parse_book(
            self.export_raw(fin, side="sales", group="product", product_note="100%").content
        )
        self.assert_no_image_or_formula_in_sheet(ws_b, head_b, [img_a, img_b])
        self.assertEqual((data_b[0]["商品备注"], num_cell(total_b["当前库存"])), ("乙企机密备注 100%", D(88)))

        check(self, a.id)
        check(self, b.id)


if __name__ == "__main__":
    unittest.main()
