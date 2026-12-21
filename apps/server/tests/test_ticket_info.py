"""W074 小票按明细查询补漏：区分商品档案/单据/行备注按词精确筛选、商品小图与导出验收测试。"""
import asyncio
import io
import math
import unittest
import uuid
from unittest.mock import patch

from openpyxl import load_workbook

from .support import Client, D, Fail, Shop, check, rows

SECRET = {"cost", "buy_price", "profit", "gross", "stock_value", "all_value", "last"}
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
JPG = b"\xff\xd8\xff\xe0" + b"\x00" * 64


def keys(x) -> set[str]:
    if isinstance(x, dict):
        return set(x) | {k for v in x.values() for k in keys(v)}
    return {k for v in x for k in keys(v)} if isinstance(x, list) else set()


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


class TicketInfo(unittest.TestCase):
    def setUp(self):
        self.s = s = Shop("清风便利店")
        s.put("/settings", {"points_rate": "0.5", "print_title": "清风便利店抬头"})
        self.wh2 = s.warehouse("南区门店")
        self.cat_drink = s.post("/categories", {"name": "饮料"})["id"]
        self.cat_snack = s.post("/categories", {"name": "零食"})["id"]
        self.c1 = s.party("customer", "顾客甲", phone="13822220001")
        self.c2 = s.party("customer", "顾客乙", phone="13822220002")
        self.img1 = self.upload(s, PNG)
        self.img2 = self.upload(s, JPG)

        self.p_cold = s.product(
            "冷泡乌龙", code="00018", barcode="0690100000018", spec="500ml",
            category=self.cat_drink, brand="山野茶", image=self.img1,
            note="冷链 易碎 玻璃瓶",
            buy_price="2.00", trade_price="3.50", retail_price="5.00", min_price="3.00",
            opening=[{"warehouse": s.wh, "qty": "100", "price": "2.00"}, {"warehouse": self.wh2, "qty": "40", "price": "2.00"}],
        )
        self.p_snack = s.product(
            "海苔脆片", code="00029", barcode="0690100000029", spec="60g",
            category=self.cat_snack, brand="海风味", image=None,
            note="常温 促销 临期优先",
            buy_price="1.50", trade_price="3.00", retail_price="4.00", min_price="2.50",
            opening=[{"warehouse": s.wh, "qty": "100", "price": "1.50"}, {"warehouse": self.wh2, "qty": "40", "price": "1.50"}],
        )
        self.p_cross = s.product(
            "手工豆干", code="00037", barcode="0690100000037", spec="80g",
            category=self.cat_snack, brand="老街坊", image=self.img2,
            note="午间 团购 档案专用",
            buy_price="1.00", trade_price="2.00", retail_price="3.33", min_price="2.00",
            opening=[{"warehouse": s.wh, "qty": "80", "price": "1.00"}],
        )

    def upload(self, client: Client, raw: bytes = PNG) -> int:
        return client.call("POST", "/files", content=raw)["id"]

    def refused(self, code, words, fn, *a, **k):
        with self.assertRaises(Fail) as e:
            fn(*a, **k)
        self.assertEqual(e.exception.status, code, e.exception)
        if words:
            self.assertIn(words, e.exception.body["error"])

    def checkout(self, who=None, **kw):
        s = self.s
        body = dict(
            key=uuid.uuid4().hex, type="sale", party=self.c1, warehouse=s.wh,
            lines=[dict(product=self.p_cold, qty="2", price="5.00")],
            discount="0", paid="10.00", paid_fund=s.funds["现金"],
        ) | kw
        return (who or s).post("/retail/checkout", body)

    def return_sale(self, src, lines, who=None, fund="现金", note=""):
        c = who or self.s
        body = dict(key=uuid.uuid4().hex, src=src, lines=lines, paid_fund=self.s.funds[fund], note=note)
        q = c.post("/retail/return/preview", body)
        body["paid"] = q["paid"]
        r = c.post("/retail/return", body)
        return q, r

    def export_raw(self, client: Client, **params):
        r = client.http.get("/retail/export", params={k: v for k, v in params.items() if v is not None})
        if r.status_code >= 400:
            raise Fail(r)
        return r

    def test_exact_note_scopes_word_matching_and_compat(self):
        """product_note / doc_note / line_note 按词精确区分范围，兼容旧混合 note，且不跨行误命中、不混入批发与兑换。"""
        s = self.s
        # 干扰单：批发与积分兑换，均不得进入零售查询或导出
        s.doc("sale", [(self.p_cold, 2, "3.50")], party=self.c1, note="午间 团购")
        ex_doc = s.doc("stock_out", [(self.p_cold, 1)], reason="gift", note="午间 团购")
        rows(
            "INSERT INTO retail_ticket(company, doc, party, kind, points, line_points, native, hash) "
            "VALUES ($1, $2, $3, 'exchange', -1, '{}', false, 'ex-info')",
            s.id, ex_doc, self.c1,
        )

        # T1：单据备注含“午间 团购”，行1冷泡乌龙（档案“冷链 易碎 玻璃瓶”，行备注“加冰 去糖”），行2海苔脆片（档案“常温 促销 临期优先”，行备注“少盐 袋装”）
        t1 = self.checkout(
            party=self.c1, warehouse=s.wh, paid_fund=s.funds["现金"], note="午间 团购 急送",
            lines=[
                dict(product=self.p_cold, qty="2", price="5.00", note="加冰 去糖"),
                dict(product=self.p_snack, qty="3", price="4.00", note="少盐 袋装"),
            ],
            discount="2.20", paid="19.80",
        )
        # T2：故意把其他范围的词放到相反字段，验证严格区分范围
        # 单据备注含“冷链 加冰”（模仿档案/行词），行1手工豆干（档案“午间 团购 档案专用”，行备注“常温 促销 拆箱”）
        t2 = self.checkout(
            party=self.c2, warehouse=s.wh, paid_fund=s.funds["微信"], note="冷链 加冰 晚班",
            lines=[dict(product=self.p_cross, qty="2", price="3.33", note="常温 促销 拆箱")],
            discount="0", paid="6.66",
        )
        # 作废小票：默认不可见，status=void 可按精确备注筛到
        t_void = self.checkout(
            party=self.c2, warehouse=s.wh, paid_fund=s.funds["现金"], note="作废专属单据备注",
            lines=[dict(product=self.p_cold, qty="1", price="5.00", note="作废专属行备注")],
            paid="5.00",
        )
        s.act(t_void["id"], "void")

        # 1) 商品档案备注精确按词筛选：仅匹配 product.note，不命中 d.note 或 l.note
        pn_cold = s.get("/retail/tickets", kind="sale", detail="true", product_note="冷链 易碎")
        self.assertEqual([(r["doc"], r["n"]) for r in pn_cold["rows"]], [(t1["id"], 1)])
        self.assertEqual(pn_cold["rows"][0]["product_note"], "冷链 易碎 玻璃瓶")
        self.assertEqual(pn_cold["rows"][0]["image"], self.img1)
        # “冷链”出现在 T2 的 d.note，但 T2 的商品档案备注没有“冷链”
        pn_only_cold = s.get("/retail/tickets", kind="sale", detail="true", product_note="冷链")
        self.assertEqual([(r["doc"], r["n"]) for r in pn_only_cold["rows"]], [(t1["id"], 1)])
        # “午间 团购”按 product_note 只命中 T2（p_cross.note），不命中 T1（仅 d.note）
        pn_noon = s.get("/retail/tickets", kind="sale", detail="true", product_note="午间 团购")
        self.assertEqual([(r["doc"], r["n"]) for r in pn_noon["rows"]], [(t2["id"], 1)])
        self.assertEqual(pn_noon["rows"][0]["image"], self.img2)
        # 两个词分别在 T1 不同行的商品档案备注里，不能跨行误命中
        self.assertEqual(s.get("/retail/tickets", kind="sale", detail="true", product_note="冷链 常温")["count"], 0)
        self.assertEqual(s.get("/retail/tickets", kind="sale", detail="false", product_note="冷链 常温")["count"], 0)

        # 2) 单据备注精确按词筛选：仅匹配 d.note，不命中 l.note 或 product.note
        dn_noon = s.get("/retail/tickets", kind="sale", detail="true", doc_note="午间 团购")
        self.assertEqual([(r["doc"], r["n"]) for r in dn_noon["rows"]], [(t1["id"], 1), (t1["id"], 2)])
        dn_cold = s.get("/retail/tickets", kind="sale", detail="false", doc_note="冷链 加冰")
        self.assertEqual([r["id"] for r in dn_cold["rows"]], [t2["id"]])
        # 词1在 d.note、词2在 l.note，精确 doc_note 必须拒绝命中
        self.assertEqual(s.get("/retail/tickets", kind="sale", detail="true", doc_note="午间 加冰")["count"], 0)
        self.assertEqual(s.get("/retail/tickets", kind="sale", detail="false", doc_note="午间 加冰")["count"], 0)

        # 3) 单据行备注精确按词筛选：仅匹配 l.note，不命中 d.note 或 product.note
        ln_ice = s.get("/retail/tickets", kind="sale", detail="true", line_note="加冰 去糖")
        self.assertEqual([(r["doc"], r["n"]) for r in ln_ice["rows"]], [(t1["id"], 1)])
        # “加冰”在 T2 的 d.note，但 T2 行备注无“加冰”
        ln_only_ice = s.get("/retail/tickets", kind="sale", detail="true", line_note="加冰")
        self.assertEqual([(r["doc"], r["n"]) for r in ln_only_ice["rows"]], [(t1["id"], 1)])
        # “常温 促销”按 line_note 只命中 T2（l.note），不命中 T1 行2（仅 product.note）
        ln_promo = s.get("/retail/tickets", kind="sale", detail="true", line_note="常温 促销")
        self.assertEqual([(r["doc"], r["n"]) for r in ln_promo["rows"]], [(t2["id"], 1)])
        # 两个词分散在 T1 两行 l.note，不能命中
        self.assertEqual(s.get("/retail/tickets", kind="sale", detail="true", line_note="加冰 少盐")["count"], 0)
        self.assertEqual(s.get("/retail/tickets", kind="sale", detail="false", line_note="加冰 少盐")["count"], 0)

        # 4) 现有混合备注 note 兼容：跨 d.note/l.note 按词匹配，不破坏原有行为（也不混入 product.note）
        mix_cross = s.get("/retail/tickets", kind="sale", detail="true", note="午间 加冰")
        self.assertEqual([(r["doc"], r["n"]) for r in mix_cross["rows"]], [(t1["id"], 1)])
        self.assertEqual(s.get("/retail/tickets", kind="sale", detail="true", note="档案专用")["count"], 0)
        self.assertEqual(s.get("/retail/tickets", kind="sale", detail="false", note="玻璃瓶")["count"], 0)

        # 5) 组合筛选不跨行误命中：T1 行1是冷链+加冰，行2是促销+少盐；跨行组合为 0，同行组合命中
        self.assertEqual(s.get("/retail/tickets", kind="sale", detail="true", line_note="加冰", product_note="促销")["count"], 0)
        self.assertEqual(s.get("/retail/tickets", kind="sale", detail="false", line_note="加冰", product_note="促销")["count"], 0)
        self.assertEqual(s.get("/retail/tickets", kind="sale", detail="true", category=self.cat_drink, product_note="促销")["count"], 0)
        self.assertEqual(s.get("/retail/tickets", kind="sale", detail="false", category=self.cat_drink, product_note="促销")["count"], 0)
        combo = s.get("/retail/tickets", kind="sale", detail="true", doc_note="团购", line_note="加冰", product_note="玻璃瓶")
        self.assertEqual([(r["doc"], r["n"]) for r in combo["rows"]], [(t1["id"], 1)])

        # 6) 纯空白筛选等同不筛；作废单在 status=void 下支持精确范围筛选
        self.assertEqual(s.get("/retail/tickets", kind="sale", detail="true", doc_note="   ", line_note="\t", product_note=" ")["count"], 3)
        self.assertEqual(s.get("/retail/tickets", kind="sale", detail="true", status="void", doc_note="作废专属单据备注", line_note="作废专属行备注", product_note="玻璃瓶")["count"], 1)

        # 7) 退货小票同样支持三类精确备注筛选
        _, ret = self.return_sale(t1["id"], [dict(src_line=1, qty="1"), dict(src_line=2, qty="1")], note="退货主单备注 特殊核销")
        self.assertEqual(len(s.get("/retail/tickets", kind="sale_return", detail="true", doc_note="退货主单备注")["rows"]), 2)
        r_pn = s.get("/retail/tickets", kind="sale_return", detail="true", product_note="临期优先")
        self.assertEqual([(r["doc"], r["src_line"]) for r in r_pn["rows"]], [(ret["id"], 2)])
        self.assertIsNone(r_pn["rows"][0]["image"])
        self.assertEqual(r_pn["rows"][0]["product_note"], "常温 促销 临期优先")
        check(self, s.id)

    def test_single_line_hit_sums_tail_cent_return_direction_and_live_catalog_meta(self):
        """仅命中一行时明细与整单合计口径一致；尾差分摊、返还方向及商品档案备注/小图实时同步。"""
        s = self.s
        # 多行带尾差分摊与赠品：
        # 行1：p_cold 1*3.33=3.33，行2：p_cross 1*3.33=3.33，行3：p_snack 1*0=0 赠品
        # goods=6.66, discount=0.01 -> total=paid=6.65（尾差落在分摊行上）
        sale = self.checkout(
            party=self.c1, warehouse=s.wh, paid_fund=s.funds["现金"], note="尾差测试单",
            lines=[
                dict(product=self.p_cold, qty="1", price="3.33", note="行一冷饮"),
                dict(product=self.p_cross, qty="1", price="3.33", note="行二豆干"),
                dict(product=self.p_snack, qty="1", price="0", gift=True, note="行三赠品"),
            ],
            discount="0.01", paid="6.65",
        )
        all_det = s.get("/retail/tickets", kind="sale", detail="true")
        by_n = {r["n"]: r for r in all_det["rows"]}
        # 验证整单尾差分摊总和严格等于整单优惠 0.01 且实收合计 6.65
        self.assertEqual(sum((D(r["discount_share"]) for r in by_n.values()), D("0")), D("0.01"))
        self.assertEqual(sum((D(r["net"]) for r in by_n.values()), D("0")), D("6.65"))

        # 仅命中行1（按 product_note 或 line_note）：明细只汇总行1；整单模式返回整张小票合计
        hit1_det = s.get("/retail/tickets", kind="sale", detail="true", product_note="玻璃瓶")
        self.assertEqual((hit1_det["count"], hit1_det["tickets"]), (1, 1))
        r1 = hit1_det["rows"][0]
        self.assertEqual(
            (D(hit1_det["qty"]), D(hit1_det["goods"]), D(hit1_det["discount_share"]), D(hit1_det["amount"]), D(hit1_det["cost"]), D(hit1_det["profit"]), D(hit1_det["points"])),
            (D(r1["base"]), D(r1["amount"]), D(r1["discount_share"]), D(r1["net"]), D(r1["cost"]), D(r1["profit"]), D(r1["points"])),
        )
        hit1_doc = s.get("/retail/tickets", kind="sale", detail="false", product_note="玻璃瓶")
        self.assertEqual((hit1_doc["count"], hit1_doc["tickets"]), (1, 1))
        self.assertEqual(
            (D(hit1_doc["qty"]), D(hit1_doc["goods"]), D(hit1_doc["discount"]), D(hit1_doc["amount"]), D(hit1_doc["cost"]), D(hit1_doc["profit"])),
            (D("3"), D("6.66"), D("0.01"), D("6.65"), D("4.50"), D("2.15")),
        )

        # 按行3（赠品）的 line_note 仅命中一行：明细毛利为负成本 (-1.50)，整单仍为整张小票
        hit3_det = s.get("/retail/tickets", kind="sale", detail="true", line_note="行三赠品")
        self.assertEqual((hit3_det["count"], D(hit3_det["amount"]), D(hit3_det["cost"]), D(hit3_det["profit"])), (1, D("0"), D("1.50"), D("-1.50")))
        self.assertIsNone(hit3_det["rows"][0]["image"])
        hit3_doc = s.get("/retail/tickets", kind="sale", detail="false", line_note="行三赠品")
        self.assertEqual((hit3_doc["count"], D(hit3_doc["amount"]), D(hit3_doc["cost"]), D(hit3_doc["profit"])), (1, D("6.65"), D("4.50"), D("2.15")))

        # 退货返还方向：退行2和行3（赠品），仅按 product_note 命中赠品行时冲回成本为负、毛利影响为正
        _, ret = self.return_sale(sale["id"], [dict(src_line=2, qty="1"), dict(src_line=3, qty="1")], note="退货尾差验证")
        ret_hit_gift = s.get("/retail/tickets", kind="sale_return", detail="true", product_note="临期优先")
        self.assertEqual((ret_hit_gift["count"], ret_hit_gift["tickets"]), (1, 1))
        self.assertEqual((D(ret_hit_gift["amount"]), D(ret_hit_gift["cost"]), D(ret_hit_gift["profit"])), (D("0"), D("-1.50"), D("1.50")))
        ret_hit_doc = s.get("/retail/tickets", kind="sale_return", detail="false", product_note="临期优先")
        self.assertEqual((ret_hit_doc["count"], D(ret_hit_doc["cost"])), (1, D("-2.50")))
        # 正常退货行（行2）冲回成本为负、毛利影响为负、积分变动为负
        ret_hit_cross = s.get("/retail/tickets", kind="sale_return", detail="true", product_note="档案专用")
        self.assertEqual((ret_hit_cross["count"], D(ret_hit_cross["cost"])), (1, D("-1.00")))
        self.assertLess(D(ret_hit_cross["profit"]), D("0"))
        self.assertLess(D(ret_hit_cross["points"]), D("0"))

        # 实时同步当前商品档案备注与当前商品小图（不改历史单据行）
        self.assertEqual(s.get(f"/files/{self.img1}"), PNG)
        p_info = s.get(f"/products/{self.p_cold}")
        s.put(f"/products/{self.p_cold}", {
            "code": p_info["code"], "name": p_info["name"], "spec": p_info["spec"],
            "category": p_info["category"], "brand": p_info["brand"], "unit": p_info["unit"],
            "barcode": p_info["barcode"], "buy_price": p_info["buy_price"],
            "trade_price": p_info["trade_price"], "retail_price": p_info["retail_price"],
            "min_price": p_info["min_price"], "image": self.img2, "note": "最新档案说明 换图后",
            "active": True, "version": p_info["version"],
        })
        self.assertEqual(s.get("/retail/tickets", kind="sale", detail="true", product_note="玻璃瓶")["count"], 0)
        live = s.get("/retail/tickets", kind="sale", detail="true", product_note="最新档案说明")
        self.assertEqual(live["count"], 1)
        self.assertEqual(live["rows"][0]["product_note"], "最新档案说明 换图后")
        self.assertEqual(live["rows"][0]["image"], self.img2)
        self.assertEqual(s.get(f"/files/{self.img2}"), JPG)

        # 移除商品图片后，detail=true 返回 image=None；导出同步带出最新档案备注
        p_info2 = s.get(f"/products/{self.p_cold}")
        s.put(f"/products/{self.p_cold}", {
            "code": p_info2["code"], "name": p_info2["name"], "spec": p_info2["spec"],
            "category": p_info2["category"], "brand": p_info2["brand"], "unit": p_info2["unit"],
            "barcode": p_info2["barcode"], "buy_price": p_info2["buy_price"],
            "trade_price": p_info2["trade_price"], "retail_price": p_info2["retail_price"],
            "min_price": p_info2["min_price"], "image": None, "note": "无图最新备注",
            "active": True, "version": p_info2["version"],
        })
        no_img = s.get("/retail/tickets", kind="sale", detail="true", product_note="无图最新备注")
        self.assertEqual(no_img["count"], 1)
        self.assertIsNone(no_img["rows"][0]["image"])
        _, _, exp_rows = read_book(self.export_raw(s, kind="sale", detail="true", product_note="无图最新备注").content)
        self.assertEqual(len(exp_rows) - 2, 1)
        self.assertEqual(exp_rows[2][-1], "无图最新备注")

        # 商品停用后，历史小票明细仍展示当前档案备注与小图
        s.doc("count", [(self.p_cross, 0)], warehouse=s.wh)
        pc_info = s.get(f"/products/{self.p_cross}")
        s.put(f"/products/{self.p_cross}", {
            "code": pc_info["code"], "name": pc_info["name"], "spec": pc_info["spec"],
            "category": pc_info["category"], "brand": pc_info["brand"], "unit": pc_info["unit"],
            "barcode": pc_info["barcode"], "buy_price": pc_info["buy_price"],
            "trade_price": pc_info["trade_price"], "retail_price": pc_info["retail_price"],
            "min_price": pc_info["min_price"], "image": self.img2, "note": "停用后仍可见档案备注",
            "active": False, "version": pc_info["version"],
        })
        inactive_hit = s.get("/retail/tickets", kind="sale", detail="true", product_note="停用后仍可见档案备注")
        self.assertEqual(inactive_hit["count"], 1)
        self.assertEqual(inactive_hit["rows"][0]["image"], self.img2)
        self.assertEqual(inactive_hit["rows"][0]["product_note"], "停用后仍可见档案备注")
        check(self, s.id)

    def test_wildcards_formula_escaping_workbook_columns_and_no_image_links(self):
        """通配符字面量(%/_\\)、公式防注入、原有列名序号兼容、末列纯文本商品档案备注、无图片链接与全页/超限导出。"""
        from erp import retail

        s = self.s
        p_wild = s.product(
            "特殊字符商品", code="00777", barcode="0069007778889", spec="100g",
            category=self.cat_snack, brand="字面品牌", image=self.img1,
            note=r'=HYPERLINK("http://evil.example","点我") 50%_特价\A',
            buy_price="2.00", trade_price="4.00", retail_price="6.00",
            opening=[{"warehouse": s.wh, "qty": "50", "price": "2.00"}],
        )
        p_plain = s.product(
            "普通字符商品", code="00778", barcode="0069007778890", spec="100g",
            category=self.cat_snack, brand="字面品牌", image=None,
            note="500X特价XA 普通备注",
            buy_price="2.00", trade_price="4.00", retail_price="6.00",
            opening=[{"warehouse": s.wh, "qty": "50", "price": "2.00"}],
        )
        t_wild = self.checkout(
            party=self.c1, warehouse=s.wh, paid_fund=s.funds["现金"],
            note=r"=1+1 80%_单据\B",
            lines=[
                dict(product=p_wild, qty="2", price="6.00", note=r"=2+2 30%_行\C"),
                dict(product=p_plain, qty="1", price="6.00", note="300X行XC"),
            ],
            discount="1.00", paid="17.00",
        )
        t_plain = self.checkout(
            party=self.c2, warehouse=s.wh, paid_fund=s.funds["微信"],
            note="800X单据XB",
            lines=[dict(product=p_plain, qty="1", price="6.00", note="普通行备注")],
            discount="0", paid="6.00",
        )
        _, ret_wild = self.return_sale(t_wild["id"], [dict(src_line=1, qty="1")], note="=3+3 退货公式")

        # 1) 通配符字面量：%、_、\ 不得误匹配普通文本（列表、明细、导出同源）
        for kw in (
            {"product_note": "%"},
            {"product_note": "50%_"},
            {"product_note": r"\A"},
            {"doc_note": "%"},
            {"doc_note": "80%_"},
            {"doc_note": r"\B"},
            {"line_note": "%"},
            {"line_note": "30%_"},
            {"line_note": r"\C"},
        ):
            res_det = s.get("/retail/tickets", kind="sale", detail="true", **kw)
            self.assertEqual({r["doc"] for r in res_det["rows"]}, {t_wild["id"]}, kw)
            if "doc_note" not in kw:
                self.assertEqual(len(res_det["rows"]), 1, kw)
            res_doc = s.get("/retail/tickets", kind="sale", detail="false", **kw)
            self.assertEqual([r["id"] for r in res_doc["rows"]], [t_wild["id"]], kw)
            _, _, exp = read_book(self.export_raw(s, kind="sale", detail="true", **kw).content)
            self.assertEqual(len(exp) - 2, len(res_det["rows"]), kw)
            self.assertNotIn(t_plain["no"], str(exp), kw)

        # 2) 原有列名与序号 100% 兼容，仅在明细工作簿最后追加“商品档案备注”列
        want_sale_det_head = [
            "小票号", "日期", "客户", "仓库", "商品编号", "条码", "商品名称", "规格", "分类", "品牌",
            "单位", "数量", "基本数量", "可退数量", "单价", "折扣%", "赠品", "原金额", "整单优惠分摊", "实收额",
            "成本", "毛利", "结算账户", "积分", "制单人", "状态", "单据备注", "商品备注", "商品档案备注",
        ]
        resp_sd = self.export_raw(s, kind="sale", detail="true", product_note="=HYPERLINK")
        self.assertEqual(resp_sd.headers["content-type"], XLSX)
        _, ws_sd, sd_rows = read_book(resp_sd.content)
        self.assertEqual(sd_rows[1], want_sale_det_head)
        self.assertEqual(len(sd_rows) - 2, 1)
        idx = {h: i for i, h in enumerate(sd_rows[1])}

        # 核对公式文本均按纯文本写入、前导零保留、数值为真数值、且不含图片链接或图片列
        self.assertEqual(ws_sd.cell(3, idx["商品编号"] + 1).value, "00777")
        self.assertEqual(ws_sd.cell(3, idx["商品编号"] + 1).data_type, "s")
        self.assertEqual(ws_sd.cell(3, idx["条码"] + 1).value, "0069007778889")
        self.assertEqual(ws_sd.cell(3, idx["条码"] + 1).data_type, "s")
        for col_name, expected_val in (
            ("单据备注", r"=1+1 80%_单据\B"),
            ("商品备注", r"=2+2 30%_行\C"),
            ("商品档案备注", r'=HYPERLINK("http://evil.example","点我") 50%_特价\A'),
        ):
            cell = ws_sd.cell(3, idx[col_name] + 1)
            self.assertEqual((cell.value, cell.data_type), (expected_val, "s"), col_name)
        self.assertEqual(num_cell(sd_rows[2][idx["数量"]]), D("2"))
        self.assertEqual(num_cell(sd_rows[2][idx["原金额"]]), D("12"))
        self.assertEqual(num_cell(sd_rows[2][idx["成本"]]), D("4"))
        all_sd_text = str(sd_rows)
        self.assertNotIn("/files/", all_sd_text)
        self.assertNotIn("/api/files", all_sd_text)
        self.assertNotIn("图片", str(sd_rows[1]))

        # 3) 退货明细工作簿：原有列名序号兼容 + 末列“商品档案备注” + 公式防注入 + 无图片链接
        want_ret_det_head = [
            "退货小票号", "原小票号", "日期", "客户", "仓库", "商品编号", "条码", "商品名称", "规格", "分类", "品牌",
            "单位", "退货数量", "基本数量", "单价", "折扣%", "赠品", "原金额", "整单优惠分摊", "实退额",
            "冲回成本", "毛利影响", "退款账户", "积分变动", "制单人", "状态", "单据备注", "商品备注", "商品档案备注",
        ]
        _, ws_rd, rd_rows = read_book(self.export_raw(s, kind="sale_return", detail="true", product_note="50%_").content)
        self.assertEqual(rd_rows[1], want_ret_det_head)
        self.assertEqual(len(rd_rows) - 2, 1)
        rd_idx = {h: i for i, h in enumerate(rd_rows[1])}
        self.assertEqual(rd_rows[2][rd_idx["退货小票号"]], ret_wild["no"])
        self.assertEqual(ws_rd.cell(3, rd_idx["单据备注"] + 1).data_type, "s")
        self.assertEqual(ws_rd.cell(3, rd_idx["商品档案备注"] + 1).value, r'=HYPERLINK("http://evil.example","点我") 50%_特价\A')
        self.assertEqual(ws_rd.cell(3, rd_idx["商品档案备注"] + 1).data_type, "s")
        self.assertEqual(num_cell(rd_rows[2][rd_idx["冲回成本"]]), D("-2"))
        self.assertNotIn("/files/", str(rd_rows))

        # 4) 整单导出（销售 & 退货）：原有列名序号完全保持不变，但筛选同源生效
        want_sale_doc_head = [
            "小票号", "日期", "客户", "仓库", "商品", "数量", "已退数量", "可退数量", "原金额", "整单优惠", "实收",
            "成本", "毛利", "结算账户", "积分", "制单人", "状态", "单据备注",
        ]
        _, _, st_rows = read_book(self.export_raw(s, kind="sale", detail="false", product_note="50%_").content)
        self.assertEqual(st_rows[1], want_sale_doc_head)
        self.assertEqual(len(st_rows) - 2, 1)
        self.assertEqual(st_rows[2][0], t_wild["no"])

        # 5) 跨页取齐与 20000 行上限校验在带新筛选参数时同样生效
        for i in range(4):
            self.checkout(lines=[dict(product=p_wild, qty="1", price="6.00", note=f"批导{i}")], paid="6.00")
        with patch.object(retail, "EXPORT_PAGE_SIZE", 2):
            _, _, paged = read_book(self.export_raw(s, kind="sale", detail="true", product_note="50%_").content)
        self.assertEqual(len(paged) - 2, 5)
        with patch.object(retail, "EXPORT_LIMIT", 3), patch.object(retail, "EXPORT_PAGE_SIZE", 2):
            self.refused(413, "一次最多导出 3 条", self.export_raw, s, kind="sale", detail="true", product_note="50%_")
        check(self, s.id)

    def test_permissions_scopes_cost_hiding_and_cross_company_isolation(self):
        """权限把关、禁看成本、仅本人、限仓/空仓、跨企业及跨企业图片隔离。"""
        a = self.s
        other_sales = a.staff("sales", perms=["sale.view", "sale.edit", "customer.edit"], own_only=True)
        other_cust = a.party("customer", "他人客户", salesman=other_sales.account)

        # 主仓老板单、主仓他人单、分店单
        t_boss = self.checkout(
            party=self.c1, warehouse=a.wh, paid_fund=a.funds["现金"], note="老板主仓单据",
            lines=[dict(product=self.p_cold, qty="2", price="5.00", note="老板主仓行")],
            discount="1.00", paid="9.00",
        )
        self.return_sale(t_boss["id"], [dict(src_line=1, qty="1")], note="老板退货主单")
        t_other = self.checkout(
            who=other_sales, party=other_cust, warehouse=a.wh, paid_fund=a.funds["微信"], note="他人专属单据",
            lines=[dict(product=self.p_snack, qty="2", price="4.00", note="他人专属行")],
            paid="8.00",
        )
        t_wh2 = self.checkout(
            party=self.c2, warehouse=self.wh2, paid_fund=a.funds["微信"], note="南区门店单据",
            lines=[dict(product=self.p_cold, qty="1", price="5.00", note="南区门店行")],
            paid="5.00",
        )

        def disable(who: Client, role: str):
            a.put(f"/members/{who.account}", {"name": role, "role": role, "active": False})

        # 1) 未登录与无 sale.view 拒绝（携带新筛选参数同样拒绝）
        self.refused(401, "请先登录", Client().get, "/retail/tickets", detail="true", product_note="冷链")
        self.refused(401, "请先登录", self.export_raw, Client(), detail="true", product_note="冷链")
        buyer = a.staff("buyer")
        self.refused(403, "查看销售单", buyer.get, "/retail/tickets", detail="true", product_note="冷链")
        self.refused(403, "查看销售单", self.export_raw, buyer, detail="true", product_note="冷链")
        disable(buyer, "buyer")

        # 2) 禁看成本（仓管员）：无成本/毛利/进价，但可看小图和档案备注、可按精确范围筛导，且列序保持一致
        keeper = a.staff("keeper")
        want_keeper_sale_head = [
            "小票号", "日期", "客户", "仓库", "商品编号", "条码", "商品名称", "规格", "分类", "品牌",
            "单位", "数量", "基本数量", "可退数量", "单价", "折扣%", "赠品", "原金额", "整单优惠分摊", "实收额",
            "结算账户", "积分", "制单人", "状态", "单据备注", "商品备注", "商品档案备注",
        ]
        for kind in ("sale", "sale_return"):
            res = keeper.get("/retail/tickets", kind=kind, detail="true", product_note="冷链")
            self.assertFalse(keys(res) & SECRET)
            self.assertGreaterEqual(res["count"], 1)
            self.assertEqual(res["rows"][0]["product_note"], "冷链 易碎 玻璃瓶")
            self.assertEqual(res["rows"][0]["image"], self.img1)
            self.assertEqual(keeper.get(f"/files/{self.img1}"), PNG)
            _, _, k_rows = read_book(self.export_raw(keeper, kind=kind, detail="true", product_note="冷链").content)
            self.assertNotRegex(str(k_rows), "成本|毛利|进价")
            if kind == "sale":
                self.assertEqual(k_rows[1], want_keeper_sale_head)
            else:
                self.assertEqual(k_rows[1][-1], "商品档案备注")
            self.assertEqual(k_rows[2][-1], "冷链 易碎 玻璃瓶")
            self.assertNotIn("/files/", str(k_rows))
        disable(keeper, "keeper")

        # 3) 仅本人：只能查/导自己的单，按他人单据/行/档案备注筛选均看不到他人小票
        me_sales = a.staff("sales", perms=["sale.view", "sale.edit", "customer.edit"], own_only=True)
        my_t = self.checkout(
            who=me_sales, party=self.c1, warehouse=a.wh, paid_fund=a.funds["现金"], note="我的单据备注",
            lines=[dict(product=self.p_cross, qty="1", price="3.33", note="我的行备注")],
            paid="3.33",
        )
        for detail in ("false", "true"):
            for kw in ({"doc_note": "老板主仓单据"}, {"line_note": "老板主仓行"}, {"product_note": "玻璃瓶"}, {"product_note": "临期优先"}):
                self.assertEqual(me_sales.get("/retail/tickets", kind="sale", detail=detail, **kw)["count"], 0)
                _, _, empty_exp = read_book(self.export_raw(me_sales, kind="sale", detail=detail, **kw).content)
                self.assertEqual(len(empty_exp), 2)
            own_hit = me_sales.get("/retail/tickets", kind="sale", detail=detail, product_note="档案专用")
            self.assertEqual(own_hit["tickets"], 1)
            _, _, own_exp = read_book(self.export_raw(me_sales, kind="sale", detail=detail, product_note="档案专用").content)
            self.assertEqual(len(own_exp) - 2, 1)
            self.assertIn(my_t["no"], str(own_exp))
            self.assertNotIn(t_boss["no"], str(own_exp))
            self.assertNotIn(t_other["no"], str(own_exp))
        disable(me_sales, "sales")

        # 4) 限仓（仅南区门店）与空仓（warehouses=[]）
        branch = a.staff("manager", warehouses=[self.wh2])
        for detail in ("false", "true"):
            self.assertEqual(branch.get("/retail/tickets", kind="sale", detail=detail, doc_note="老板主仓单据")["count"], 0)
            self.assertEqual(branch.get("/retail/tickets", kind="sale", detail=detail, line_note="老板主仓行")["count"], 0)
            self.assertEqual(branch.get("/retail/tickets", kind="sale", detail=detail, product_note="临期优先")["count"], 0)
            b_hit = branch.get("/retail/tickets", kind="sale", detail=detail, product_note="玻璃瓶")
            self.assertEqual(b_hit["tickets"], 1)
            _, _, b_exp = read_book(self.export_raw(branch, kind="sale", detail=detail, product_note="玻璃瓶").content)
            self.assertEqual(len(b_exp) - 2, 1)
            self.assertIn(t_wh2["no"], str(b_exp))
            self.assertNotIn(t_boss["no"], str(b_exp))
        disable(branch, "manager")

        empty_wh = a.staff("manager", warehouses=[])
        self.assertEqual(empty_wh.get("/retail/tickets", kind="sale", detail="true", product_note="玻璃瓶")["count"], 0)
        _, _, ew_exp = read_book(self.export_raw(empty_wh, kind="sale", detail="true", product_note="玻璃瓶").content)
        self.assertEqual(len(ew_exp), 2)
        disable(empty_wh, "manager")

        # 5) 绕过 @route 直接调用 tickets / export_tickets 仍显式拦截
        from erp.retail import export_tickets, tickets

        class FakeWork:
            def need(self, *perms):
                from erp.rules import Stop
                raise Stop(403, f"缺少 {perms}")

        for fn in (tickets, export_tickets):
            with self.assertRaises(Exception) as err:
                asyncio.run(fn(FakeWork(), detail=True, product_note="冷链"))
            self.assertEqual(getattr(err.exception, "status", None), 403)

        # 6) 跨企业隔离：B 店用 A 店三类备注筛选均返回 0；B 店无法读 A 店图片，且即使商品记录写入他店图片 ID 也不得透出
        b = Shop("他店商贸")
        b_cust = b.party("customer", "他店客户")
        b_img = self.upload(b, JPG)
        b_prod = b.product(
            "他店商品", code="00888", image=b_img, note="他店专属档案备注",
            retail_price="9.00", opening=[{"warehouse": b.wh, "qty": "20", "price": "3.00"}],
        )
        b_cross_img_prod = b.product(
            "跨企图测试品", code="00889", image=self.img1, note="跨企图档案",
            retail_price="9.00", opening=[{"warehouse": b.wh, "qty": "20", "price": "3.00"}],
        )
        b.post("/retail/checkout", dict(
            key=uuid.uuid4().hex, type="sale", party=b_cust, warehouse=b.wh,
            lines=[
                dict(product=b_prod, qty="1", price="9.00", note="他店行备注"),
                dict(product=b_cross_img_prod, qty="1", price="9.00", note="跨企图行"),
            ],
            discount="0", paid="18.00", paid_fund=b.funds["现金"], note="他店单据备注",
        ))

        for kw in ({"product_note": "玻璃瓶"}, {"doc_note": "老板主仓单据"}, {"line_note": "老板主仓行"}):
            self.assertEqual(b.get("/retail/tickets", kind="sale", detail="true", **kw)["count"], 0)
            self.assertEqual(b.get("/retail/tickets", kind="sale", detail="false", **kw)["count"], 0)
            _, _, b_empty = read_book(self.export_raw(b, kind="sale", detail="true", **kw).content)
            self.assertEqual(len(b_empty), 2)

        self.refused(404, "图片不存在", b.get, f"/files/{self.img1}")
        b_det = {r["product"]: r for r in b.get("/retail/tickets", kind="sale", detail="true")["rows"]}
        self.assertEqual(b_det[b_prod]["image"], b_img)
        self.assertIsNone(b_det[b_cross_img_prod]["image"])
        check(self, a.id)
        check(self, b.id)


if __name__ == "__main__":
    unittest.main()
