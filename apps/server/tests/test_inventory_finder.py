"""商品收发汇总与进销存变动的制单人、单据备注筛选及商品图片验收测试（W055/W056）。"""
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

import asyncpg
from openpyxl import load_workbook

from .support import DB, Client, D, Fail, Shop, check

XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
AMOUNT_KEYS = {"open_amount", "in_amount", "out_amount", "adjust_amount", "close_amount", "net_amount", "includes_fix"}
SECRET_KEYS = {"cost", "buy_price", "profit", "gross", "stock_value", "all_value", "last"} | AMOUNT_KEYS
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
JPG = b"\xff\xd8\xff\xe0" + b"\x00" * 64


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


def dec_cell(val) -> D:
    assert isinstance(val, (int, float)) and not isinstance(val, bool), f"期望数值单元格，实际为 {val!r}"
    if isinstance(val, float):
        assert not (math.copysign(1.0, val) < 0 and val == 0.0), f"发现 -0.0: {val!r}"
    return D(str(val))


class InventoryFinder(unittest.TestCase):
    def refused(self, status, words, fn, *a, **k):
        with self.assertRaises(Fail) as e:
            fn(*a, **k)
        self.assertEqual(e.exception.status, status, e.exception)
        if words:
            self.assertIn(words, e.exception.body["error"])

    def export_raw(self, client: Client, **params):
        r = client.http.get("/export/inventory", params={k: v for k, v in params.items() if v is not None})
        if r.status_code >= 400:
            raise Fail(r)
        return r

    def upload(self, client: Client, raw: bytes = PNG) -> int:
        return client.call("POST", "/files", content=raw)["id"]

    def assert_all_views_reconcile(self, client: Client, *, has_cost: bool = True, **params):
        """核对按商品、按来源、按商品分来源三视图总计、行合计与守恒关系完全一致。"""
        rep_p = client.get("/reports/inventory", group="product", size=500, **params)
        rep_k = client.get("/reports/inventory", group="kind", size=500, **params)
        rep_m = client.get("/reports/inventory", group="matrix", size=500, **params)

        q_fields = ("open_qty", "in_qty", "out_qty", "adjust_qty", "close_qty")
        a_fields = ("open_amount", "in_amount", "out_amount", "adjust_amount", "close_amount")

        for rep in (rep_p, rep_k, rep_m):
            self.assertEqual(D(rep["open_qty"]) + D(rep["in_qty"]) - D(rep["out_qty"]) + D(rep["adjust_qty"]), D(rep["close_qty"]))
            if has_cost:
                self.assertEqual(D(rep["open_amount"]) + D(rep["in_amount"]) - D(rep["out_amount"]) + D(rep["adjust_amount"]), D(rep["close_amount"]))
            else:
                self.assertFalse(all_keys(rep) & SECRET_KEYS, all_keys(rep) & SECRET_KEYS)

        for f in q_fields:
            self.assertEqual(D(rep_p[f]), D(rep_k[f]), f)
            self.assertEqual(D(rep_p[f]), D(rep_m[f]), f)
        if has_cost:
            for f in a_fields:
                self.assertEqual(D(rep_p[f]), D(rep_k[f]), f)
                self.assertEqual(D(rep_p[f]), D(rep_m[f]), f)

        self.assertEqual(rep_p["count"], rep_m["count"])
        self.assertEqual([r["id"] for r in rep_p["rows"]], [r["id"] for r in rep_m["rows"]])

        for f in q_fields:
            self.assertEqual(sum((D(r[f]) for r in rep_p["rows"]), D(0)), D(rep_p[f]), f)
        for f in ("in_qty", "out_qty", "adjust_qty"):
            self.assertEqual(sum((D(r[f]) for r in rep_k["rows"]), D(0)), D(rep_k[f]), f)
        self.assertEqual(sum((D(r["net_qty"]) for r in rep_k["rows"]), D(0)), D(rep_k["close_qty"]) - D(rep_k["open_qty"]))
        if has_cost:
            for f in a_fields:
                self.assertEqual(sum((D(r[f]) for r in rep_p["rows"]), D(0)), D(rep_p[f]), f)
            for f in ("in_amount", "out_amount", "adjust_amount"):
                self.assertEqual(sum((D(r[f]) for r in rep_k["rows"]), D(0)), D(rep_k[f]), f)
            self.assertEqual(sum((D(r["net_amount"]) for r in rep_k["rows"]), D(0)), D(rep_k["close_amount"]) - D(rep_k["open_amount"]))

        for row in rep_m["rows"]:
            self.assertEqual(D(row["open_qty"]) + D(row["in_qty"]) - D(row["out_qty"]) + D(row["adjust_qty"]), D(row["close_qty"]), row)
            self.assertEqual(sum((D(x["in_qty"]) for x in row["sources"]), D(0)), D(row["in_qty"]), row)
            self.assertEqual(sum((D(x["out_qty"]) for x in row["sources"]), D(0)), D(row["out_qty"]), row)
            self.assertEqual(sum((D(x["adjust_qty"]) for x in row["sources"]), D(0)), D(row["adjust_qty"]), row)
            self.assertEqual(sum((D(x["net_qty"]) for x in row["sources"]), D(0)), D(row["close_qty"]) - D(row["open_qty"]), row)
            if has_cost:
                self.assertEqual(D(row["open_amount"]) + D(row["in_amount"]) - D(row["out_amount"]) + D(row["adjust_amount"]), D(row["close_amount"]), row)
                self.assertEqual(sum((D(x["in_amount"]) for x in row["sources"]), D(0)), D(row["in_amount"]), row)
                self.assertEqual(sum((D(x["out_amount"]) for x in row["sources"]), D(0)), D(row["out_amount"]), row)
                self.assertEqual(sum((D(x["adjust_amount"]) for x in row["sources"]), D(0)), D(row["adjust_amount"]), row)
                self.assertEqual(sum((D(x["net_amount"]) for x in row["sources"]), D(0)), D(row["close_amount"]) - D(row["open_amount"]), row)

        return rep_p, rep_k, rep_m

    def test_maker_note_same_doc_intersection_dedup_full_balance_and_pagination(self):
        """核对同单交集、一商品多笔去重、完整期初/期间/期末结存口径不变、分页汇总一致及离职制单人可查。"""
        s = Shop("收发检索核对")
        wh2 = s.warehouse("分仓")
        cat = s.post("/categories", {"name": "饮品"})["id"]
        maker_a = s.staff("admin", name="制单员甲")
        maker_b = s.staff("admin", name="制单员乙")
        sales_c = s.staff("sales", name="业务员丙")
        c = s.party("customer", "连锁超市")
        v = s.party("supplier", "总代理")

        day1 = (dt.date.fromisoformat(s.today) - dt.timedelta(days=2)).isoformat()
        day2 = s.today

        p_multi = s.product("矿泉水", code="00011", barcode="0690000000011", category=cat, brand="清泉", buy_price="5")
        p_split = s.product("气泡水", code="00012", barcode="0690000000012", category=cat, brand="清泉", buy_price="5")
        p_other = s.product("苏打水", code="00013", barcode="0690000000013", category=cat, brand="气泡", buy_price="5")
        p_zero = s.product("零库存新品", code="00014", barcode="0690000000014", category=cat, brand="清泉", buy_price="4")

        # 期初（day1，在本期之前）：
        # p_multi 期初 10@5=50（由 maker_b 制单），p_split 期初 8@5=40，p_other 期初 6@5=30（由 maker_a 制单带“春季 团购”）
        s.doc("stock_in", [(p_multi, 10, 5)], reason="opening", who=maker_b, date=day1, note="期初入账")
        s.doc("stock_in", [(p_split, 8, 5)], reason="opening", date=day1, note="期初入账")
        s.doc("stock_in", [(p_other, 6, 5)], reason="opening", who=maker_a, date=day1, note="春季 团购 仅期初")

        # 本期（day2）：
        # 1) p_multi 有多笔匹配 maker_a + "春季 团购"（含同单两行 + 调拨双流水），同时还有 maker_b 的非匹配销售和高价进退（产生企业尾差 fix）
        s.doc(
            "purchase",
            [
                {"product": p_multi, "qty": "4", "price": "5"},
                {"product": p_multi, "qty": "2", "price": "5"},
            ],
            party=v,
            who=maker_a,
            salesman=sales_c.account,
            date=day2,
            note="春季 团购 补货一号",
        )
        s.doc("transfer", [(p_multi, 3)], warehouse=s.wh, to_warehouse=wh2, who=maker_a, date=day2, note="春季 团购 调拨")
        s.doc("sale", [(p_multi, 2, 10)], party=c, who=maker_b, date=day2, note="日常零售发出")
        # 高价进退 10@9=90（原结存 14@5=70 -> 剩 4 件，账面 70-90=-20 < 0 -> settle 调到 20，fix=+40）
        s.doc("purchase_return", [(p_multi, 10, 9)], party=v, who=maker_b, date=day2, note="退回高价批")

        # 2) p_split：两张不同单据分别满足 maker 和 note，测试严格同单交集
        #    单1：maker_a，note="春季 普单"；单2：maker_b，note="团购 冷链"
        s.doc("purchase", [(p_split, 5, 5)], party=v, who=maker_a, date=day2, note="春季 普单")
        s.doc("sale", [(p_split, 2, 10)], party=c, who=maker_b, date=day2, note="团购 冷链")

        # 3) p_other 本期只有 maker_b 的无关单据（其“春季 团购”单在期初 day1，不在本期！）
        s.doc("sale", [(p_other, 1, 10)], party=c, who=maker_b, date=day2, note="普通单")

        # 4) 草稿单不计入命中
        s.doc("sale", [(p_other, 1, 10)], party=c, who=maker_a, date=day2, note="春季 团购 草稿", approve=False)

        span = {"since": day2, "until": day2}
        full_p = {r["id"]: r for r in s.get("/reports/inventory", group="product", size=50, **span)["rows"]}
        full_m = {r["id"]: r for r in s.get("/reports/inventory", group="matrix", size=50, **span)["rows"]}

        # A. 严格同单交集：maker_a + "春季 团购" 仅命中 p_multi，不命中 p_split（条件分散在两张单）或 p_other（仅期初/草稿）
        rep_p, rep_k, rep_m = self.assert_all_views_reconcile(s, maker=maker_a.account, note="春季 团购", **span)
        self.assertEqual(rep_p["count"], 1)
        self.assertEqual([r["id"] for r in rep_p["rows"]], [p_multi])
        # 一商品多笔匹配严格去重，且该商品期初/期间/期末数量与金额与无筛选全表完全一致（含 maker_b 的销售、进退与企业尾差 fix！）
        self.assertEqual(rep_p["rows"][0], full_p[p_multi])
        self.assertEqual(rep_m["rows"][0], full_m[p_multi])
        self.assertEqual((D(rep_p["close_qty"]), D(rep_p["close_amount"])), s.stock(p_multi)[:2])
        self.assertIn("fix", {r["kind"] for r in rep_k["rows"]})
        self.assertIn("sale", {r["kind"] for r in rep_k["rows"]})
        self.assertIn("purchase_return", {r["kind"] for r in rep_k["rows"]})

        # B. show_all=True 在命中时只显示命中商品，不混入未命中的零库存商品 p_zero 或未命中商品
        for grp in ("product", "matrix"):
            on = s.get("/reports/inventory", group=grp, show_all=True, maker=maker_a.account, note="春季 团购", **span)
            self.assertEqual([r["id"] for r in on["rows"]], [p_multi])
            self.assertNotIn(p_zero, {r["id"] for r in on["rows"]})

        # C. 仅按跨单双词 "春季 冷链" 检索：p_split 一张单含“春季”、另一张单含“冷链”，同单交集必须返回空（全量也空）
        for show_all in (False, True):
            ep, ek, em = self.assert_all_views_reconcile(s, note="春季 冷链", show_all=show_all, **span)
            self.assertEqual((ep["count"], ep["rows"], ek["count"], em["sources"]), (0, [], 0, []))
            self.assertEqual((D(ep["open_qty"]), D(ep["close_qty"]), D(ep["close_amount"])), (0, 0, 0))

        # D. 仅按 maker_a 检索：命中 p_multi 和 p_split（不命中本期无 maker_a 单的 p_other，不把业务员 sales_c 当制单人）
        ma_p, ma_k, ma_m = self.assert_all_views_reconcile(s, maker=maker_a.account, **span)
        self.assertEqual({r["id"] for r in ma_p["rows"]}, {p_multi, p_split})
        for pid in (p_multi, p_split):
            self.assertEqual(next(r for r in ma_p["rows"] if r["id"] == pid), full_p[pid])
        self.assertEqual(s.get("/reports/inventory", maker=sales_c.account, show_all=True, **span)["count"], 0)

        # E. 分页一致性：size=1 分两页，每页总计和矩阵全局 sources 与全量一致
        for grp in ("product", "matrix"):
            pg1 = s.get("/reports/inventory", group=grp, maker=maker_a.account, page=1, size=1, **span)
            pg2 = s.get("/reports/inventory", group=grp, maker=maker_a.account, page=2, size=1, **span)
            self.assertEqual((pg1["count"], len(pg1["rows"]), len(pg2["rows"])), (2, 1, 1))
            self.assertEqual([r["id"] for r in pg1["rows"] + pg2["rows"]], [r["id"] for r in ma_p["rows"]])
            self.assertEqual((D(pg1["close_qty"]), D(pg1["close_amount"])), (D(pg2["close_qty"]), D(pg2["close_amount"])))
            self.assertEqual((D(pg1["close_qty"]), D(pg1["close_amount"])), (D(ma_p["close_qty"]), D(ma_p["close_amount"])))
            if grp == "matrix":
                self.assertEqual(pg1["sources"], pg2["sources"])
                self.assertEqual(pg1["sources"], ma_m["sources"])

        # F. 无筛选与纯空白备注完全兼容（含 show_all=True 保留零库存商品 p_zero）
        blank_p = s.get("/reports/inventory", group="product", note="   ", show_all=True, **span)
        plain_p = s.get("/reports/inventory", group="product", show_all=True, **span)
        self.assertEqual(blank_p, plain_p)
        self.assertIn(p_zero, {r["id"] for r in plain_p["rows"]})

        # G. 离职停用的制单人历史单据仍可检索并导出
        s.put(f"/members/{maker_a.account}", {"name": "已离职甲", "role": "admin", "active": False})
        after_off = s.get("/reports/inventory", maker=maker_a.account, note="春季 团购", **span)
        self.assertEqual([r["id"] for r in after_off["rows"]], [p_multi])
        _, _, off_book = read_book(self.export_raw(s, maker=maker_a.account, note="春季 团购", **span).content)
        self.assertIn("已离职甲", off_book[0][0])
        check(self, s.id)

    def test_note_wildcard_escaping_and_unapprove_void_edit_exclusion(self):
        """备注逐词转义 %、_、\\ 通配符；反审核、作废及修改移除商品/改仓后的历史冲销单不再误命中。"""
        s = Shop("通配符与冲销")
        wh2 = s.warehouse("二仓")
        c = s.party("customer")
        v = s.party("supplier")
        day1 = (dt.date.fromisoformat(s.today) - dt.timedelta(days=1)).isoformat()
        day2 = s.today

        p_pct = s.product("含百分号品", code="W01")
        p_pct_fake = s.product("不含百分号品", code="W02")
        p_under = s.product("含下划线品", code="W03")
        p_under_fake = s.product("不含下划线品", code="W04")
        p_slash = s.product("含反斜杠品", code="W05")
        p_slash_fake = s.product("不含反斜杠品", code="W06")
        p_both = s.product("双通配符品", code="W07")
        p_rev = s.product("反审作废品", code="W08")
        p_edit = s.product("改单移除品", code="W09")
        p_keep = s.product("改单保留品", code="W10")

        # 给 p_rev / p_edit 建期初库存，确保即使 show_all=False 也有期初结存，若误命中一定会暴露出来
        s.doc("stock_in", [(p_rev, 5, 2), (p_edit, 5, 2)], reason="opening", date=day1, note="历史期初")

        # 含与不含特殊通配符的单据
        s.doc("purchase", [(p_pct, 3, 2)], party=v, date=day2, note="折扣50%特惠")
        s.doc("purchase", [(p_pct_fake, 3, 2)], party=v, date=day2, note="折扣500元")
        s.doc("purchase", [(p_under, 3, 2)], party=v, date=day2, note="货位A_1区")
        s.doc("purchase", [(p_under_fake, 3, 2)], party=v, date=day2, note="货位AX1区")
        s.doc("purchase", [(p_slash, 3, 2)], party=v, date=day2, note="批次X\\Y入库")
        s.doc("purchase", [(p_slash_fake, 3, 2)], party=v, date=day2, note="批次XY入库")
        s.doc("purchase", [(p_both, 3, 2)], party=v, date=day2, note="让利50% 货位A_1 路径X\\Y")

        # 1) 审核后立即反审核 / 作废的单据不得命中
        d_unapp = s.doc("sale", [(p_rev, 2, 5)], party=c, date=day2, note="仅反审核单")
        s.act(d_unapp, "unapprove")
        d_void = s.doc("sale", [(p_rev, 1, 5)], party=c, date=day2, note="仅作废单")
        s.act(d_void, "void")

        # 2) 审核后反审核、移除 p_edit 并改仓到 wh2 后重审：
        #    p_edit 在主仓和全仓均不得命中，p_keep 仅在 wh2 命中而不在主仓命中
        d_edit = s.doc("purchase", [(p_edit, 4, 2), (p_keep, 4, 2)], party=v, warehouse=s.wh, date=day2, note="改单改仓特标")
        s.act(d_edit, "unapprove")
        s.put(
            f"/docs/{d_edit}",
            {
                "key": uuid.uuid4().hex,
                "type": "purchase",
                "party": v,
                "warehouse": wh2,
                "date": day2,
                "note": "改单改仓特标",
                "approve": True,
                "lines": [{"product": p_keep, "qty": "4", "price": "2"}],
            },
        )

        span = {"since": day2, "until": day2}
        # 逐词转义验证
        self.assertEqual({r["id"] for r in s.get("/reports/inventory", note="50%", **span)["rows"]}, {p_pct, p_both})
        self.assertEqual({r["id"] for r in s.get("/reports/inventory", note="A_1", **span)["rows"]}, {p_under, p_both})
        self.assertEqual({r["id"] for r in s.get("/reports/inventory", note="X\\Y", **span)["rows"]}, {p_slash, p_both})
        self.assertEqual({r["id"] for r in s.get("/reports/inventory", note="%", **span)["rows"]}, {p_pct, p_both})
        self.assertEqual({r["id"] for r in s.get("/reports/inventory", note="_", **span)["rows"]}, {p_under, p_both})
        self.assertEqual({r["id"] for r in s.get("/reports/inventory", note="\\", **span)["rows"]}, {p_slash, p_both})
        self.assertEqual([r["id"] for r in s.get("/reports/inventory", note="50% A_1 X\\Y", **span)["rows"]], [p_both])
        self.assertEqual(s.get("/reports/inventory", note="%_'\\; DROP TABLE doc;--", show_all=True, **span)["count"], 0)

        # 反审核、作废、移除商品与改仓原仓均不命中
        for kw in ({"note": "仅反审核单"}, {"note": "仅作废单"}):
            for show_all in (False, True):
                res = s.get("/reports/inventory", show_all=show_all, **kw, **span)
                self.assertEqual((res["count"], res["rows"]), (0, []), (kw, show_all))
        self.assertEqual([r["id"] for r in s.get("/reports/inventory", note="改单改仓特标", **span)["rows"]], [p_keep])
        self.assertEqual(s.get("/reports/inventory", note="改单改仓特标", warehouse=s.wh, show_all=True, **span)["count"], 0)
        self.assertEqual([r["id"] for r in s.get("/reports/inventory", note="改单改仓特标", warehouse=wh2, **span)["rows"]], [p_keep])
        check(self, s.id)

    def test_permissions_doc_vis_non_inference_warehouse_scope_and_no_cost(self):
        """严防借制单人/备注反推无原单查看权的记录；保持全表门禁、限仓单向可见、无成本隐藏金额。"""
        s = Shop("权限与防反推")
        s.put("/settings", {"points_rate": "1"})
        wh2 = s.warehouse("分仓")
        wh3 = s.warehouse("三仓")
        p = s.product("核心商品", code="00301", buy_price="4", trade_price="10", retail_price="10")
        p_tr = s.product("调拨商品", code="00302", buy_price="4", trade_price="10", retail_price="10")
        c = s.party("customer", "重要客户")
        v = s.party("supplier", "机密厂商")

        maker_buy = s.staff("buyer", name="采购专员")
        maker_sale = s.staff("admin", name="销售主管")
        # 先把两张业务单据做好，再释放临时账号席位，避免超过试用账号上限
        s.doc("purchase", [(p, 20, 4)], party=v, warehouse=s.wh, who=maker_buy, note="机密采购条款")
        s.doc("purchase", [(p_tr, 10, 4)], party=v, warehouse=s.wh, who=maker_buy, note="调拨备货采购")
        s.doc("sale", [(p, 3, 10)], party=c, warehouse=s.wh, who=maker_sale, note="大客户批发密单")
        s.post(
            "/retail/checkout",
            {
                "key": uuid.uuid4().hex,
                "type": "sale",
                "party": c,
                "warehouse": s.wh,
                "lines": [{"product": p, "qty": "2", "price": "10"}],
                "paid": "20",
                "note": "收银机密小票",
            },
        )
        s.post(
            "/exchanges",
            {
                "key": uuid.uuid4().hex,
                "party": c,
                "warehouse": s.wh,
                "approve": True,
                "lines": [{"product": p, "qty": "1", "unit_points": "5"}],
                "note": "积分兑换礼盒",
            },
        )
        # 调拨：主仓 -> 分仓 4（分仓可见），主仓 -> 三仓 2（分仓不可见）
        s.doc("transfer", [(p_tr, 4)], warehouse=s.wh, to_warehouse=wh2, note="调入分仓指令")
        s.doc("transfer", [(p_tr, 2)], warehouse=s.wh, to_warehouse=wh3, note="调入三仓绝密")
        # 主仓高价进退产生企业尾差 fix
        s.doc("purchase_return", [(p, 12, 8)], party=v, warehouse=s.wh, who=maker_buy, note="机密高价退货")

        s.put(f"/members/{maker_buy.account}", {"name": "采购专员", "role": "buyer", "active": False})
        s.put(f"/members/{maker_sale.account}", {"name": "销售主管", "role": "admin", "active": False})

        day = {"since": s.today, "until": s.today}

        def disable(who: Client, role: str):
            s.put(f"/members/{who.account}", {"name": role, "role": role, "active": False})

        # 1) 全表门禁保持不变：未登录、缺 report.view、缺 stock.view、仅本人（即使带上 maker=自己）全部拒绝
        self.refused(401, "请先登录", Client().get, "/reports/inventory", maker=s.account, **day)
        self.refused(401, "请先登录", self.export_raw, Client(), maker=s.account, **day)

        own_only = s.staff("sales", perms=["report.view", "stock.view", "sale.view"], see_cost=True, own_only=True)
        self.refused(403, "只能看自己经手的", own_only.get, "/reports/inventory", maker=own_only.account, **day)
        self.refused(403, "只能看自己经手的", self.export_raw, own_only, maker=own_only.account, **day)
        disable(own_only, "sales")

        no_stock = s.staff("sales", perms=["report.view", "sale.view"], see_cost=True, own_only=False)
        self.refused(403, "查看库存", no_stock.get, "/reports/inventory", note="大客户", **day)
        self.refused(403, "查看库存", self.export_raw, no_stock, note="大客户", **day)
        disable(no_stock, "sales")

        # 2) 有 report.view + stock.view + sale.view，但无 buy.view：
        #    绝不能借采购制单人或采购备注反推出采购单；可以查销售单、零售小票和库存单
        sale_rep = s.staff("manager", perms=["report.view", "stock.view", "sale.view"], see_cost=False, own_only=False)
        for leak in (
            {"maker": maker_buy.account},
            {"note": "机密采购条款"},
            {"note": "机密高价退货"},
            {"maker": maker_buy.account, "note": "机密采购条款"},
        ):
            for grp in ("product", "kind", "matrix"):
                got = sale_rep.get("/reports/inventory", group=grp, show_all=True, **leak, **day)
                self.assertEqual((got["count"], got["rows"]), (0, []), (grp, leak))
            _, _, xrows = read_book(self.export_raw(sale_rep, group="matrix", show_all=True, **leak, **day).content)
            self.assertEqual(len(xrows), 2, leak)
            self.assertNotRegex(str(xrows), "金额|成本|尾差")

        # 可以查自己有权看到的销售单、零售小票、调拨单，且严禁返回任何成本金额
        sp, sk, sm = self.assert_all_views_reconcile(sale_rep, has_cost=False, maker=maker_sale.account, note="大客户批发密单", **day)
        self.assertEqual([r["id"] for r in sp["rows"]], [p])
        self.assertEqual([r["id"] for r in sale_rep.get("/reports/inventory", note="收银机密小票", **day)["rows"]], [p])
        self.assertEqual([r["id"] for r in sale_rep.get("/reports/inventory", note="调入分仓指令", **day)["rows"]], [p_tr])
        # 禁成本导出工作簿含筛选说明，不含金额/成本/尾差
        for grp in ("product", "kind", "matrix"):
            _, _, xrows = read_book(self.export_raw(sale_rep, group=grp, maker=maker_sale.account, note="大客户批发密单", **day).content)
            self.assertIn("销售主管", xrows[0][0])
            self.assertIn("大客户批发密单", xrows[0][0])
            self.assertIn("完整结存", xrows[0][0])
            self.assertNotRegex(str(xrows), "金额|成本|尾差")
            self.assertGreaterEqual(len(xrows), 4)
        disable(sale_rep, "manager")

        # 3) 有 report.view + stock.view + buy.view，但无 sale.view：
        #    绝不能借销售/零售单的制单人或备注反推销售单；可以查采购单与库存单（含积分兑换的 stock_out 原单）
        buy_rep = s.staff("finance", perms=["report.view", "stock.view", "buy.view"], see_cost=True, own_only=False)
        for leak in ({"maker": maker_sale.account}, {"note": "大客户批发密单"}, {"note": "收银机密小票"}):
            got = buy_rep.get("/reports/inventory", show_all=True, **leak, **day)
            self.assertEqual((got["count"], got["rows"]), (0, []), leak)
            _, _, xrows = read_book(self.export_raw(buy_rep, show_all=True, **leak, **day).content)
            self.assertEqual(len(xrows), 2, leak)
        bp, _, _ = self.assert_all_views_reconcile(buy_rep, has_cost=True, maker=maker_buy.account, note="机密采购条款", **day)
        self.assertEqual([r["id"] for r in bp["rows"]], [p])
        self.assertEqual([r["id"] for r in buy_rep.get("/reports/inventory", note="积分兑换礼盒", **day)["rows"]], [p])
        disable(buy_rep, "finance")

        # 4) 纯库存报表岗位（仅 report.view + stock.view，无 sale.view、无 buy.view）：
        #    采购和销售都不可反推，调拨单可查
        stock_rep = s.staff("finance", perms=["report.view", "stock.view"], see_cost=False, own_only=False)
        for leak in ({"maker": maker_buy.account}, {"maker": maker_sale.account}, {"note": "机密采购条款"}, {"note": "大客户批发密单"}):
            self.assertEqual(stock_rep.get("/reports/inventory", show_all=True, **leak, **day)["count"], 0, leak)
        self.assertEqual([r["id"] for r in stock_rep.get("/reports/inventory", note="调入分仓指令", **day)["rows"]], [p_tr])
        disable(stock_rep, "finance")

        # 5) 限仓账号（仅授权分仓 wh2）：
        #    主仓和三仓单据不可命中，调入分仓的调拨单在分仓侧可见且仅计分仓结存；传越权主仓导出不泄露“主仓库”名称
        wh2_user = s.staff("finance", warehouses=[wh2])
        for leak in ({"note": "调拨备货采购"}, {"note": "调入三仓绝密"}, {"maker": maker_buy.account}, {"note": "大客户批发密单"}):
            self.assertEqual(wh2_user.get("/reports/inventory", show_all=True, **leak, **day)["count"], 0, leak)
        wp, _, wm = self.assert_all_views_reconcile(wh2_user, has_cost=True, note="调入分仓指令", **day)
        self.assertFalse(wp["includes_fix"])
        self.assertEqual([r["id"] for r in wp["rows"]], [p_tr])
        self.assertEqual((D(wp["rows"][0]["in_qty"]), D(wp["rows"][0]["out_qty"]), D(wp["rows"][0]["close_qty"])), (4, 0, 4))
        self.assertEqual(wm["rows"][0]["sources"][0]["kind"], "transfer")

        # 传越权主仓：返回空且工作簿说明绝不出现“主仓库”
        _, _, bad_wh_rows = read_book(
            self.export_raw(wh2_user, warehouse=s.wh, note="调入分仓指令", show_all=True, **day).content
        )
        self.assertEqual(len(bad_wh_rows), 2)
        self.assertNotIn("主仓库", bad_wh_rows[0][0])
        disable(wh2_user, "finance")

        # 6) 直接验证 stock_warehouses=[] 与 w.warehouses 交叉约束，以及直接调用 export_inventory 的显式权限门禁
        from erp import db as erp_db
        from erp import inventory_flow
        from erp.rules import Stop

        async def check_internal_scopes():
            conn = await asyncpg.connect(DB.url("erp_app", "biz0"))
            try:
                await erp_db._prepare(conn)
                async with conn.transaction():
                    me = await conn.fetchrow("SELECT * FROM enter($1, $2)", s.id, s.account)
                    base_w = erp_db.Work(conn, s.id, s.account, dict(me) | {"seats": 5, "expires": dt.date(2099, 1, 1)})
                    today_d = dt.date.fromisoformat(s.today)

                    # stock_warehouses=[] + note + show_all=True -> 空
                    w_empty = copy(base_w)
                    w_empty.stock_warehouses = []
                    res_e = await inventory_flow.inventory(w_empty, since=today_d, until=today_d, note="调入分仓指令", show_all=True)
                    self.assertEqual((res_e["count"], res_e["rows"]), (0, []))

                    # w.warehouses=[wh2] 且 stock_warehouses=[s.wh, wh2]：仍不得越出原单仓库范围匹配主仓采购单
                    w_narrow_doc = copy(base_w)
                    w_narrow_doc.warehouses = [wh2]
                    w_narrow_doc.stock_warehouses = [s.wh, wh2]
                    res_nd = await inventory_flow.inventory(w_narrow_doc, since=today_d, until=today_d, note="机密采购条款", show_all=True)
                    self.assertEqual((res_nd["count"], res_nd["rows"]), (0, []))

                    # 直接调用 export_inventory（不经 @route）须显式拦截无权限或仅本人
                    w_no = copy(base_w)
                    w_no.full = False
                    w_no.perms = {"stock.view"}
                    with self.assertRaises(Stop) as exc:
                        await inventory_flow.export_inventory(w_no, since=today_d, until=today_d, maker=s.account)
                    self.assertEqual(exc.exception.status, 403)
            finally:
                await conn.close()

        asyncio.run(check_internal_scopes())
        check(self, s.id)

    def test_product_current_image_and_real_workbook_contract(self):
        """商品/矩阵行实时返回当前 p.image；工作簿写明筛选、不含图链接、防公式注入、保前导零且多页与超限合规。"""
        from erp import inventory_flow
        from erp.main import app

        # 模块顶层不提前引入 sheets，且 OpenAPI 声明真实 XLSX 响应
        self.assertNotIn("sheets", vars(inventory_flow))
        op = app.openapi()["paths"]["/api/export/inventory"]["get"]
        content = op["responses"]["200"]["content"]
        self.assertEqual(list(content), [XLSX_MIME])
        self.assertEqual(next(iter(content.values()))["schema"]["format"], "binary")

        s = Shop("图片与导出核对")
        s.put("/settings", {"print_title": "恒通商贸抬头"})
        cat = s.post("/categories", {"name": "饮料"})["id"]
        v, c = s.party("supplier"), s.party("customer")
        maker1 = s.staff("admin", name="制单员小张")

        img1 = self.upload(s, PNG)
        img2 = self.upload(s, JPG)

        p_img = s.product("=SUM(1,2)可乐", code="00042", barcode="0069000012345", category=cat, brand="=BRAND", image=img1, buy_price="4")
        p_noimg = s.product("无图绿茶", code="00043", barcode="0069000054321", category=cat, brand="清茶", buy_price="3")
        p_other = s.product("未命中红茶", code="00044", barcode="0069000099999", category=cat, brand="清茶", image=img2, buy_price="5")

        s.doc("purchase", [(p_img, 10, 4), (p_noimg, 6, 3)], party=v, who=maker1, note="=重点%补货_1")
        s.doc("sale", [(p_img, 3, 10)], party=c, note="普通零售出库")
        s.doc("purchase", [(p_other, 5, 5)], party=v, note="其他单据")

        day = {"since": s.today, "until": s.today}
        filt = {"maker": maker1.account, "note": "=重点%补货_1"}

        # 1) 商品/矩阵行含当前 p.image，按来源行不含 image
        rp, rk, rm = self.assert_all_views_reconcile(s, **filt, **day)
        self.assertEqual({r["id"]: r["image"] for r in rp["rows"]}, {p_img: img1, p_noimg: None})
        self.assertEqual({r["id"]: r["image"] for r in rm["rows"]}, {p_img: img1, p_noimg: None})
        self.assertTrue(all("image" not in r for r in rk["rows"]))

        # 换图后立即可见新 p.image，删图后变为 None
        s.put(f"/products/{p_img}", {"name": "=SUM(1,2)可乐", "code": "00042", "barcode": "0069000012345", "category": cat, "brand": "=BRAND", "unit": "瓶", "image": img2})
        self.assertEqual({r["id"]: r["image"] for r in s.get("/reports/inventory", group="product", **filt, **day)["rows"]}[p_img], img2)
        self.assertEqual({r["id"]: r["image"] for r in s.get("/reports/inventory", group="matrix", **filt, **day)["rows"]}[p_img], img2)

        # 2) 实际工作簿检查（三视图 + 强制多页导出）：写明筛选、口径、无图链接、前导零与公式防注入
        with patch.object(inventory_flow, "EXPORT_PAGE_SIZE", 1):
            for grp, title in (("product", "商品收发汇总"), ("kind", "商品收发来源汇总"), ("matrix", "商品分来源收发汇总")):
                resp = self.export_raw(s, group=grp, **filt, **day)
                self.assertEqual(resp.headers["content-type"], XLSX_MIME)
                self.assertIn(f"filename*=UTF-8''{quote(title)}.xlsx", resp.headers["content-disposition"])
                _, ws, rows = read_book(resp.content)
                banner = rows[0][0]
                head = rows[1]
                self.assertIn("恒通商贸抬头", banner)
                self.assertIn("制单员小张", banner)
                self.assertIn("=重点%补货_1", banner)
                self.assertIn("完整结存", banner)
                # 工作簿不含图片列或任何文件链接
                self.assertNotIn("图片", head)
                self.assertNotIn("/files/", str(rows))
                self.assertNotIn("/api/files", str(rows))

                if grp in ("product", "matrix"):
                    # 2 个命中商品 + 1 行全期合计（多页导出不能只导第 1 页）
                    self.assertEqual(len(rows) - 2, 3)
                    idx = {h: i for i, h in enumerate(head)}
                    by_code = {r[idx["商品编号"]]: r for r in rows[2:-1]}
                    self.assertEqual(set(by_code), {"00042", "00043"})
                    self.assertEqual(by_code["00042"][idx["条码"]], "0069000012345")
                    self.assertEqual(dec_cell(by_code["00042"][idx["期末数量"]]), 7)
                    self.assertEqual(dec_cell(by_code["00042"][idx["期末金额"]]), 28)
                    self.assertEqual(dec_cell(by_code["00043"][idx["期末数量"]]), 6)
                    self.assertEqual(dec_cell(rows[-1][idx["期末数量"]]), 13)
                    self.assertEqual(dec_cell(rows[-1][idx["期末金额"]]), 46)
                    for text_val in ("00042", "0069000012345", "=SUM(1,2)可乐", "=BRAND"):
                        cell = next(c_ for row_ in ws.iter_rows(min_row=3) for c_ in row_ if c_.value == text_val)
                        self.assertEqual(cell.data_type, "s", text_val)
                else:
                    idx = {h: i for i, h in enumerate(head)}
                    kinds_in_sheet = {r[0] for r in rows[2:-1]}
                    self.assertEqual(kinds_in_sheet, {"进货单", "销售单"})
                    self.assertEqual(dec_cell(rows[-1][idx["净变动数"]]), 13)

        # 3) 超限必须拒绝，不可静默删行
        with patch.object(inventory_flow, "EXPORT_LIMIT", 1):
            self.refused(413, "最多导出 1 条", self.export_raw, s, group="product", **filt, **day)

        # 4) 删图后立即返回 None
        s.put(f"/products/{p_img}", {"name": "=SUM(1,2)可乐", "code": "00042", "barcode": "0069000012345", "category": cat, "brand": "=BRAND", "unit": "瓶", "image": None})
        self.assertIsNone(s.get("/reports/inventory", group="product", product=p_img, **day)["rows"][0]["image"])
        check(self, s.id)

    def test_cross_company_isolation_and_concurrent_filtered_export(self):
        """跨企业隔离：同名制单人/同备注并发导出不串数，传别家 ID 返回空且工作簿不泄露对方主体信息。"""
        a, b = Shop("甲贸易公司"), Shop("乙商贸公司")
        pa = a.product("甲可乐", code="00501", buy_price="4")
        pb = b.product("乙饼干", code="00501", buy_price="6")
        ma = a.staff("admin", name="甲专属制单员")
        mb = b.staff("admin", name="乙绝密制单员")

        a.doc("purchase", [(pa, 10, 4)], party=a.party("supplier"), who=ma, note="共享活动备注")
        b.doc("purchase", [(pb, 15, 6)], party=b.party("supplier"), who=mb, note="共享活动备注")
        day_a = {"since": a.today, "until": a.today}
        day_b = {"since": b.today, "until": b.today}

        # 1) 甲公司传乙公司制单人/仓库 ID（含 show_all=True）必须返回空，且工作簿绝不出现“乙绝密制单员”“乙商贸公司”“乙饼干”
        for leak in ({"maker": mb.account}, {"maker": b.account}, {"warehouse": b.wh, "note": "共享活动备注"}):
            for grp in ("product", "kind", "matrix"):
                res = a.get("/reports/inventory", group=grp, show_all=True, **leak, **day_a)
                self.assertEqual((res["count"], res["rows"]), (0, []), (grp, leak))
            _, _, xrows = read_book(self.export_raw(a, group="matrix", show_all=True, **leak, **day_a).content)
            self.assertEqual(len(xrows), 2, leak)
            txt = str(xrows)
            for forbidden in ("乙绝密制单员", "乙商贸公司", "乙饼干"):
                self.assertNotIn(forbidden, txt)

        # 2) 并发按备注导出互不串数
        with ThreadPoolExecutor(6) as pool:
            futs = [
                pool.submit(self.export_raw, who, group=grp, note="共享活动备注", **(day_a if who is a else day_b))
                for grp in ("product", "kind", "matrix")
                for who in (a, b)
            ]
            raws = [f.result().content for f in futs]

        for i, raw in enumerate(raws):
            _, _, xrows = read_book(raw)
            txt = str(xrows)
            if i % 2 == 0:
                self.assertIn("甲贸易公司", txt)
                self.assertNotIn("乙饼干", txt)
                self.assertNotIn("乙商贸公司", txt)
                self.assertNotIn("乙绝密制单员", txt)
            else:
                self.assertIn("乙商贸公司", txt)
                self.assertNotIn("甲可乐", txt)
                self.assertNotIn("甲贸易公司", txt)
                self.assertNotIn("甲专属制单员", txt)

        # 3) 同一员工兼职两家企业：切换企业后按制单人和备注仅查并导当前企业
        fin = a.staff("finance", name="甲财务")
        code = b.post("/members", {"phone": fin.phone, "name": "乙财务", "role": "finance"})["code"]
        fin.post("/join", {"company": b.id, "code": code, "password": "onlyme123"})
        fin = Client().login(fin.phone, "onlyme123")

        fin.post("/choose", {"company": a.id})
        _, _, fin_a = read_book(self.export_raw(fin, group="product", maker=ma.account, note="共享活动备注", **day_a).content)
        self.assertIn("甲可乐", str(fin_a))
        self.assertNotIn("乙饼干", str(fin_a))
        self.assertEqual(fin.get("/reports/inventory", maker=mb.account, show_all=True, **day_a)["count"], 0)

        fin.post("/choose", {"company": b.id})
        _, _, fin_b = read_book(self.export_raw(fin, group="product", maker=mb.account, note="共享活动备注", **day_b).content)
        self.assertIn("乙饼干", str(fin_b))
        self.assertNotIn("甲可乐", str(fin_b))
        self.assertEqual(fin.get("/reports/inventory", maker=ma.account, show_all=True, **day_b)["count"], 0)

        check(self, a.id)
        check(self, b.id)

    def test_maker_filter_follows_employee_scope(self):
        """只授权部分职员时，不能用名单外的制单人反查他开过哪些商品。"""
        s = Shop("职员范围找货")
        p = s.product("范围测试水", buy_price=2)
        maker = s.staff("manager")
        s.doc("stock_in", [(p, 6, 2)], who=maker, reason="other")
        day = {"since": s.today, "until": s.today}
        perms = ["report.view", "stock.view", "stock.edit"]
        seen = s.staff("finance", perms=perms, own_only=False, scopes={"employees": [maker.account]})
        hidden = s.staff("finance", perms=perms, own_only=False, scopes={"employees": [s.account]})
        self.assertEqual(seen.get("/reports/inventory", maker=maker.account, **day)["count"], 1)
        self.assertEqual(hidden.get("/reports/inventory", maker=maker.account, **day)["count"], 0)
        self.assertEqual(hidden.get("/stock/moves", account=maker.account, match_products="true", **day)["count"], 0)
        check(self, s.id)


if __name__ == "__main__":
    unittest.main()
