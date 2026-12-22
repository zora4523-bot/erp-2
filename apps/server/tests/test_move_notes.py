"""W054 商品收发明细：商品图像、商品档案备注与单据备注区分检索、权限隔离及真实工作簿验收测试。"""
import asyncio
import datetime as dt
import io
import math
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from copy import copy
from unittest.mock import patch
from urllib.parse import quote

from openpyxl import load_workbook

from .support import DB, Client, D, Fail, Shop, check

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
JPG = b"\xff\xd8\xff\xe0" + b"\x00" * 64
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

COST_KEYS = {"cost", "unit_cost", "after_cost", "came_cost", "went_cost", "after_cost_note"}
SECRET_KEYS = {"buy_price", "profit", "gross", "stock_value", "all_value", "last"} | COST_KEYS

HEAD_WITH_COST = [
    "时间", "单据日期", "业务类型", "业务单号", "仓库",
    "商品编号", "商品名称", "规格", "品牌", "类别", "条码", "单位",
    "往来单位", "制单人", "变动数量", "结存数量",
    "单位成本", "金额", "结存成本", "单据备注", "商品档案备注",
]
HEAD_NO_COST = [
    "时间", "单据日期", "业务类型", "业务单号", "仓库",
    "商品编号", "商品名称", "规格", "品牌", "类别", "条码", "单位",
    "往来单位", "制单人", "变动数量", "结存数量",
    "单据备注", "商品档案备注",
]


def all_keys(x) -> set[str]:
    if isinstance(x, dict):
        return set(x) | {k for v in x.values() for k in all_keys(v)}
    if isinstance(x, list):
        return {k for v in x for k in all_keys(v)}
    return set()


def read_book(raw: bytes):
    wb = load_workbook(io.BytesIO(raw))
    ws = wb.active
    rows = [list(r) for r in ws.iter_rows(values_only=True)]
    return wb, ws, rows


def num_cell(val) -> D:
    assert isinstance(val, (int, float)) and not isinstance(val, bool), f"数值格不能是文本或布尔值: {val!r}"
    if isinstance(val, float):
        assert not (math.copysign(1.0, val) < 0 and val == 0.0), f"发现 -0.0: {val!r}"
    return D(str(val))


