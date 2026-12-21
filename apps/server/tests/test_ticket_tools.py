"""零售小票与零售退货小票：筛选增强、明细优惠分摊/成本/毛利、真实 XLSX 导出与权限/跨企业隔离验收测试。"""
import asyncio
import datetime as dt
import io
import math
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from urllib.parse import quote

from openpyxl import load_workbook

from .support import Client, D, Fail, Shop, check, rows

SECRET = {"cost", "buy_price", "profit", "gross", "stock_value", "all_value", "last"}
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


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


class TicketTools(unittest.TestCase):
    def setUp(self):
        self.s = s = Shop("星河便利店")
        s.put("/settings", {"points_rate": "0.5", "print_title": "星河便利店抬头"})
        self.wh2 = s.warehouse("二号分店")
        self.cat_drink = s.post("/categories", {"name": "饮料"})["id"]
        self.cat_snack = s.post("/categories", {"name": "零食"})["id"]
        self.c1 = s.party("customer", "客户甲", phone="13811110001")
        self.c2 = s.party("customer", "客户乙", phone="13811110002")
        self.p_drink = s.product(
            "山泉水", code="00018", barcode="0690001112223", spec="550ml",
            category=self.cat_drink, brand="农夫山泉",
            buy_price="2.00", trade_price="3.50", retail_price="5.00", min_price="3.00",
            units=[{"name": "箱", "factor": "12", "barcode": "0690001112299", "retail_price": "55.00"}],
            opening=[{"warehouse": s.wh, "qty": "100", "price": "2.00"}, {"warehouse": self.wh2, "qty": "60", "price": "2.00"}],
        )
        self.p_snack = s.product(
            "原味薯片", code="00029", barcode="0690003334445", spec="70g",
            category=self.cat_snack, brand="乐事",
            buy_price="1.50", trade_price="3.00", retail_price="4.00", min_price="2.50",
            opening=[{"warehouse": s.wh, "qty": "100", "price": "1.50"}, {"warehouse": self.wh2, "qty": "60", "price": "1.50"}],
        )
        self.p_formula = s.product(
            "=SUM(A1:A2)", code="00777", barcode="0069007778889", spec="50%_礼盒",
            category=self.cat_snack, brand="=1+2",
            buy_price="6.00", trade_price="8.00", retail_price="10.00", min_price="7.00",
            opening=[{"warehouse": s.wh, "qty": "50", "price": "6.00"}],
        )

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
            lines=[dict(product=self.p_drink, qty="2", price="5.00")],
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

    def test_export_contract_and_validation(self):
        """OpenAPI 声明真实 XLSX；日期、种类、状态校验与空导出均正确。"""
        from erp.main import app

        op = app.openapi()["paths"]["/api/retail/export"]["get"]
        content = op["responses"]["200"]["content"]
        self.assertEqual(list(content), [XLSX])
        self.assertEqual(next(iter(content.values()))["schema"]["format"], "binary")

        s = self.s
        self.refused(422, "开始日期", self.export_raw, s, since="2026-02-01", until="2026-01-01")
        self.refused(422, "", self.export_raw, s, kind="exchange")
        self.refused(422, "", self.export_raw, s, status="draft")

        # 空结果也能导出合法空工作簿
        resp = self.export_raw(s, kind="sale", detail="false")
        self.assertEqual(resp.headers["content-type"], XLSX)
        self.assertIn(f"filename*=UTF-8''{quote('零售小票')}.xlsx", resp.headers["content-disposition"])
        _, ws, data = read_book(resp.content)
        self.assertEqual(ws.title, "零售小票")
        self.assertEqual(len(data), 2)
        self.assertIn("星河便利店抬头", data[0][0])

    def test_filters_and_summary_rules(self):
        """制单人、结算账户、分类、品牌、单据/商品备注筛选；明细合计只算命中行，按单据命中一行仍取整张小票。"""
        s = self.s
        cashier = s.staff("manager", see_cost=False)
        # 批发单和兑换单不能混入
        s.doc("sale", [(self.p_drink, 2, "3.50")], party=self.c1, note="午间大单")
        ex_doc = s.doc("stock_out", [(self.p_drink, 1)], reason="gift", note="午间大单")
        rows(
            "INSERT INTO retail_ticket(company, doc, party, kind, points, line_points, native, hash) "
            "VALUES ($1, $2, $3, 'exchange', -1, '{}', false, 'ex-tools')",
            s.id, ex_doc, self.c1,
        )

        # T1: 老板 / 现金 / 2行（饮料 2*5=10 + 零食 3*4=12 = 22，整单优惠 2.20 -> 实收 19.80）
        # 分摊：饮料 10 - 1.00 = 9.00 (成本 4.00, 毛利 5.00)；零食 12 - 1.20 = 10.80 (成本 4.50, 毛利 6.30)
        t1 = self.checkout(
            party=self.c1, warehouse=s.wh, paid_fund=s.funds["现金"], note="午间大单 50%_老客",
            lines=[
                dict(product=self.p_drink, qty="2", price="5.00", note="加冰打包"),
                dict(product=self.p_snack, qty="3", price="4.00", note="货架A区"),
            ],
            discount="2.20", paid="19.80",
        )
        # T2: 收银员 / 微信 / 分店仓 / 1行饮料（1*5=5，无优惠，成本 2.00，毛利 3.00）
        t2 = self.checkout(
            who=cashier, party=self.c2, warehouse=self.wh2, paid_fund=s.funds["微信"], note="晚间收银",
            lines=[dict(product=self.p_drink, qty="1", price="5.00", note="常温")],
            discount="0", paid="5.00",
        )
        # T3: 老板 / 微信 / 公式字符商品（1*10=10，成本 6.00，毛利 4.00）
        t3 = self.checkout(
            party=s.walkin, warehouse=s.wh, paid_fund=s.funds["微信"], note="=1+1 单据备注",
            lines=[dict(product=self.p_formula, qty="1", price="10.00", note='=HYPERLINK("http://x")')],
            discount="0", paid="10.00",
        )

        # 1) 制单人筛选
        by_cashier = s.get("/retail/tickets", kind="sale", maker=cashier.account)
        self.assertEqual([r["id"] for r in by_cashier["rows"]], [t2["id"]])
        by_boss = s.get("/retail/tickets", kind="sale", maker=s.account)
        self.assertEqual({r["id"] for r in by_boss["rows"]}, {t1["id"], t3["id"]})

        # 2) 结算账户筛选
        by_cash = s.get("/retail/tickets", kind="sale", fund=s.funds["现金"])
        self.assertEqual([r["id"] for r in by_cash["rows"]], [t1["id"]])
        by_wx = s.get("/retail/tickets", kind="sale", fund=s.funds["微信"])
        self.assertEqual({r["id"] for r in by_wx["rows"]}, {t2["id"], t3["id"]})

        # 3) 商品分类筛选：按明细只汇总命中行；按单据命中一行仍取整张小票
        cat_det = s.get("/retail/tickets", kind="sale", detail="true", category=self.cat_drink)
        self.assertEqual((cat_det["count"], cat_det["tickets"]), (2, 2))
        self.assertEqual(
            (D(cat_det["qty"]), D(cat_det["goods"]), D(cat_det["discount_share"]), D(cat_det["amount"]), D(cat_det["cost"]), D(cat_det["profit"])),
            (D("3"), D("15.00"), D("1.00"), D("14.00"), D("6.00"), D("8.00")),
        )
        cat_doc = s.get("/retail/tickets", kind="sale", detail="false", category=self.cat_drink)
        self.assertEqual((cat_doc["count"], cat_doc["tickets"]), (2, 2))
        # T1 整张（qty=5, goods=22, discount=2.20, amount=19.80, cost=8.50, profit=11.30）+ T2（qty=1, goods=5, amount=5, cost=2, profit=3）
        self.assertEqual(
            (D(cat_doc["qty"]), D(cat_doc["goods"]), D(cat_doc["discount"]), D(cat_doc["amount"]), D(cat_doc["cost"]), D(cat_doc["profit"])),
            (D("6"), D("27.00"), D("2.20"), D("24.80"), D("10.50"), D("14.30")),
        )

        # 4) 品牌筛选 + 与分类组合不跨行误命中
        brand_det = s.get("/retail/tickets", kind="sale", detail="true", brand="乐事")
        self.assertEqual((brand_det["count"], brand_det["tickets"], D(brand_det["qty"]), D(brand_det["amount"]), D(brand_det["discount_share"])), (1, 1, D("3"), D("10.80"), D("1.20")))
        brand_doc = s.get("/retail/tickets", kind="sale", detail="false", brand="乐事")
        self.assertEqual(([r["id"] for r in brand_doc["rows"]], D(brand_doc["qty"]), D(brand_doc["amount"])), ([t1["id"]], D("5"), D("19.80")))
        # T1 同时有饮料(农夫山泉)和零食(乐事)，但无任何一行同时是饮料+乐事
        self.assertEqual(s.get("/retail/tickets", kind="sale", detail="true", category=self.cat_drink, brand="乐事")["count"], 0)
        self.assertEqual(s.get("/retail/tickets", kind="sale", detail="false", category=self.cat_drink, brand="乐事")["count"], 0)

        # 5) 备注筛选：单据备注命中整单，商品备注命中单行，特殊字符按字面匹配
        note_head_det = s.get("/retail/tickets", kind="sale", detail="true", note="午间大单")
        self.assertEqual((note_head_det["count"], note_head_det["tickets"]), (2, 1))
        note_line_det = s.get("/retail/tickets", kind="sale", detail="true", note="加冰打包")
        self.assertEqual((note_line_det["count"], note_line_det["tickets"], D(note_line_det["amount"]), D(note_line_det["cost"]), D(note_line_det["profit"])), (1, 1, D("9.00"), D("4.00"), D("5.00")))
        note_line_doc = s.get("/retail/tickets", kind="sale", detail="false", note="加冰打包")
        self.assertEqual(([r["id"] for r in note_line_doc["rows"]], D(note_line_doc["amount"])), ([t1["id"]], D("19.80")))
        # 分类 + 商品备注组合不跨行误命中
        self.assertEqual(s.get("/retail/tickets", kind="sale", detail="true", category=self.cat_drink, note="货架A区")["count"], 0)
        self.assertEqual(s.get("/retail/tickets", kind="sale", detail="false", category=self.cat_drink, note="货架A区")["count"], 0)
        # 分类 + 单据备注组合命中饮料行
        self.assertEqual(s.get("/retail/tickets", kind="sale", detail="true", category=self.cat_drink, note="午间大单")["count"], 1)
        # 字面匹配 % 与 _，不能把 % 当通配符匹配所有单据
        self.assertEqual(s.get("/retail/tickets", kind="sale", note="50%_")["count"], 1)
        self.assertEqual(s.get("/retail/tickets", kind="sale", note="%")["count"], 1)
        self.assertEqual(s.get("/retail/tickets", kind="sale", note="不存在%")["count"], 0)
        check(self, s.id)

    def test_detail_metrics_return_direction_void_and_workbook_cells(self):
        """校验销售/退货/赠品/作废的优惠分摊、成本、毛利及退货方向，以及 4 种模式的真实 XLSX 工作簿。"""
        s = self.s
        # 销售小票：2 饮料(5.00) + 3 薯片(4.00) + 1 赠品饮料(0.00)，整单优惠 2.20 -> 实收 19.80
        sale = self.checkout(
            party=self.c1, warehouse=s.wh, paid_fund=s.funds["现金"], note="=1+1_主单",
            lines=[
                dict(product=self.p_drink, qty="2", price="5.00", note="=2+2_行"),
                dict(product=self.p_snack, qty="3", price="4.00", note="薯片行"),
                dict(product=self.p_drink, qty="1", price="0", gift=True, note="买赠"),
            ],
            discount="2.20", paid="19.80",
        )
        # 含前导零条码与公式名的商品单
        sale2 = self.checkout(
            party=self.c2, warehouse=s.wh, paid_fund=s.funds["微信"], note="特殊商品",
            lines=[dict(product=self.p_formula, qty="1", price="10.00", note="=SUM(B1:B2)")],
            discount="0", paid="10.00",
        )
        # 作废销售单：status=void 时优惠分摊/成本/毛利均为 0，不可误算为 amount - 0
        void_sale = self.checkout(
            party=self.c2, warehouse=s.wh, paid_fund=s.funds["现金"],
            lines=[dict(product=self.p_drink, qty="2", price="5.00")],
            discount="1.00", paid="9.00",
        )
        s.act(void_sale["id"], "void")

        # 核对销售明细：原金额 - 整单优惠分摊 = 实收额；毛利 = 实收额 - 成本；赠品毛利为负成本
        det = s.get("/retail/tickets", kind="sale", detail="true", party=self.c1)
        by_n = {r["n"]: r for r in det["rows"]}
        self.assertEqual((D(by_n[1]["amount"]), D(by_n[1]["discount_share"]), D(by_n[1]["net"]), D(by_n[1]["cost"]), D(by_n[1]["profit"])),
                         (D("10.00"), D("1.00"), D("9.00"), D("4.00"), D("5.00")))
        self.assertEqual((D(by_n[2]["amount"]), D(by_n[2]["discount_share"]), D(by_n[2]["net"]), D(by_n[2]["cost"]), D(by_n[2]["profit"])),
                         (D("12.00"), D("1.20"), D("10.80"), D("4.50"), D("6.30")))
        self.assertEqual((D(by_n[3]["amount"]), D(by_n[3]["discount_share"]), D(by_n[3]["net"]), D(by_n[3]["cost"]), D(by_n[3]["profit"])),
                         (D("0"), D("0"), D("0"), D("2.00"), D("-2.00")))
        self.assertEqual(
            (D(det["goods"]), D(det["discount_share"]), D(det["amount"]), D(det["cost"]), D(det["profit"])),
            (D("22.00"), D("2.20"), D("19.80"), D("10.50"), D("9.30")),
        )

        # 核对作废单明细：不被误算成 10 元优惠
        void_det = s.get("/retail/tickets", kind="sale", detail="true", status="void")
        self.assertEqual(len(void_det["rows"]), 1)
        vr = void_det["rows"][0]
        self.assertEqual((D(vr["discount_share"]), D(vr["cost"]), D(vr["profit"])), (D("0"), D("0"), D("0")))

        # 部分退货（退 1 瓶饮料 + 1 包薯片 + 1 瓶赠品）：核对退货方向明示（冲回成本为负，毛利影响正常商品为负、赠品退回为正）
        _, ret1 = self.return_sale(
            sale["id"],
            [dict(src_line=1, qty="1"), dict(src_line=2, qty="1"), dict(src_line=3, qty="1")],
            fund="微信", note="退货测试",
        )
        rdet = s.get("/retail/tickets", kind="sale_return", detail="true")
        r_by_src = {r["src_line"]: r for r in rdet["rows"]}
        # 饮料 1 瓶：amount=5.00, discount_share=0.50, net=4.50, cost=-2.00, profit=-2.50
        self.assertEqual((D(r_by_src[1]["amount"]), D(r_by_src[1]["discount_share"]), D(r_by_src[1]["net"]), D(r_by_src[1]["cost"]), D(r_by_src[1]["profit"])),
                         (D("5.00"), D("0.50"), D("4.50"), D("-2.00"), D("-2.50")))
        # 薯片 1 包：amount=4.00, discount_share=0.40, net=3.60, cost=-1.50, profit=-2.10
        self.assertEqual((D(r_by_src[2]["amount"]), D(r_by_src[2]["discount_share"]), D(r_by_src[2]["net"]), D(r_by_src[2]["cost"]), D(r_by_src[2]["profit"])),
                         (D("4.00"), D("0.40"), D("3.60"), D("-1.50"), D("-2.10")))
        # 赠品 1 瓶：amount=0, discount_share=0, net=0, cost=-2.00, profit=+2.00
        self.assertEqual((D(r_by_src[3]["amount"]), D(r_by_src[3]["discount_share"]), D(r_by_src[3]["net"]), D(r_by_src[3]["cost"]), D(r_by_src[3]["profit"])),
                         (D("0"), D("0"), D("0"), D("-2.00"), D("2.00")))
        self.assertEqual((D(rdet["cost"]), D(rdet["profit"])), (D("-5.50"), D("-2.60")))

        # 导出 1：销售按明细 XLSX
        resp_sd = self.export_raw(s, kind="sale", detail="true")
        self.assertEqual(resp_sd.headers["content-type"], XLSX)
        self.assertIn(f"filename*=UTF-8''{quote('零售小票明细')}.xlsx", resp_sd.headers["content-disposition"])
        _, ws_sd, sd_rows = read_book(resp_sd.content)
        self.assertEqual(ws_sd.title, "零售小票明细")
        sd_head = sd_rows[1]
        self.assertIn("整单优惠分摊", sd_head)
        self.assertIn("成本", sd_head)
        self.assertIn("毛利", sd_head)
        self.assertEqual(len(sd_rows) - 2, 4)  # sale2 的 1 行 + sale 的 3 行
        # 顺序与 /retail/tickets 完全一致
        api_sd = s.get("/retail/tickets", kind="sale", detail="true")["rows"]
        idx = {h: i for i, h in enumerate(sd_head)}
        self.assertEqual([(r[idx["小票号"]], r[idx["商品名称"]]) for r in sd_rows[2:]], [(x["no"], x["name"]) for x in api_sd])
        # 关键数值为真数值，前导零与公式文本为文字
        formula_row_num = next(r_idx for r_idx, r in enumerate(sd_rows[2:], start=3) if r[idx["小票号"]] == sale2["no"])
        self.assertEqual(ws_sd.cell(formula_row_num, idx["商品编号"] + 1).value, "00777")
        self.assertEqual(ws_sd.cell(formula_row_num, idx["商品编号"] + 1).data_type, "s")
        self.assertEqual(ws_sd.cell(formula_row_num, idx["条码"] + 1).value, "0069007778889")
        self.assertEqual(ws_sd.cell(formula_row_num, idx["条码"] + 1).data_type, "s")
        for col_name, want_text in (("商品名称", "=SUM(A1:A2)"), ("品牌", "=1+2"), ("商品备注", "=SUM(B1:B2)")):
            cell = ws_sd.cell(formula_row_num, idx[col_name] + 1)
            self.assertEqual(cell.value, want_text)
            self.assertEqual(cell.data_type, "s")
        # 核对 sale 第 1 行金额数值与公式关系
        sale1_row = next(r for r in sd_rows[2:] if r[idx["小票号"]] == sale["no"] and r[idx["商品编号"]] == "00018" and not r[idx["赠品"]])
        self.assertEqual(num_cell(sale1_row[idx["原金额"]]), D("10"))
        self.assertEqual(num_cell(sale1_row[idx["整单优惠分摊"]]), D("1"))
        self.assertEqual(num_cell(sale1_row[idx["实收额"]]), D("9"))
        self.assertEqual(num_cell(sale1_row[idx["成本"]]), D("4"))
        self.assertEqual(num_cell(sale1_row[idx["毛利"]]), D("5"))

        # 导出 2：销售按单据 XLSX（加分类筛选：命中一行仍导出整张小票）
        resp_st = self.export_raw(s, kind="sale", detail="false", category=self.cat_drink)
        _, ws_st, st_rows = read_book(resp_st.content)
        self.assertEqual(ws_st.title, "零售小票")
        st_idx = {h: i for i, h in enumerate(st_rows[1])}
        self.assertEqual(len(st_rows) - 2, 1)
        row_t = st_rows[2]
        self.assertEqual(row_t[st_idx["小票号"]], sale["no"])
        self.assertEqual(num_cell(row_t[st_idx["原金额"]]), D("22"))
        self.assertEqual(num_cell(row_t[st_idx["整单优惠"]]), D("2.2"))
        self.assertEqual(num_cell(row_t[st_idx["实收"]]), D("19.8"))
        self.assertEqual(num_cell(row_t[st_idx["成本"]]), D("10.5"))
        self.assertEqual(num_cell(row_t[st_idx["毛利"]]), D("9.3"))
        # 单据备注以 = 开头也写文字
        note_cell = ws_st.cell(3, st_idx["单据备注"] + 1)
        self.assertEqual((note_cell.value, note_cell.data_type), ("=1+1_主单", "s"))

        # 导出 3 & 4：退货按单据与按明细 XLSX（明示退货方向）
        resp_rt = self.export_raw(s, kind="sale_return", detail="false")
        self.assertIn(f"filename*=UTF-8''{quote('零售退货小票')}.xlsx", resp_rt.headers["content-disposition"])
        _, ws_rt, rt_rows = read_book(resp_rt.content)
        self.assertEqual(ws_rt.title, "零售退货小票")
        self.assertIn("退货", rt_rows[0][0])
        rt_idx = {h: i for i, h in enumerate(rt_rows[1])}
        self.assertEqual(rt_rows[2][rt_idx["退货小票号"]], ret1["no"])
        self.assertEqual(rt_rows[2][rt_idx["原小票号"]], sale["no"])
        self.assertEqual(num_cell(rt_rows[2][rt_idx["实退"]]), D("8.1"))
        self.assertEqual(num_cell(rt_rows[2][rt_idx["冲回成本"]]), D("-5.5"))
        self.assertEqual(num_cell(rt_rows[2][rt_idx["毛利影响"]]), D("-2.6"))

        resp_rd = self.export_raw(s, kind="sale_return", detail="true", brand="农夫山泉")
        self.assertIn(f"filename*=UTF-8''{quote('零售退货明细')}.xlsx", resp_rd.headers["content-disposition"])
        _, ws_rd, rd_rows = read_book(resp_rd.content)
        self.assertEqual(ws_rd.title, "零售退货明细")
        rd_idx = {h: i for i, h in enumerate(rd_rows[1])}
        self.assertEqual(len(rd_rows) - 2, 2)  # 饮料正常行 + 饮料赠品行
        normal_ret = next(r for r in rd_rows[2:] if not r[rd_idx["赠品"]])
        gift_ret = next(r for r in rd_rows[2:] if r[rd_idx["赠品"]] == "是")
        self.assertEqual(num_cell(normal_ret[rd_idx["整单优惠分摊"]]), D("0.5"))
        self.assertEqual(num_cell(normal_ret[rd_idx["实退额"]]), D("4.5"))
        self.assertEqual(num_cell(normal_ret[rd_idx["冲回成本"]]), D("-2"))
        self.assertEqual(num_cell(normal_ret[rd_idx["毛利影响"]]), D("-2.5"))
        self.assertEqual(num_cell(gift_ret[rd_idx["冲回成本"]]), D("-2"))
        self.assertEqual(num_cell(gift_ret[rd_idx["毛利影响"]]), D("2"))
        check(self, s.id)

    def test_export_all_pages_and_row_limit(self):
        """导出跨页取齐（不仅导当前页）；超过行数上限直接拒绝，不可静默删行。"""
        from erp import retail

        s = self.s
        created = []
        for i in range(5):
            created.append(self.checkout(lines=[dict(product=self.p_drink, qty="1", price="5.00")], paid="5.00", note=f"第{i}单"))

        # 缩页大小到 2，确认跨 3 页导出全部 5 条且顺序与列表一致
        with patch.object(retail, "EXPORT_PAGE_SIZE", 2):
            resp = self.export_raw(s, kind="sale", detail="false")
        _, _, data = read_book(resp.content)
        idx = {h: i for i, h in enumerate(data[1])}
        got_nos = [r[idx["小票号"]] for r in data[2:]]
        self.assertEqual(got_nos, [c["no"] for c in reversed(created)])

        # 缩上限到 3，确认 5 条直接 413 拒绝
        with patch.object(retail, "EXPORT_LIMIT", 3), patch.object(retail, "EXPORT_PAGE_SIZE", 2):
            self.refused(413, "一次最多导出 3 条", self.export_raw, s, kind="sale", detail="false")
        self.assertEqual(retail.EXPORT_LIMIT, 20000)

    def test_permissions_cost_hiding_and_scope_isolation(self):
        """无权限拒绝、禁看成本严格隐藏、限仓/空仓/仅本人防越权查导、无资金权限不泄余额。"""
        s = self.s
        other_sales = s.staff("sales", perms=["sale.view", "sale.edit", "customer.edit"], own_only=True)
        other_cust = s.party("customer", "他人专属客户", salesman=other_sales.account)

        # 主仓老板单 + 主仓他人单 + 分仓老板单 + 对应退货
        t_boss = self.checkout(party=self.c1, warehouse=s.wh, paid_fund=s.funds["现金"],
                               lines=[dict(product=self.p_drink, qty="2", price="5.00")], discount="1.00", paid="9.00", note="主仓老板")
        self.return_sale(t_boss["id"], [dict(src_line=1, qty="1")], fund="现金", note="主仓退货")
        t_other = self.checkout(who=other_sales, party=other_cust, warehouse=s.wh, paid_fund=s.funds["微信"],
                                lines=[dict(product=self.p_snack, qty="2", price="4.00")], paid="8.00", note="他人单")
        t_wh2 = self.checkout(party=self.c2, warehouse=self.wh2, paid_fund=s.funds["微信"],
                              lines=[dict(product=self.p_drink, qty="3", price="5.00")], discount="1.50", paid="13.50", note="分店单")

        def disable(who: Client, role: str):
            s.put(f"/members/{who.account}", {"name": role, "role": role, "active": False})

        # 1) 未登录与无 sale.view 权限拒绝
        self.refused(401, "请先登录", self.export_raw, Client(), kind="sale")
        buyer = s.staff("buyer")
        self.refused(403, "查看销售单", buyer.get, "/retail/tickets", kind="sale")
        self.refused(403, "查看销售单", self.export_raw, buyer, kind="sale")
        disable(buyer, "buyer")
        cash_only = s.staff("sales", perms=["cash.view"], own_only=False)
        self.refused(403, "查看销售单", self.export_raw, cash_only, kind="sale")
        disable(cash_only, "sales")

        # 2) 停用员工立即拒绝
        temp = s.staff("finance")
        self.export_raw(temp, kind="sale")
        disable(temp, "finance")
        self.refused(403, "已停用", self.export_raw, temp, kind="sale")

        # 3) 禁看成本（仓管员，无 cash.view、无 see_cost）：JSON 无 SECRET，XLSX 无 成本/毛利/进价 且不泄资金余额
        keeper = s.staff("keeper")
        for kind in ("sale", "sale_return"):
            for detail in ("false", "true"):
                res = keeper.get("/retail/tickets", kind=kind, detail=detail)
                self.assertFalse(keys(res) & SECRET, f"{kind}/{detail} 泄露了 {keys(res) & SECRET}")
                self.assertNotIn("balance", keys(res))
                raw = self.export_raw(keeper, kind=kind, detail=detail).content
                _, _, rows_x = read_book(raw)
                self.assertNotRegex(str(rows_x), "成本|毛利|进价")
                if detail == "true":
                    # 优惠分摊属于零售售价范畴，非成本，仍可正常核对
                    self.assertIn("整单优惠分摊", rows_x[1])
        disable(keeper, "keeper")

        # 4) 限仓账号（仅二号分店）：即使传主仓/制单人/客户/资金账户/备注也看不到主仓数据
        branch = s.staff("manager", warehouses=[self.wh2])
        for detail in ("false", "true"):
            b_res = branch.get("/retail/tickets", kind="sale", detail=detail)
            self.assertEqual(b_res["tickets"], 1)
            self.assertEqual(branch.get("/retail/tickets", kind="sale", detail=detail, warehouse=s.wh)["count"], 0)
            self.assertEqual(branch.get("/retail/tickets", kind="sale", detail=detail, party=self.c1)["count"], 0)
            self.assertEqual(branch.get("/retail/tickets", kind="sale", detail=detail, fund=s.funds["现金"])["count"], 0)
            _, _, b_rows = read_book(self.export_raw(branch, kind="sale", detail=detail).content)
            self.assertEqual(len(b_rows) - 2, 1)
            self.assertIn(t_wh2["no"], str(b_rows))
            self.assertNotIn(t_boss["no"], str(b_rows))
            self.assertNotIn("主仓老板", str(b_rows))
            _, _, b_wh1 = read_book(self.export_raw(branch, kind="sale", detail=detail, warehouse=s.wh).content)
            self.assertEqual(len(b_wh1), 2)  # 仅说明+表头，0 数据行
        disable(branch, "manager")

        # 5) 空仓库列表 warehouses=[]：全 0
        empty_wh = s.staff("manager", warehouses=[])
        _, _, ew_rows = read_book(self.export_raw(empty_wh, kind="sale", detail="true").content)
        self.assertEqual(len(ew_rows), 2)
        disable(empty_wh, "manager")

        # 6) 仅本人账号：即使传他人 maker / 他人客户 / 现金账户，也只能看到并导出自己的小票
        me_sales = s.staff("sales", perms=["sale.view", "sale.edit", "customer.edit"], own_only=True)
        my_ticket = self.checkout(who=me_sales, party=self.c1, warehouse=s.wh, paid_fund=s.funds["现金"],
                                  lines=[dict(product=self.p_drink, qty="1", price="5.00")], paid="5.00", note="我自己开的")
        for detail in ("false", "true"):
            self.assertEqual(me_sales.get("/retail/tickets", kind="sale", detail=detail)["tickets"], 1)
            self.assertEqual(me_sales.get("/retail/tickets", kind="sale", detail=detail, fund=s.funds["现金"])["tickets"], 1)
            self.assertEqual(me_sales.get("/retail/tickets", kind="sale", detail=detail, maker=s.account)["count"], 0)
            self.assertEqual(me_sales.get("/retail/tickets", kind="sale", detail=detail, party=other_cust)["count"], 0)
            self.assertEqual(me_sales.get("/retail/tickets", kind="sale", detail=detail, fund=s.funds["微信"])["count"], 0)
            _, _, my_rows = read_book(self.export_raw(me_sales, kind="sale", detail=detail).content)
            self.assertEqual(len(my_rows) - 2, 1)
            self.assertIn(my_ticket["no"], str(my_rows))
            self.assertNotIn(t_boss["no"], str(my_rows))
            self.assertNotIn(t_other["no"], str(my_rows))
            self.assertNotIn("他人专属客户", str(my_rows))
            self.assertNotRegex(str(my_rows), "成本|毛利|进价")
        disable(me_sales, "sales")

        # 7) 财务（有 see_cost、全范围）：看得到成本和毛利，导出也有对应列
        fin = s.staff("finance")
        _, _, fin_rows = read_book(self.export_raw(fin, kind="sale", detail="true").content)
        self.assertIn("成本", fin_rows[1])
        self.assertIn("毛利", fin_rows[1])
        disable(fin, "finance")

        # 8) 绕过 @route 直接调用 export_tickets 仍显式拦截无权限
        from erp.retail import export_tickets

        class FakeWork:
            def need(self, *perms):
                from erp.rules import Stop
                raise Stop(403, f"缺少 {perms}")

        with self.assertRaises(Exception) as err:
            asyncio.run(export_tickets(FakeWork()))
        self.assertEqual(getattr(err.exception, "status", None), 403)
        check(self, s.id)

    def test_cross_company_isolation_and_concurrent_export(self):
        """跨企业严格隔离：并发导出与兼职切换企业绝不串数，传别家筛选编号返回空。"""
        a = self.s
        b = Shop("蓝海商贸")
        b_cat = b.post("/categories", {"name": "乙分类"})["id"]
        b_cust = b.party("customer", "乙客户")
        b_prod = b.product("乙商品", code="00999", category=b_cat, brand="乙品牌", retail_price="8.00",
                           opening=[{"warehouse": b.wh, "qty": "20", "price": "3.00"}])

        ta = self.checkout(party=self.c1, warehouse=a.wh, paid_fund=a.funds["现金"],
                           lines=[dict(product=self.p_drink, qty="2", price="5.00")], paid="10.00", note="甲店专属备注")
        # 先在乙店开一张普通批发单，使乙店零售小票号与甲店明显不同
        b.doc("sale", [(b_prod, 1, "8.00")], party=b_cust)
        tb = b.post("/retail/checkout", dict(
            key=uuid.uuid4().hex, type="sale", party=b_cust, warehouse=b.wh,
            lines=[dict(product=b_prod, qty="3", price="8.00")], discount="0", paid="24.00", paid_fund=b.funds["现金"], note="乙店专属备注",
        ))
        self.assertNotEqual(ta["no"], tb["no"])

        # 传甲店编号去查/导乙店均返回 0
        for params in (
            {"warehouse": a.wh}, {"party": self.c1}, {"maker": a.account},
            {"fund": a.funds["现金"]}, {"category": self.cat_drink}, {"brand": "农夫山泉"}, {"note": "甲店专属备注"},
        ):
            self.assertEqual(b.get("/retail/tickets", kind="sale", **params)["count"], 0)
            _, _, rows_b = read_book(self.export_raw(b, kind="sale", detail="true", **params).content)
            self.assertEqual(len(rows_b), 2)

        # 并发导出两家企业
        with ThreadPoolExecutor(4) as pool:
            futs = [
                pool.submit(self.export_raw, who, kind="sale", detail=det)
                for who, det in ((a, "false"), (b, "false"), (a, "true"), (b, "true"))
            ]
            raws = [f.result().content for f in futs]

        for raw, own_tag, other_tag, own_no, other_no in (
            (raws[0], "星河便利店抬头", "蓝海商贸", ta["no"], tb["no"]),
            (raws[1], "蓝海商贸", "星河便利店抬头", tb["no"], ta["no"]),
            (raws[2], "甲店专属备注", "乙店专属备注", ta["no"], tb["no"]),
            (raws[3], "乙店专属备注", "甲店专属备注", tb["no"], ta["no"]),
        ):
            _, _, rows_x = read_book(raw)
            text = str(rows_x)
            self.assertIn(own_tag, text)
            self.assertIn(own_no, text)
            self.assertNotIn(other_tag, text)
            self.assertNotIn(other_no, text)

        # 同一员工在两家企业任职，切到哪家只导哪家
        fin = a.staff("finance")
        code = b.post("/members", {"phone": fin.phone, "name": "兼职财务", "role": "finance"})["code"]
        fin.post("/join", {"company": b.id, "code": code, "password": "onlyme123"})
        fin = Client().login(fin.phone, "onlyme123")
        fin.post("/choose", {"company": a.id})
        _, _, fa = read_book(self.export_raw(fin, kind="sale", detail="true").content)
        self.assertIn(ta["no"], str(fa))
        self.assertNotIn(tb["no"], str(fa))
        fin.post("/choose", {"company": b.id})
        _, _, fb = read_book(self.export_raw(fin, kind="sale", detail="true").content)
        self.assertIn(tb["no"], str(fb))
        self.assertNotIn(ta["no"], str(fb))
        check(self, a.id)
        check(self, b.id)


if __name__ == "__main__":
    unittest.main()