class MoveNotesAndImages(unittest.TestCase):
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
        r = client.http.get("/export/stock-moves", params={k: v for k, v in params.items() if v is not None})
        if r.status_code >= 400:
            raise Fail(r)
        return r

    def test_image_and_current_product_note_distinct_from_doc_and_line_note(self):
        """商品图像 p.image 与当前档案备注 product.note 独立返回，修改商品资料后反映当前档案，不混同单据备注或历史行备注。"""
        s = Shop("图像与备注区分")
        img1 = self.upload(s, PNG)
        img2 = self.upload(s, JPG)
        v = s.party("supplier", "供货商甲")
        c = s.party("customer", "客户甲")

        p_img = s.product("冷链鲜奶", code="00101", barcode="0069000101001", buy_price="6", trade_price="10", image=img1, note="原档案冷链保存")
        p_blank = s.product("常温饼干", code="00102", barcode="0069000102002", buy_price="4", trade_price="8", image=None, note="")

        buy_doc = s.doc(
            "purchase",
            [
                {"product": p_img, "qty": "10", "price": "6", "note": "历史进货行注A"},
                {"product": p_blank, "qty": "8", "price": "4", "note": "历史进货行注B"},
            ],
            party=v,
            note="采购单头备注",
        )
        sale_doc = s.doc(
            "sale",
            [{"product": p_img, "qty": "3", "price": "10", "note": "历史销售行注C"}],
            party=c,
            note="销售单头备注",
        )

        # 初查：带图商品返回 image=img1 与 product_note；无图商品返回 image=None 与空 product_note
        res_img = s.get("/stock/moves", product=p_img, size=20)
        self.assertEqual(res_img["count"], 2)
        by_doc = {r["doc"]: r for r in res_img["rows"]}
        self.assertEqual(by_doc[buy_doc]["image"], img1)
        self.assertEqual(by_doc[buy_doc]["product_note"], "原档案冷链保存")
        self.assertEqual(by_doc[buy_doc]["note"], "采购单头备注")
        self.assertEqual(by_doc[sale_doc]["image"], img1)
        self.assertEqual(by_doc[sale_doc]["product_note"], "原档案冷链保存")
        self.assertEqual(by_doc[sale_doc]["note"], "销售单头备注")
        self.assertEqual(s.get(f"/files/{img1}"), PNG)

        res_blank = s.get("/stock/moves", product=p_blank, size=20)
        self.assertEqual(res_blank["count"], 1)
        self.assertIsNone(res_blank["rows"][0]["image"])
        self.assertEqual(res_blank["rows"][0]["product_note"], "")
        self.assertEqual(res_blank["rows"][0]["note"], "采购单头备注")

        # 修改商品当前档案的图片与备注：历史流水立即反映当前商品档案，而非历史行备注
        s.put(
            f"/products/{p_img}",
            {
                "name": "冷链鲜奶",
                "code": "00101",
                "barcode": "0069000101001",
                "unit": "瓶",
                "buy_price": "6",
                "trade_price": "10",
                "image": img2,
                "note": "新档案常温避光",
            },
        )
        updated = s.get("/stock/moves", product=p_img, size=20)
        self.assertEqual(updated["count"], 2)
        self.assertTrue(all(r["image"] == img2 and r["product_note"] == "新档案常温避光" for r in updated["rows"]))
        self.assertEqual({r["note"] for r in updated["rows"]}, {"采购单头备注", "销售单头备注"})
        self.assertEqual(s.get(f"/files/{img2}"), JPG)

        # 旧档案备注、历史行备注与交叉备注均不会误命中
        self.assertEqual(s.get("/stock/moves", product_note="原档案冷链")["count"], 0)
        self.assertEqual(s.get("/stock/moves", product_note="新档案常温")["count"], 2)
        self.assertEqual(s.get("/stock/moves", product_note="历史进货行注A")["count"], 0)
        self.assertEqual(s.get("/stock/moves", doc_note="历史销售行注C")["count"], 0)
        self.assertEqual(s.get("/stock/moves", doc_note="新档案常温")["count"], 0)
        self.assertEqual(s.get("/stock/moves", product_note="销售单头备注")["count"], 0)

        # 清空商品图片后返回 image=None
        s.put(
            f"/products/{p_img}",
            {
                "name": "冷链鲜奶",
                "code": "00101",
                "barcode": "0069000101001",
                "unit": "瓶",
                "buy_price": "6",
                "trade_price": "10",
                "image": None,
                "note": "新档案常温避光",
            },
        )
        self.assertTrue(all(r["image"] is None for r in s.get("/stock/moves", product=p_img)["rows"]))
        check(self, s.id)

    def test_separate_combined_note_filters_wildcards_q_compat_and_sums(self):
        """product_note / doc_note 分开与叠加检索、通配符转义、原 q/product_q 兼容，及 API/汇总/Excel 一致。"""
        s = Shop("备注检索与通配符")
        v = s.party("supplier", "总代理")
        c = s.party("customer", "王记便利")

        p_wild = s.product("特供水", code="00201", brand="清泉甲", buy_price="5", trade_price="10", note="折扣100%正品_特供\\A类")
        p_plain = s.product("普通水", code="00202", brand="清泉乙", buy_price="4", trade_price="8", note="折扣1000正品X特供B类")
        p_multi = s.product("冷链奶", code="00203", brand="牧场丙", buy_price="6", trade_price="12", note="易碎 冷链 进口")

        d_wild_buy = s.doc("purchase", [(p_wild, 10, 5)], party=v, note="加急50%_单据\\01")
        d_plain_buy = s.doc("purchase", [(p_plain, 8, 4)], party=v, note="加急500X单据01")
        d_wild_sale = s.doc("sale", [(p_wild, 4, 10)], party=c, note="客户直发 普通单")
        s.doc("purchase", [(p_multi, 6, 6)], party=v, note="常规补货")
        d_multi_sale = s.doc("sale", [(p_multi, 2, 12)], party=c, note="易碎 冷链 直达")

        # 1) product_note 通配符（%、_、\）严格转义，不得误命中普通字符
        self.assertEqual({r["doc"] for r in s.get("/stock/moves", product_note="100%")["rows"]}, {d_wild_buy, d_wild_sale})
        self.assertEqual({r["doc"] for r in s.get("/stock/moves", product_note="正品_特供")["rows"]}, {d_wild_buy, d_wild_sale})
        self.assertEqual({r["doc"] for r in s.get("/stock/moves", product_note="\\A类")["rows"]}, {d_wild_buy, d_wild_sale})
        self.assertEqual({r["doc"] for r in s.get("/stock/moves", product_note="%")["rows"]}, {d_wild_buy, d_wild_sale})
        self.assertEqual({r["doc"] for r in s.get("/stock/moves", product_note="_")["rows"]}, {d_wild_buy, d_wild_sale})

        # 2) doc_note 通配符（%、_、\）严格转义
        self.assertEqual([r["doc"] for r in s.get("/stock/moves", doc_note="50%")["rows"]], [d_wild_buy])
        self.assertEqual([r["doc"] for r in s.get("/stock/moves", doc_note="50%_单据")["rows"]], [d_wild_buy])
        self.assertEqual([r["doc"] for r in s.get("/stock/moves", doc_note="\\01")["rows"]], [d_wild_buy])
        self.assertEqual([r["doc"] for r in s.get("/stock/moves", doc_note="%")["rows"]], [d_wild_buy])
        self.assertEqual([r["doc"] for r in s.get("/stock/moves", doc_note="_")["rows"]], [d_wild_buy])
        self.assertEqual([r["doc"] for r in s.get("/stock/moves", doc_note="500X")["rows"]], [d_plain_buy])

        # 3) 多词叠加与仅空白参数
        self.assertEqual(s.get("/stock/moves", product_note="易碎 进口")["count"], 2)
        self.assertEqual(s.get("/stock/moves", product_note="易碎 出口")["count"], 0)
        self.assertEqual([r["doc"] for r in s.get("/stock/moves", doc_note="易碎 直达")["rows"]], [d_multi_sale])
        self.assertEqual(s.get("/stock/moves", doc_note="易碎 延误")["count"], 0)
        self.assertEqual(s.get("/stock/moves", product_note="   ", doc_note="   ")["count"], 5)

        # 4) product_note 与 doc_note 叠加，汇总与 Excel 一致
        only_prod = s.get("/stock/moves", product_note="100%")
        self.assertEqual((only_prod["count"], D(only_prod["came"]), D(only_prod["went"]), D(only_prod["came_cost"]), D(only_prod["went_cost"])),
                         (2, 10, 4, 50, 20))

        both_sale = s.get("/stock/moves", product_note="100%", doc_note="客户直发")
        self.assertEqual((both_sale["count"], D(both_sale["came"]), D(both_sale["went"]), D(both_sale["came_cost"]), D(both_sale["went_cost"])),
                         (1, 0, 4, 0, 20))
        self.assertEqual([r["doc"] for r in both_sale["rows"]], [d_wild_sale])

        both_buy = s.get("/stock/moves", product_note="100%", doc_note="50%")
        self.assertEqual((both_buy["count"], D(both_buy["came"]), D(both_buy["went"]), D(both_buy["came_cost"]), D(both_buy["went_cost"])),
                         (1, 10, 0, 50, 0))
        self.assertEqual([r["doc"] for r in both_buy["rows"]], [d_wild_buy])

        both_miss = s.get("/stock/moves", product_note="100%", doc_note="直达")
        self.assertEqual((both_miss["count"], D(both_miss["came"]), D(both_miss["went"])), (0, 0, 0))

        # 5) 原 q / product_q 保持完整兼容，并可与 product_note / doc_note 组合
        self.assertEqual([r["doc"] for r in s.get("/stock/moves", q="客户直发")["rows"]], [d_wild_sale])
        self.assertEqual([r["doc"] for r in s.get("/stock/moves", q="50%")["rows"]], [d_wild_buy])
        self.assertEqual({r["doc"] for r in s.get("/stock/moves", q="清泉甲")["rows"]}, {d_wild_buy, d_wild_sale})
        self.assertEqual([r["doc"] for r in s.get("/stock/moves", product_q="清泉乙")["rows"]], [d_plain_buy])

        combo_params = {"product_q": "清泉甲", "product_note": "100%", "doc_note": "客户直发", "q": "王记"}
        combo_api = s.get("/stock/moves", **combo_params)
        self.assertEqual([r["doc"] for r in combo_api["rows"]], [d_wild_sale])
        _, _, combo_rows = read_book(self.export_raw(s, **combo_params).content)
        self.assertEqual(combo_rows[1], HEAD_WITH_COST)
        self.assertEqual(len(combo_rows) - 2, combo_api["count"])
        idx = {name: i for i, name in enumerate(combo_rows[1])}
        self.assertEqual(combo_rows[2][idx["单据备注"]], "客户直发 普通单")
        self.assertEqual(combo_rows[2][idx["商品档案备注"]], "折扣100%正品_特供\\A类")
        self.assertEqual(num_cell(combo_rows[2][idx["变动数量"]]), D("-4"))
        check(self, s.id)

    def test_inventory_source_drill_uses_matched_products_and_retains_brand(self):
        s = Shop("从收发存查来源")
        v, c, other = s.party("supplier"), s.party(), s.warehouse("另一仓")
        p = s.product("水", code="100%_水", brand="泉", buy_price="3", trade_price="6")
        q = s.product("茶", code="1000茶", brand="泉水", buy_price="4", trade_price="8")
        buy = s.doc("purchase", [(p, 9, 3), (q, 7, 4)], party=v)
        s.doc("purchase", [(p, 1, 3)], party=v, warehouse=other)
        sale = s.doc("sale", [(p, 2, 6), (q, 2, 8)], party=c, note="送货 95%")
        span = dict(since=s.today, until=s.today, warehouse=s.wh)
        pick = dict(**span, account=s.account, doc_note="送货 95%", brand="泉")
        rows = s.get("/stock/moves", **pick)["rows"]
        self.assertEqual([(r["doc"], r["product"]) for r in rows], [(sale, p)])
        self.assertEqual(s.get("/stock/moves", **pick, source="purchase")["count"], 0)

        source = dict(**pick, source="purchase", match_products=True)
        moves = s.get("/stock/moves", **source)
        self.assertEqual([(r["doc"], r["product"]) for r in moves["rows"]], [(buy, p)])
        self.assertEqual(D(moves["came"]), 9)
        self.assertEqual(s.get("/stock/moves", **(source | {"brand": "泉水"}))["rows"][0]["product"], q)
        self.assertEqual(s.get("/stock/moves", **(source | {"warehouse": other}))["count"], 0)
        self.assertEqual(s.get("/stock/moves", **(source | {"account": -1}))["count"], 0)
        self.assertEqual(s.get("/stock/moves", **(source | {"brand": "", "product_q": "%_"}))["count"], 1)
        inventory = s.get("/reports/inventory", **span, group="kind", maker=s.account, note="95%", q="%_")
        self.assertEqual(D(inventory["in_qty"]), D(moves["came"]))
        _, _, book = read_book(self.export_raw(s, **source).content)
        self.assertIn("筛选商品", book[0][0])
        self.assertEqual(len(book), 3)
        self.assertEqual(book[2][book[1].index("商品编号")], "100%_水")
        self.assertEqual(D(book[2][book[1].index("变动数量")]), 9)

        restricted = s.staff("sales", name="普通销售", perms=["stock.view", "sale.view"])
        for fn, args in ((restricted.get, ("/stock/moves",)), (self.export_raw, (restricted,))):
            self.refused(403, "查看报表", fn, *args, **source)
        s.act(sale, "void")
        self.assertEqual(s.get("/stock/moves", **source)["count"], 0)
        check(self, s.id)

    def test_duplicate_product_lines_never_amplify_or_cross_party(self):
        """同一张单重复录入同一商品多行时，绝不放大流水行数、合计或串出其他客户。"""
        s = Shop("重复行防放大")
        img = self.upload(s, PNG)
        v = s.party("supplier", "总供货商")
        c1 = s.party("customer", "客户甲")
        c2 = s.party("customer", "客户乙")
        p = s.product("矿泉水", code="00301", buy_price="5", trade_price="10", image=img, note="档案备注独一份")

        # 单张进货单含 3 行同一商品（不同行备注）
        buy_doc = s.doc(
            "purchase",
            [
                {"product": p, "qty": "5", "price": "5", "note": "进货行1"},
                {"product": p, "qty": "3", "price": "5", "note": "进货行2"},
                {"product": p, "qty": "2", "price": "5", "note": "进货行3"},
            ],
            party=v,
            note="三行同品进货",
        )
        # 给客户甲的单张销售单含 2 行同一商品（正常行 + 赠品行）
        sale_c1 = s.doc(
            "sale",
            [
                {"product": p, "qty": "2", "price": "10", "note": "甲正常行"},
                {"product": p, "qty": "1", "price": "0", "gift": True, "note": "甲赠品行"},
            ],
            party=c1,
            note="两行同品销售甲",
        )
        # 给客户乙的单张销售单含 2 行同一商品
        sale_c2 = s.doc(
            "sale",
            [
                {"product": p, "qty": "1", "price": "10", "note": "乙第一行"},
                {"product": p, "qty": "1", "price": "10", "note": "乙第二行"},
            ],
            party=c2,
            note="两行同品销售乙",
        )

        # 总流水应为 3 + 2 + 2 = 7 行，严禁笛卡尔放大
        all_p = s.get("/stock/moves", product=p, product_note="档案备注独一份", size=50)
        self.assertEqual((all_p["count"], len(all_p["rows"])), (7, 7))
        self.assertEqual((D(all_p["came"]), D(all_p["went"]), D(all_p["came_cost"]), D(all_p["went_cost"])), (10, 5, 50, 25))
        self.assertTrue(all(r["image"] == img and r["product_note"] == "档案备注独一份" for r in all_p["rows"]))

        # 按单据备注分别筛选，数量与客户严格对应，不放大、不串客户
        m_buy = s.get("/stock/moves", product=p, doc_note="三行同品进货", size=20)
        self.assertEqual((m_buy["count"], D(m_buy["came"]), D(m_buy["went"])), (3, 10, 0))
        self.assertTrue(all(r["doc"] == buy_doc and r["party_name"] == "总供货商" for r in m_buy["rows"]))

        m_c1 = s.get("/stock/moves", product=p, doc_note="两行同品销售甲", size=20)
        self.assertEqual((m_c1["count"], D(m_c1["came"]), D(m_c1["went"])), (2, 0, 3))
        self.assertTrue(all(r["doc"] == sale_c1 and r["party_name"] == "客户甲" for r in m_c1["rows"]))

        m_c2 = s.get("/stock/moves", product=p, doc_note="两行同品销售乙", size=20)
        self.assertEqual((m_c2["count"], D(m_c2["came"]), D(m_c2["went"])), (2, 0, 2))
        self.assertTrue(all(r["doc"] == sale_c2 and r["party_name"] == "客户乙" for r in m_c2["rows"]))

        # 行备注不可被错误连接或搜出
        for line_note in ("进货行1", "甲赠品行", "乙第二行"):
            self.assertEqual(s.get("/stock/moves", product_note=line_note)["count"], 0)
            self.assertEqual(s.get("/stock/moves", doc_note=line_note)["count"], 0)

        # Excel 导出同样严格 7 条，不放大
        _, _, xrows = read_book(self.export_raw(s, product=p, product_note="档案备注独一份").content)
        self.assertEqual(len(xrows) - 2, 7)
        idx = {name: i for i, name in enumerate(xrows[1])}
        qtys = [num_cell(r[idx["变动数量"]]) for r in xrows[2:]]
        self.assertEqual(sum((q for q in qtys if q > 0), D(0)), D(10))
        self.assertEqual(sum((-q for q in qtys if q < 0), D(0)), D(5))
        check(self, s.id)

    def test_permissions_doc_vis_own_only_warehouse_and_cost_no_leak(self):
        """无权限、仅本人、无原单权、限仓、无成本权限下，doc_note 与导出严禁泄露任何受限单据或成本。"""
        s = Shop("备注权限边界")
        s.put("/settings", {"points_rate": "1"})
        wh2 = s.warehouse("分仓")
        img = self.upload(s, PNG)
        p = s.product("可乐", code="00401", brand="可口", buy_price="3", trade_price="8", retail_price="8", image=img, note="公开商品档案注")
        c_a = s.party("customer", "甲的客户")
        c_b = s.party("customer", "乙的客户")
        c_ex = s.party("customer", "积分会员")
        v = s.party("supplier", "机密供应商")

        # 1) 未登录与无 stock.view 权限直接拒绝（测完停用以遵守试用席位上限）
        self.refused(401, "请先登录", Client().get, "/stock/moves", product_note="公开", doc_note="备注")
        self.refused(401, "请先登录", self.export_raw, Client(), product_note="公开", doc_note="备注")
        no_stock = s.staff("sales", name="无库存权", perms=["sale.view", "sale.edit"])
        self.refused(403, "查看库存", no_stock.get, "/stock/moves", product_note="公开", doc_note="备注")
        self.refused(403, "查看库存", self.export_raw, no_stock, product_note="公开", doc_note="备注")
        s.put(f"/members/{no_stock.account}", {"name": "无库存权", "role": "sales", "active": False})

        sales_a = s.staff("sales", name="销售甲", perms=["sale.view", "sale.edit", "stock.view"], warehouses=[s.wh])
        sales_b = s.staff("sales", name="销售乙", perms=["sale.view", "sale.edit", "stock.view"], warehouses=[s.wh])
        buyer = s.staff("buyer", name="采购员")
        fin_wh2 = s.staff("finance", name="分仓财务", warehouses=[wh2])

        s.put(f"/parties/{c_a}", {"kind": "customer", "name": "甲的客户", "salesman": sales_a.account})
        s.put(f"/parties/{c_b}", {"kind": "customer", "name": "乙的客户", "salesman": sales_b.account})

        buy_wh1 = s.doc("purchase", [(p, 20, 3)], party=v, warehouse=s.wh, note="采购机密50%备注")
        buy_wh2 = s.doc("purchase", [(p, 10, 3)], party=v, warehouse=wh2, note="分仓采购备注")
        sale_a_wh1 = s.doc("sale", [(p, 2, 8)], party=c_a, warehouse=s.wh, who=sales_a, note="甲本人销售备注")
        s.doc("sale", [(p, 3, 8)], party=c_b, warehouse=s.wh, who=sales_b, note="乙私密_销售备注")
        s.doc("sale", [(p, 1, 8)], party=c_a, warehouse=wh2, salesman=sales_a.account, note="分仓甲销售备注")
        # 积分兑换（主仓，老板制单）
        s.post("/retail/checkout", {"key": uuid.uuid4().hex, "type": "sale", "party": c_ex, "warehouse": s.wh,
                                    "lines": [{"product": p, "qty": "2", "price": "8"}], "paid": "16", "note": "老板零售备注"})
        ex_doc = s.post("/exchanges", {"key": uuid.uuid4().hex, "party": c_ex, "warehouse": s.wh, "approve": True,
                                       "lines": [{"product": p, "qty": "1", "unit_points": "5"}], "note": "兑换礼盒备注"})["id"]

        # 2) 仅本人 + 限主仓 + 无成本权限的销售甲
        got_a = sales_a.get("/stock/moves", product_note="公开商品档案注", size=50)
        self.assertFalse(all_keys(got_a) & SECRET_KEYS, all_keys(got_a) & SECRET_KEYS)
        self.assertEqual(got_a["count"], 5)  # 仅主仓 5 条，不含分仓 2 条
        self.assertTrue(all(r["warehouse_name"] == "主仓库" for r in got_a["rows"]))
        self.assertTrue(all(r["image"] == img and r["product_note"] == "公开商品档案注" for r in got_a["rows"]))
        visible_a = [r for r in got_a["rows"] if r["doc"] is not None]
        self.assertEqual([r["doc"] for r in visible_a], [sale_a_wh1])
        self.assertEqual(visible_a[0]["note"], "甲本人销售备注")
        for r in got_a["rows"]:
            if r["doc"] is None:
                self.assertIsNone(r["note"])
        for secret in ("采购机密50%备注", "分仓采购备注", "乙私密_销售备注", "分仓甲销售备注", "老板零售备注", "兑换礼盒备注"):
            self.assertNotIn(secret, str(got_a))

        # 3) 反推断：销售甲传入受限单据的 doc_note（单独或叠加 product_note、通配符），API 与导出均必须 0 条
        for params in (
            {"doc_note": "采购机密50%备注"},
            {"doc_note": "50%"},
            {"doc_note": "%"},
            {"doc_note": "乙私密_销售备注"},
            {"doc_note": "_"},
            {"doc_note": "分仓采购备注"},
            {"doc_note": "分仓甲销售备注"},
            {"doc_note": "老板零售备注"},
            {"doc_note": "兑换礼盒备注"},
            {"product_note": "公开商品档案注", "doc_note": "采购机密50%备注"},
            {"product_note": "公开商品档案注", "doc_note": "乙私密_销售备注"},
            {"product_note": "公开商品档案注", "warehouse": wh2},
        ):
            self.assertEqual(sales_a.get("/stock/moves", **params)["count"], 0, params)
            _, _, xrows = read_book(self.export_raw(sales_a, **params).content)
            self.assertEqual(len(xrows), 2, params)
            self.assertEqual(xrows[1], HEAD_NO_COST)

        # 销售甲搜本人主仓单据备注正常命中，导出无成本列且不泄露隐藏单据
        own_hit = sales_a.get("/stock/moves", product_note="公开商品", doc_note="甲本人销售备注")
        self.assertEqual([r["doc"] for r in own_hit["rows"]], [sale_a_wh1])
        _, _, a_full = read_book(self.export_raw(sales_a).content)
        self.assertEqual(a_full[1], HEAD_NO_COST)
        self.assertEqual(len(a_full) - 2, 5)
        for secret in ("采购机密50%备注", "分仓采购备注", "乙私密_销售备注", "分仓甲销售备注", "老板零售备注", "兑换礼盒备注"):
            self.assertNotIn(secret, str(a_full))

        # 4) 采购员（无 sale.view）：不能通过 doc_note 搜销售单，能搜采购单
        self.assertEqual(buyer.get("/stock/moves", doc_note="甲本人销售备注")["count"], 0)
        self.assertEqual(buyer.get("/stock/moves", doc_note="乙私密_销售备注")["count"], 0)
        self.assertEqual({r["doc"] for r in buyer.get("/stock/moves", doc_note="采购")["rows"]}, {buy_wh1, buy_wh2})

        # 5) 限分仓财务（有看成本权限）：只能看分仓流水与分仓单据备注，结存成本隐藏
        self.assertEqual(fin_wh2.get("/stock/moves", doc_note="采购机密50%备注")["count"], 0)
        self.assertEqual(fin_wh2.get("/stock/moves", doc_note="甲本人销售备注")["count"], 0)
        wh2_hit = fin_wh2.get("/stock/moves", product_note="公开商品档案注", doc_note="分仓采购备注")
        self.assertEqual([r["doc"] for r in wh2_hit["rows"]], [buy_wh2])
        self.assertIsNone(wh2_hit["rows"][0]["after_cost"])
        self.assertIn("部分仓库", wh2_hit["after_cost_note"])

        # 6) 停用分仓财务后测试仓管员（无 sale.view/buy.view）：积分兑换可见单据备注但不可见会员，不能搜销售/采购单据备注
        s.put(f"/members/{fin_wh2.account}", {"name": "分仓财务", "role": "finance", "active": False})
        keeper = s.staff("keeper", name="仓管员", perms=["stock.view", "stock.edit"])
        self.assertEqual(keeper.get("/stock/moves", doc_note="采购机密50%备注")["count"], 0)
        self.assertEqual(keeper.get("/stock/moves", doc_note="甲本人销售备注")["count"], 0)
        ex_hit = keeper.get("/stock/moves", doc_note="兑换礼盒备注")
        self.assertEqual([(r["doc"], r["party_name"], r["note"]) for r in ex_hit["rows"]], [(ex_doc, None, "兑换礼盒备注")])

        # 7) 验证 stock_warehouses 与空仓库列表
        import asyncpg
        from erp import db as erp_db
        from erp import reports

        async def check_stock_warehouses():
            conn = await asyncpg.connect(DB.url("erp_app", "biz0"))
            try:
                await erp_db._prepare(conn)
                async with conn.transaction():
                    me = await conn.fetchrow("SELECT * FROM enter($1, $2)", s.id, s.account)
                    base_w = erp_db.Work(conn, s.id, s.account, dict(me) | {"seats": 5, "expires": dt.date(2099, 1, 1)})
                    w_sub = copy(base_w)
                    w_sub.warehouses = [s.wh, wh2]
                    w_sub.stock_warehouses = [wh2]
                    got = await reports.moves(w_sub, product_note="公开商品档案注", doc_note="采购机密50%备注")
                    self.assertEqual(got["count"], 0)
                    got2 = await reports.moves(w_sub, product_note="公开商品档案注", doc_note="分仓采购备注")
                    self.assertEqual([r["doc"] for r in got2["rows"]], [buy_wh2])

                    w_empty = copy(base_w)
                    w_empty.stock_warehouses = []
                    empty = await reports.moves(w_empty, product_note="公开商品档案注")
                    self.assertEqual((empty["count"], empty["rows"]), (0, []))
            finally:
                await conn.close()

        asyncio.run(check_stock_warehouses())
        check(self, s.id)

    def test_real_workbook_text_only_formula_safety_order_and_limit(self):
        """真实工作簿仅附文本，不导图/链接/公式，不调整原有列顺序与金额，超 20000 行拒绝。"""
        from erp import reports
        from erp.main import app

        op = app.openapi()["paths"]["/api/export/stock-moves"]["get"]
        self.assertEqual(list(op["responses"]["200"]["content"]), [XLSX])
        self.assertEqual(op["responses"]["200"]["content"][XLSX]["schema"]["format"], "binary")

        s = Shop("工作簿文本安全")
        s.put("/settings", {"print_title": "文本安全抬头"})
        img = self.upload(s, PNG)
        cat = s.post("/categories", {"name": "饮品"})["id"]
        v = s.party("supplier", "正规供应商")
        c = s.party("customer", "=2+2客户")
        formula_pnote = '=HYPERLINK("https://evil.example/img","点击")'
        formula_dnote = "=1+1+SUM(A1:A2)"

        p = s.product(
            "=SUM(A1:A2)",
            code="00042",
            barcode="0069000042001",
            brand="=BRAND()",
            category=cat,
            buy_price="5",
            trade_price="12",
            image=img,
            note=formula_pnote,
        )
        s.doc("purchase", [(p, 10, 5)], party=v, note=formula_dnote)
        s.doc("sale", [(p, 4, 12)], party=c, note="+2+3普通销售")
        s.doc("sale", [(p, 1, 12)], party=c, note="第二页校验单")

        # 导出真实工作簿并核对表头、顺序、数值、文本公式防护、无图无链接
        resp = self.export_raw(s)
        self.assertEqual(resp.headers["content-type"], XLSX)
        self.assertIn(f"filename*=UTF-8''{quote('商品收发明细')}.xlsx", resp.headers["content-disposition"])

        _, ws, xrows = read_book(resp.content)
        self.assertEqual(ws.title, "商品收发明细")
        self.assertEqual(ws._images, [])
        self.assertIn("文本安全抬头", xrows[0][0])
        self.assertIn("当前资料备注", xrows[0][0])
        self.assertEqual(xrows[1], HEAD_WITH_COST)

        # 用小分页取齐接口全部页，核对导出不是只导当前页且逐行完全一致
        api_rows = []
        pg = 1
        while True:
            chunk = s.get("/stock/moves", page=pg, size=1)
            api_rows += chunk["rows"]
            if len(api_rows) >= chunk["count"] or not chunk["rows"]:
                break
            pg += 1
        self.assertEqual(len(xrows) - 2, len(api_rows))
        self.assertEqual(len(api_rows), 3)

        idx = {name: i for i, name in enumerate(xrows[1])}
        for er, ar in zip(xrows[2:], api_rows):
            self.assertEqual(er[idx["商品编号"]], ar["code"])
            self.assertEqual(er[idx["条码"]], ar["barcode"])
            self.assertEqual(er[idx["单据备注"]] or "", ar["note"] or "")
            self.assertEqual(er[idx["商品档案备注"]] or "", ar["product_note"] or "")
            self.assertEqual(num_cell(er[idx["变动数量"]]), D(ar["qty"]))
            self.assertEqual(num_cell(er[idx["结存数量"]]), D(ar["after"]))
            self.assertEqual(num_cell(er[idx["单位成本"]]), D(ar["unit_cost"]))
            self.assertEqual(num_cell(er[idx["金额"]]), D(ar["cost"]))
            self.assertEqual(num_cell(er[idx["结存成本"]]), D(ar["after_cost"]))

        # 工作簿内不得有任何公式单元格、超链接对象或图片接口链接
        for row in ws.iter_rows():
            for cell in row:
                self.assertNotEqual(cell.data_type, "f", f"禁止公式单元格: {cell.coordinate}={cell.value!r}")
                self.assertIsNone(cell.hyperlink, f"禁止超链接: {cell.coordinate}")
                if isinstance(cell.value, str):
                    self.assertNotIn("/api/files/", cell.value)
                    self.assertNotIn(f"/files/{img}", cell.value)

        # 前导零与等号开头文本必须是 data_type == 's'
        for target in ("00042", "0069000042001", "=SUM(A1:A2)", "=BRAND()", "=2+2客户", formula_pnote, formula_dnote, "+2+3普通销售"):
            matched = [cell for row in ws.iter_rows(min_row=3) for cell in row if cell.value == target]
            self.assertTrue(matched, f"工作簿中找不到 {target!r}")
            self.assertTrue(all(cell.data_type == "s" for cell in matched), target)

        # 按公式文本筛选也可精确命中并导出
        filt_resp = self.export_raw(s, product_note="HYPERLINK", doc_note="=1+1")
        _, _, filt_rows = read_book(filt_resp.content)
        self.assertEqual(len(filt_rows) - 2, 1)
        self.assertEqual(filt_rows[2][idx["单据备注"]], formula_dnote)
        self.assertEqual(filt_rows[2][idx["商品档案备注"]], formula_pnote)

        # 日期校验与 20000 行上限拒绝
        day_later = (dt.date.fromisoformat(s.today) + dt.timedelta(days=1)).isoformat()
        self.refused(422, "开始日期", s.get, "/stock/moves", since=day_later, until=s.today, product_note="HYPERLINK")
        self.refused(422, "开始日期", self.export_raw, s, since=day_later, until=s.today, doc_note="=1+1")

        async def huge_page(*_a, **_kw):
            return {"count": 20001, "rows": []}

        with patch.object(reports, "moves", side_effect=huge_page):
            self.refused(413, "最多导出 20000 条", self.export_raw, s, product_note="HYPERLINK")
        check(self, s.id)

    def test_cross_company_isolation_notes_images_and_concurrent_export(self):
        """跨企业隔离：按档案备注/单据备注筛选、图片访问、并发导出与兼职切换均不串数。"""
        a, b = Shop("甲饮品公司"), Shop("乙食品公司")
        img_a = self.upload(a, PNG)
        img_b = self.upload(b, JPG)
        pa = a.product("甲矿泉水", code="00501", buy_price="4", image=img_a, note="共享档案关键词 甲专属档案注")
        pb = b.product("乙曲奇饼", code="00601", buy_price="6", image=img_b, note="共享档案关键词 乙专属档案注")
        va, ca = a.party("supplier", "甲供货"), a.party("customer", "甲客户")
        vb, cb = b.party("supplier", "乙供货"), b.party("customer", "乙客户")

        a.doc("purchase", [(pa, 10, 4)], party=va, note="共享单据关键词 甲专属单据注")
        a.doc("sale", [(pa, 2, 9)], party=ca, note="甲销售备注")
        b.doc("purchase", [(pb, 15, 6)], party=vb, note="共享单据关键词 乙专属单据注")
        b.doc("sale", [(pb, 3, 14)], party=cb, note="乙销售备注")

        # 跨企业文件不可读
        self.refused(404, "图片不存在", a.get, f"/files/{img_b}")
        self.refused(404, "图片不存在", b.get, f"/files/{img_a}")

        # 甲按乙专属档案备注/单据备注查询和导出均为 0
        for params in ({"product_note": "乙专属档案注"}, {"doc_note": "乙专属单据注"}, {"product_note": "共享档案关键词", "doc_note": "乙专属单据注"}):
            self.assertEqual(a.get("/stock/moves", **params)["count"], 0, params)
            _, _, xrows = read_book(self.export_raw(a, **params).content)
            self.assertEqual(len(xrows), 2, params)

        # 共享关键词只命中各自企业
        hit_a = a.get("/stock/moves", product_note="共享档案关键词", doc_note="共享单据关键词")
        self.assertEqual(hit_a["count"], 1)
        self.assertEqual((hit_a["rows"][0]["image"], hit_a["rows"][0]["product_name"]), (img_a, "甲矿泉水"))
        hit_b = b.get("/stock/moves", product_note="共享档案关键词", doc_note="共享单据关键词")
        self.assertEqual(hit_b["count"], 1)
        self.assertEqual((hit_b["rows"][0]["image"], hit_b["rows"][0]["product_name"]), (img_b, "乙曲奇饼"))

        # 并发导出两家企业互不串数
        with ThreadPoolExecutor(4) as pool:
            futs = [
                pool.submit(self.export_raw, who, product_note="共享档案关键词", doc_note="共享单据关键词")
                for who in (a, b, a, b)
            ]
            raws = [f.result().content for f in futs]

        for raw, own_p, own_d, other_p, other_d in (
            (raws[0], "甲专属档案注", "甲专属单据注", "乙专属档案注", "乙专属单据注"),
            (raws[1], "乙专属档案注", "乙专属单据注", "甲专属档案注", "甲专属单据注"),
            (raws[2], "甲专属档案注", "甲专属单据注", "乙专属档案注", "乙专属单据注"),
            (raws[3], "乙专属档案注", "乙专属单据注", "甲专属档案注", "甲专属单据注"),
        ):
            _, _, xrows = read_book(raw)
            self.assertEqual(len(xrows) - 2, 1)
            text = str(xrows)
            self.assertIn(own_p, text)
            self.assertIn(own_d, text)
            self.assertNotIn(other_p, text)
            self.assertNotIn(other_d, text)

        # 兼职员工切换企业只查/导当前企业
        fin = a.staff("finance")
        code = b.post("/members", {"phone": fin.phone, "name": "兼职财务", "role": "finance"})["code"]
        fin.post("/join", {"company": b.id, "code": code, "password": "onlyme123"})
        fin = Client().login(fin.phone, "onlyme123")

        fin.post("/choose", {"company": a.id})
        fa_api = fin.get("/stock/moves", product_note="共享档案关键词")
        self.assertEqual({r["image"] for r in fa_api["rows"]}, {img_a})
        _, _, fa_book = read_book(self.export_raw(fin, product_note="共享档案关键词").content)
        self.assertIn("甲专属档案注", str(fa_book))
        self.assertNotIn("乙专属档案注", str(fa_book))

        fin.post("/choose", {"company": b.id})
        fb_api = fin.get("/stock/moves", product_note="共享档案关键词")
        self.assertEqual({r["image"] for r in fb_api["rows"]}, {img_b})
        _, _, fb_book = read_book(self.export_raw(fin, product_note="共享档案关键词").content)
        self.assertIn("乙专属档案注", str(fb_book))
        self.assertNotIn("甲专属档案注", str(fb_book))

        check(self, a.id)
        check(self, b.id)


if __name__ == "__main__":
    unittest.main()
