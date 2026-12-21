"""商品分来源收发汇总（group=matrix）、全量显示与分类品牌筛选、以及 /export/inventory 导出验收测试。"""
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

AMOUNT_KEYS = {"open_amount", "in_amount", "out_amount", "adjust_amount", "close_amount", "net_amount", "includes_fix"}
SECRET_KEYS = {"cost", "buy_price", "profit", "gross", "stock_value", "all_value", "last"} | AMOUNT_KEYS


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


class InventoryMatrixAndExport(unittest.TestCase):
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

    def assert_matrix_conserves(self, rep: dict, has_cost: bool = True):
        if not has_cost:
            self.assertFalse(all_keys(rep) & SECRET_KEYS, all_keys(rep) & SECRET_KEYS)
        self.assertEqual(D(rep["open_qty"]) + D(rep["in_qty"]) - D(rep["out_qty"]) + D(rep["adjust_qty"]), D(rep["close_qty"]))
        if has_cost:
            self.assertEqual(D(rep["open_amount"]) + D(rep["in_amount"]) - D(rep["out_amount"]) + D(rep["adjust_amount"]), D(rep["close_amount"]))
        for row in rep["rows"]:
            self.assertEqual(D(row["open_qty"]) + D(row["in_qty"]) - D(row["out_qty"]) + D(row["adjust_qty"]), D(row["close_qty"]), row)
            self.assertEqual(sum((D(s["in_qty"]) for s in row["sources"]), D(0)), D(row["in_qty"]), row)
            self.assertEqual(sum((D(s["out_qty"]) for s in row["sources"]), D(0)), D(row["out_qty"]), row)
            self.assertEqual(sum((D(s["adjust_qty"]) for s in row["sources"]), D(0)), D(row["adjust_qty"]), row)
            self.assertEqual(sum((D(s["net_qty"]) for s in row["sources"]), D(0)), D(row["close_qty"]) - D(row["open_qty"]), row)
            for s in row["sources"]:
                self.assertEqual(D(s["in_qty"]) - D(s["out_qty"]) + D(s["adjust_qty"]), D(s["net_qty"]), s)
            if has_cost:
                self.assertEqual(D(row["open_amount"]) + D(row["in_amount"]) - D(row["out_amount"]) + D(row["adjust_amount"]), D(row["close_amount"]), row)
                self.assertEqual(sum((D(s["in_amount"]) for s in row["sources"]), D(0)), D(row["in_amount"]), row)
                self.assertEqual(sum((D(s["out_amount"]) for s in row["sources"]), D(0)), D(row["out_amount"]), row)
                self.assertEqual(sum((D(s["adjust_amount"]) for s in row["sources"]), D(0)), D(row["adjust_amount"]), row)
                self.assertEqual(sum((D(s["net_amount"]) for s in row["sources"]), D(0)), D(row["close_amount"]) - D(row["open_amount"]), row)
                for s in row["sources"]:
                    self.assertEqual(D(s["in_amount"]) - D(s["out_amount"]) + D(s["adjust_amount"]), D(s["net_amount"]), s)

    def test_download_contract(self):
        """OpenAPI 声明 /api/export/inventory 为真实 Excel 二进制响应。"""
        from erp.main import app

        operation = app.openapi()["paths"]["/api/export/inventory"]["get"]
        content = operation["responses"]["200"]["content"]
        self.assertEqual(list(content), ["application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"])
        self.assertEqual(next(iter(content.values()))["schema"]["format"], "binary")

    def test_matrix_all_sources_conservation_and_drilldown(self):
        """覆盖期初、进货、进退、批发销售、销退、零售收银、零售退货、积分兑换、其他出入、双向调拨、盘盈盘亏抵消和企业尾差。"""
        s = Shop("矩阵全业务")
        s.put("/settings", {"points_rate": "1", "allow_negative": True})
        wh2 = s.warehouse("分仓")
        cat_drink = s.post("/categories", {"name": "饮品"})["id"]
        cat_snack = s.post("/categories", {"name": "零食"})["id"]
        c = s.party("customer", "王记超市")
        v = s.party("supplier", "总代理")
        day1 = (dt.date.fromisoformat(s.today) - dt.timedelta(days=2)).isoformat()
        day2 = s.today

        p1 = s.product("矿泉水", code="00007", barcode="0690001234567", category=cat_drink, brand="清泉", buy_price="4", retail_price="10")
        p2 = s.product("苏打水", code="00008", barcode="0690001234568", category=cat_drink, brand="气泡", buy_price="5", retail_price="12")
        p3 = s.product("=1+1", code="00009", barcode="0690001234569", category=cat_snack, brand="=SUM(A1)", buy_price="3", retail_price="9")

        # 期初（day1）：p1 10@5=50；p2 10@5=50
        s.doc("stock_in", [(p1, 10, 5)], reason="opening", date=day1)
        s.doc("purchase", [(p2, 10, 5)], party=v, date=day1)

        # 本期（day2）：
        # p1：进货、批发销售、销退、零售收银、零售退货、积分兑换、其他入、其他出、双向调拨、盘盈 +2
        s.doc("purchase", [(p1, 10, 7)], party=v, date=day2)
        wsale = s.doc("sale", [(p1, 4, 12)], party=c, date=day2)
        s.doc("sale_return", [{"product": p1, "qty": "1", "price": "12", "src_line": 1}], party=c, src=wsale, date=day2)
        rt = s.post("/retail/checkout", dict(key=uuid.uuid4().hex, type="sale", party=c, warehouse=s.wh,
                    lines=[dict(product=p1, qty=3, price=10)], paid=30))
        s.post("/retail/return", dict(key=uuid.uuid4().hex, src=rt["id"], lines=[dict(src_line=1, qty=1)]))
        s.post("/exchanges", dict(key=uuid.uuid4().hex, party=c, warehouse=s.wh, approve=True,
               lines=[dict(product=p1, qty=1, unit_points=5)]))
        s.doc("stock_in", [(p1, 2, 0)], reason="gift", date=day2)
        s.doc("stock_out", [(p1, 1)], reason="loss", date=day2)
        # 双向调拨：主仓 -> 分仓 4，再 分仓 -> 主仓 1
        s.doc("transfer", [(p1, 4)], warehouse=s.wh, to_warehouse=wh2, date=day2)
        s.doc("transfer", [(p1, 1)], warehouse=wh2, to_warehouse=s.wh, date=day2)
        # 主仓此时 10+10-4+1-3+1-1+2-1-4+1 = 12，盘点成 14 -> 盘盈 +2
        s.doc("count", [(p1, 14)], warehouse=s.wh, date=day2)
        # 草稿不计入
        s.doc("sale", [(p1, 5, 12)], party=c, date=day2, approve=False)

        # p2：高价进退 9@8=72 触发企业尾差 fix=+27；再盘亏 -2（与 p1 盘盈 +2 全局数量抵消为 0！）
        # 先补 2 件到主仓再盘成 1 件，使得盘亏恰好 -2
        s.doc("purchase_return", [(p2, 9, 8)], party=v, date=day2)
        s.doc("purchase", [(p2, 2, 5)], party=v, date=day2)
        s.doc("count", [(p2, 1)], warehouse=s.wh, date=day2)

        # p3：本期负库存零售销售 2，再补货 5@4，产生零售单关联或补货关联的 fix，同时含本期期初入库
        s.doc("stock_in", [(p3, 1, 3)], reason="opening", date=day2)
        s.post("/retail/checkout", dict(key=uuid.uuid4().hex, type="sale", party=c, warehouse=s.wh,
               lines=[dict(product=p3, qty=3, price=9)], paid=27))
        s.doc("purchase", [(p3, 5, 4)], party=v, date=day2)

        rep_m = s.get("/reports/inventory", since=day2, until=day2, group="matrix")
        rep_p = s.get("/reports/inventory", since=day2, until=day2, group="product")
        rep_k = s.get("/reports/inventory", since=day2, until=day2, group="kind")

        self.assertEqual(rep_m["group"], "matrix")
        self.assertTrue(rep_m["includes_fix"])
        self.assert_matrix_conserves(rep_m, has_cost=True)

        # 与原按商品/按来源汇总完全一致
        self.assertEqual(rep_m["count"], rep_p["count"])
        self.assertEqual([r["id"] for r in rep_m["rows"]], [r["id"] for r in rep_p["rows"]])
        for f in ("open_qty", "in_qty", "out_qty", "adjust_qty", "close_qty", "open_amount", "in_amount", "out_amount", "adjust_amount", "close_amount"):
            self.assertEqual(D(rep_m[f]), D(rep_p[f]), f)
            self.assertEqual(D(rep_m[f]), D(rep_k[f]), f)

        # 按商品分页：size=2 拆成 2 + 1，全量来源 sources 与汇总跨页稳定
        mp1 = s.get("/reports/inventory", since=day2, until=day2, group="matrix", page=1, size=2)
        mp2 = s.get("/reports/inventory", since=day2, until=day2, group="matrix", page=2, size=2)
        self.assertEqual((len(mp1["rows"]), len(mp2["rows"]), mp1["count"]), (2, 1, 3))
        self.assertEqual([r["id"] for r in mp1["rows"] + mp2["rows"]], [r["id"] for r in rep_m["rows"]])
        self.assertEqual(mp1["sources"], mp2["sources"])

        # 盘盈 +2（p1）与盘亏 -2（p2）全局数量抵消为 0，但 count 仍在全局 sources 中保留！
        global_src = {x["kind"]: x for x in rep_m["sources"]}
        self.assertIn("count", global_src)
        self.assertEqual(D(global_src["count"]["adjust_qty"]), 0)
        self.assertTrue(global_src["count"]["has_adjust"])

        # 核对 p1 全部业务来源及双向调拨（主仓->分仓 4 + 分仓->主仓 1 => 全仓入 5 出 5）
        by_p = {r["id"]: r for r in rep_m["rows"]}
        p1_src = {x["kind"]: x for x in by_p[p1]["sources"]}
        self.assertEqual(
            set(p1_src),
            {"purchase", "sale", "sale_return", "retail", "retail_return", "exchange", "stock_in", "stock_out", "transfer", "count"},
        )
        self.assertEqual((D(p1_src["transfer"]["in_qty"]), D(p1_src["transfer"]["out_qty"]), D(p1_src["transfer"]["net_qty"])), (5, 5, 0))
        self.assertEqual(D(p1_src["count"]["adjust_qty"]), 2)
        self.assertEqual((D(by_p[p1]["close_qty"]), D(by_p[p1]["close_amount"])), s.stock(p1)[:2])

        # 核对 p2 含企业尾差 fix=+27 与盘亏 -2
        p2_src = {x["kind"]: x for x in by_p[p2]["sources"]}
        self.assertEqual(set(p2_src), {"purchase", "purchase_return", "count", "fix"})
        self.assertEqual((D(p2_src["fix"]["adjust_qty"]), D(p2_src["fix"]["adjust_amount"])), (0, 27))
        self.assertEqual(D(p2_src["count"]["adjust_qty"]), -2)
        self.assertEqual((D(by_p[p2]["close_qty"]), D(by_p[p2]["close_amount"])), s.stock(p2)[:2])

        # 核对 p3 本期期初入库、零售、进货、尾差（fix 不被零售吞掉）
        p3_src = {x["kind"]: x for x in by_p[p3]["sources"]}
        self.assertEqual(set(p3_src), {"opening", "retail", "purchase", "fix"})
        self.assertEqual(D(p3_src["retail"]["adjust_amount"]), 0)
        self.assertNotEqual(D(p3_src["fix"]["adjust_amount"]), 0)
        self.assertEqual((D(by_p[p3]["close_qty"]), D(by_p[p3]["close_amount"])), s.stock(p3)[:2])

        # 单仓口径核对双向调拨：主仓调入 1 调出 4（净 -3）；分仓调入 4 调出 1（净 +3），均不含 fix
        m_wh1 = s.get("/reports/inventory", since=day2, until=day2, warehouse=s.wh, group="matrix")
        m_wh2 = s.get("/reports/inventory", since=day2, until=day2, warehouse=wh2, group="matrix")
        self.assertFalse(m_wh1["includes_fix"])
        self.assertFalse(m_wh2["includes_fix"])
        self.assert_matrix_conserves(m_wh1, has_cost=True)
        self.assert_matrix_conserves(m_wh2, has_cost=True)
        wh1_tr = next(x for x in {r["id"]: r for r in m_wh1["rows"]}[p1]["sources"] if x["kind"] == "transfer")
        wh2_tr = next(x for x in {r["id"]: r for r in m_wh2["rows"]}[p1]["sources"] if x["kind"] == "transfer")
        self.assertEqual((D(wh1_tr["in_qty"]), D(wh1_tr["out_qty"]), D(wh1_tr["net_qty"])), (1, 4, -3))
        self.assertEqual((D(wh2_tr["in_qty"]), D(wh2_tr["out_qty"]), D(wh2_tr["net_qty"])), (4, 1, 3))
        self.assertNotIn("fix", {x["kind"] for x in m_wh1["sources"]})

        # 联查原流水核对：按 (product, source, since, until) 查 /stock/moves 与矩阵每格净变动一致
        for src in by_p[p1]["sources"]:
            moves = s.get("/stock/moves", product=p1, source=src["kind"], since=day2, until=day2, size=50)["rows"]
            self.assertTrue(moves, src)
            self.assertEqual(sum((D(m["qty"]) for m in moves), D(0)), D(src["net_qty"]), src)
            self.assertEqual(sum((D(m["cost"]) for m in moves), D(0)), D(src["net_amount"]), src)

        check(self, s.id)

    def test_matrix_assemble_disassemble_and_reversals(self):
        """覆盖组装、拆卸的入出方向与反审核冲回，以及各类单据冲回归零不出现。"""
        s = Shop("组装拆卸与冲回")
        wh2 = s.warehouse("二仓")
        kit = s.product("礼盒套装", code="KIT01", buy_price="20")
        part = s.product("单瓶装", code="PRT01", buy_price="10")
        v = s.party("supplier")
        day1 = (dt.date.fromisoformat(s.today) - dt.timedelta(days=1)).isoformat()
        day2 = s.today

        # 期初组件 10@10 = 100
        s.doc("stock_in", [(part, 10, 10)], reason="opening", date=day1)

        # 做一笔进货和调拨后立即反审核，应彻底归零不出现在矩阵或 Excel 中
        buy_rev = s.doc("purchase", [(part, 5, 10)], party=v, date=day2)
        tr_rev = s.doc("transfer", [(part, 2)], warehouse=s.wh, to_warehouse=wh2, date=day2)
        s.act(tr_rev, "unapprove")
        s.act(buy_rev, "unapprove")

        # 写入合成组装与拆卸真实 stock_move（含一笔被反审核冲回的组装单），并同步更新 stock/product_cost
        import asyncpg

        async def seed_assemble_disassemble():
            conn = await asyncpg.connect(DB.url("postgres", "biz0"))
            try:
                async with conn.transaction():
                    d_asm = await conn.fetchval(
                        "INSERT INTO doc(company, type, no, key, date, status, warehouse, maker) VALUES ($1, 'assemble', 'ZZ001', $2, $3, 'done', $4, $5) RETURNING id",
                        s.id, uuid.uuid4().hex, dt.date.fromisoformat(day2), s.wh, s.account,
                    )
                    d_asm_undo = await conn.fetchval(
                        "INSERT INTO doc(company, type, no, key, date, status, warehouse, maker) VALUES ($1, 'assemble', 'ZZ002', $2, $3, 'draft', $4, $5) RETURNING id",
                        s.id, uuid.uuid4().hex, dt.date.fromisoformat(day2), s.wh, s.account,
                    )
                    d_dis = await conn.fetchval(
                        "INSERT INTO doc(company, type, no, key, date, status, warehouse, maker) VALUES ($1, 'disassemble', 'CX001', $2, $3, 'done', $4, $5) RETURNING id",
                        s.id, uuid.uuid4().hex, dt.date.fromisoformat(day2), s.wh, s.account,
                    )
                    # 组装 ZZ001：消耗 part 4 (-40)，产出 kit 2 (+40)
                    # 组装 ZZ002（审核后反审核）：消耗 part 2 (-20) 再 undo (+20)，产出 kit 1 (+20) 再 undo (-20)
                    # 拆卸 CX001：消耗 kit 1 (-20)，产出 part 2 (+20)
                    moves = [
                        (s.id, dt.date.fromisoformat(day2), "assemble", part, s.wh, D("-4"), D("-40"), D("6"), d_asm, False),
                        (s.id, dt.date.fromisoformat(day2), "assemble", kit, s.wh, D("2"), D("40"), D("2"), d_asm, False),
                        (s.id, dt.date.fromisoformat(day2), "assemble", part, s.wh, D("-2"), D("-20"), D("4"), d_asm_undo, False),
                        (s.id, dt.date.fromisoformat(day2), "assemble", kit, s.wh, D("1"), D("20"), D("3"), d_asm_undo, False),
                        (s.id, dt.date.fromisoformat(day2), "assemble", part, s.wh, D("2"), D("20"), D("6"), d_asm_undo, True),
                        (s.id, dt.date.fromisoformat(day2), "assemble", kit, s.wh, D("-1"), D("-20"), D("2"), d_asm_undo, True),
                        (s.id, dt.date.fromisoformat(day2), "disassemble", kit, s.wh, D("-1"), D("-20"), D("1"), d_dis, False),
                        (s.id, dt.date.fromisoformat(day2), "disassemble", part, s.wh, D("2"), D("20"), D("8"), d_dis, False),
                    ]
                    await conn.executemany(
                        "INSERT INTO stock_move(company, date, kind, product, warehouse, qty, cost, after, doc, undo) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10)",
                        moves,
                    )
                    await conn.execute("INSERT INTO stock(company, warehouse, product, qty) VALUES ($1,$2,$3,$4) ON CONFLICT (company, warehouse, product) DO UPDATE SET qty=$4", s.id, s.wh, kit, D("1"))
                    await conn.execute("UPDATE stock SET qty=$4 WHERE company=$1 AND warehouse=$2 AND product=$3", s.id, s.wh, part, D("8"))
                    await conn.execute("UPDATE product_cost SET qty=$3, value=$4 WHERE company=$1 AND product=$2", s.id, kit, D("1"), D("20"))
                    await conn.execute("UPDATE product_cost SET qty=$3, value=$4 WHERE company=$1 AND product=$2", s.id, part, D("8"), D("80"))
            finally:
                await conn.close()

        asyncio.run(seed_assemble_disassemble())

        rep_m = s.get("/reports/inventory", since=day2, until=day2, group="matrix")
        self.assert_matrix_conserves(rep_m, has_cost=True)
        self.assertEqual([x["kind"] for x in rep_m["sources"]], ["assemble", "disassemble"])

        by_p = {r["id"]: r for r in rep_m["rows"]}
        # kit：组装入 2/40，拆卸出 1/20，期末 1/20（被反审核的组装 ZZ002 冲回原方向，不计成出库！）
        kit_s = {x["kind"]: x for x in by_p[kit]["sources"]}
        self.assertEqual((D(kit_s["assemble"]["in_qty"]), D(kit_s["assemble"]["out_qty"]), D(kit_s["assemble"]["in_amount"])), (2, 0, 40))
        self.assertEqual((D(kit_s["disassemble"]["in_qty"]), D(kit_s["disassemble"]["out_qty"]), D(kit_s["disassemble"]["out_amount"])), (0, 1, 20))
        self.assertEqual((D(by_p[kit]["close_qty"]), D(by_p[kit]["close_amount"])), (1, 20))

        # part：期初 10/100，组装出 4/40，拆卸入 2/20，期末 8/80（被反审核的进货/调拨/组装均归零！）
        part_s = {x["kind"]: x for x in by_p[part]["sources"]}
        self.assertEqual(set(part_s), {"assemble", "disassemble"})
        self.assertEqual((D(part_s["assemble"]["in_qty"]), D(part_s["assemble"]["out_qty"]), D(part_s["assemble"]["out_amount"])), (0, 4, 40))
        self.assertEqual((D(part_s["disassemble"]["in_qty"]), D(part_s["disassemble"]["out_qty"]), D(part_s["disassemble"]["in_amount"])), (2, 0, 20))
        self.assertEqual((D(by_p[part]["close_qty"]), D(by_p[part]["close_amount"])), (8, 80))

        # 导出矩阵 Excel：仅出现组装和拆卸列，不出现被冲回的进货和调拨列
        raw = self.export_raw(s, since=day2, until=day2, group="matrix").content
        _, _, rows = read_book(raw)
        head = rows[1]
        self.assertIn("组装单-入库数量", head)
        self.assertIn("组装单-出库数量", head)
        self.assertIn("拆卸单-入库数量", head)
        self.assertIn("拆卸单-出库数量", head)
        self.assertNotIn("进货单-入库数量", head)
        self.assertNotIn("调拨单-入库数量", head)
        check(self, s.id)

    def test_show_all_and_category_brand_filters_and_scope(self):
        """W056：全量显示含零库存无发生在用商品，不含停用无发生商品，且不能突破分类、品牌、关键词与仓库边界。"""
        s = Shop("全量与筛选")
        other = Shop("别家公司")
        wh2 = s.warehouse("分仓")
        cat_a = s.post("/categories", {"name": "饮料"})["id"]
        cat_b = s.post("/categories", {"name": "粮油"})["id"]
        other_cat = other.post("/categories", {"name": "别家分类"})["id"]
        other.product("别家商品", category=other_cat, brand="别家品牌")
        v, c = s.party("supplier"), s.party("customer")
        day1 = (dt.date.fromisoformat(s.today) - dt.timedelta(days=2)).isoformat()
        day2 = s.today

        p_moved = s.product("可乐", code="A01", category=cat_a, brand="百事")
        p_zero_active = s.product("零库存新品", code="A02", category=cat_a, brand="百事")
        p_zero_other_brand = s.product("另一品牌零库存", code="A03", category=cat_a, brand="可口")
        p_zero_other_cat = s.product("粮油零库存", code="B01", category=cat_b, brand="金龙鱼")
        p_zero_inactive = s.product("已停用无发生", code="A04", category=cat_a, brand="百事", active=False)
        p_hist_inactive = s.product("本期后停用", code="A05", category=cat_a, brand="百事")
        p_wh1_only = s.product("仅主仓有货", code="A06", category=cat_a, brand="百事")

        # p_moved 在分仓有进货；p_wh1_only 仅主仓有进货；p_hist_inactive 本期进 2 卖 2 后停用
        s.doc("purchase", [(p_moved, 5, 3)], party=v, warehouse=wh2, date=day2)
        s.doc("purchase", [(p_wh1_only, 6, 4)], party=v, warehouse=s.wh, date=day2)
        s.doc("purchase", [(p_hist_inactive, 2, 5)], party=v, warehouse=wh2, date=day2)
        s.doc("sale", [(p_hist_inactive, 2, 8)], party=c, warehouse=wh2, date=day2)
        s.put(f"/products/{p_hist_inactive}", {"name": "本期后停用", "code": "A05", "category": cat_a, "brand": "百事", "unit": "瓶", "active": False})

        # 历史清零（day1 进 3 卖 3），day2 无发生但在用
        p_cleared = s.product("历史清零在用", code="A07", category=cat_a, brand="百事")
        s.doc("purchase", [(p_cleared, 3, 2)], party=v, warehouse=s.wh, date=day1)
        s.doc("sale", [(p_cleared, 3, 4)], party=c, warehouse=s.wh, date=day1)

        # 默认 show_all=False：仅含本期有发生或期初非零的商品
        for grp in ("product", "matrix"):
            off = s.get("/reports/inventory", since=day2, until=day2, group=grp)
            self.assertEqual({r["id"] for r in off["rows"]}, {p_moved, p_wh1_only, p_hist_inactive})
            self.assertEqual(off["brands"], ["可口", "百事", "金龙鱼"])
            self.assertNotIn("别家品牌", off["brands"])

            # show_all=True：补入全部零库存无发生在用商品，但不含停用无发生 p_zero_inactive
            on = s.get("/reports/inventory", since=day2, until=day2, group=grp, show_all=True)
            self.assertEqual(
                {r["id"] for r in on["rows"]},
                {p_moved, p_wh1_only, p_hist_inactive, p_zero_active, p_zero_other_brand, p_zero_other_cat, p_cleared},
            )
            self.assertNotIn(p_zero_inactive, {r["id"] for r in on["rows"]})
            # 顶部汇总数字不受零库存商品影响
            self.assertEqual((D(on["close_qty"]), D(on["close_amount"])), (D(off["close_qty"]), D(off["close_amount"])))
            zero_row = next(r for r in on["rows"] if r["id"] == p_zero_active)
            self.assertEqual([D(zero_row[k]) for k in ("open_qty", "in_qty", "out_qty", "adjust_qty", "close_qty")], [0, 0, 0, 0, 0])
            if grp == "matrix":
                self.assertEqual(zero_row["sources"], [])
                self.assert_matrix_conserves(on, has_cost=True)

            # 分类 + 品牌筛选在 show_all=True 时不得扩大范围
            by_cat_brand = s.get("/reports/inventory", since=day2, until=day2, group=grp, category=cat_a, brand="百事", show_all=True)
            self.assertEqual({r["id"] for r in by_cat_brand["rows"]}, {p_moved, p_wh1_only, p_hist_inactive, p_zero_active, p_cleared})
            by_other_cat = s.get("/reports/inventory", since=day2, until=day2, group=grp, category=cat_b, show_all=True)
            self.assertEqual({r["id"] for r in by_other_cat["rows"]}, {p_zero_other_cat})
            by_brand_only = s.get("/reports/inventory", since=day2, until=day2, group=grp, brand="可口", show_all=True)
            self.assertEqual({r["id"] for r in by_brand_only["rows"]}, {p_zero_other_brand})

        # 按来源视图也支持分类和品牌筛选
        kind_filtered = s.get("/reports/inventory", since=day2, until=day2, group="kind", category=cat_a, brand="百事")
        self.assertEqual(D(kind_filtered["in_qty"]), 13)  # 5 + 6 + 2
        self.assertEqual(D(kind_filtered["out_qty"]), 2)
        kind_empty = s.get("/reports/inventory", since=day2, until=day2, group="kind", category=cat_b)
        self.assertEqual((kind_empty["count"], D(kind_empty["in_qty"])), (0, 0))

        # 限仓用户开启 show_all=True：只看到分仓数字（p_wh1_only 显示为 0，不泄漏主仓数据）；传越权仓库或别家仓库返回空
        fin_wh2 = s.staff("finance", warehouses=[wh2])
        wh2_all = fin_wh2.get("/reports/inventory", since=day2, until=day2, group="matrix", category=cat_a, brand="百事", show_all=True)
        self.assert_matrix_conserves(wh2_all, has_cost=True)
        wh1_only_row = next(r for r in wh2_all["rows"] if r["id"] == p_wh1_only)
        self.assertEqual([D(wh1_only_row[k]) for k in ("open_qty", "in_qty", "out_qty", "close_qty", "close_amount")], [0, 0, 0, 0, 0])
        self.assertEqual(wh1_only_row["sources"], [])
        self.assertEqual(D(wh2_all["close_qty"]), 5)  # 仅 p_moved 在分仓的 5 件

        # 越权单仓或别家仓库 + show_all=True 必须返回空，不能列出在用商品
        for bad_wh in (s.wh, other.wh):
            blocked = fin_wh2.get("/reports/inventory", since=day2, until=day2, warehouse=bad_wh, group="matrix", show_all=True)
            self.assertEqual((blocked["count"], blocked["rows"], D(blocked["close_qty"])), (0, [], 0))
        cross_wh = s.get("/reports/inventory", since=day2, until=day2, warehouse=other.wh, group="product", show_all=True)
        self.assertEqual((cross_wh["count"], cross_wh["rows"]), (0, []))
        cross_cat = s.get("/reports/inventory", since=day2, until=day2, category=other_cat, group="product", show_all=True)
        self.assertEqual((cross_cat["count"], cross_cat["rows"]), (0, []))

        # stock_warehouses=[] + show_all=True 也必须返回空
        import asyncpg
        from erp import db as erp_db
        from erp import inventory_flow

        async def check_empty_stock_whs():
            conn = await asyncpg.connect(DB.url("erp_app", "biz0"))
            try:
                await erp_db._prepare(conn)
                async with conn.transaction():
                    me = await conn.fetchrow("SELECT * FROM enter($1, $2)", s.id, s.account)
                    real_w = erp_db.Work(conn, s.id, s.account, dict(me) | {"seats": 5, "expires": dt.date(2099, 1, 1)})
                    w_empty = copy(real_w)
                    w_empty.stock_warehouses = []
                    res = await inventory_flow.inventory(
                        w_empty, since=dt.date.fromisoformat(day2), until=dt.date.fromisoformat(day2), group="matrix", show_all=True
                    )
                    self.assertEqual((res["count"], res["rows"], res["sources"], D(res["close_qty"])), (0, [], [], 0))
            finally:
                await conn.close()

        asyncio.run(check_empty_stock_whs())
        check(self, s.id)
        check(self, other.id)

    def test_export_inventory_all_three_views_and_workbook_cells(self):
        """核对 /export/inventory 按商品/按来源/按商品分来源真实 Excel：分列、期末守恒、前导零、等号防注入、全量与空期间。"""
        s = Shop("导出核算公司")
        s.put("/settings", {"print_title": "导出核算抬头"})
        wh2 = s.warehouse("分仓")
        cat = s.post("/categories", {"name": "饮料"})["id"]
        v, c = s.party("supplier"), s.party("customer")
        day1 = (dt.date.fromisoformat(s.today) - dt.timedelta(days=1)).isoformat()
        day2 = s.today

        p1 = s.product("=1+1可乐", code="00012", barcode="0690123400001", category=cat, brand="=BRAND", buy_price="4")
        p2 = s.product("矿泉水", code="00013", barcode="0690123400002", category=cat, brand="农夫", buy_price="5")
        p3 = s.product("零库存待销", code="00014", barcode="0690123400003", category=cat, brand="农夫", buy_price="3")

        s.doc("stock_in", [(p1, 10, 5)], reason="opening", date=day1)
        s.doc("purchase", [(p1, 6, 5)], party=v, date=day2)
        s.doc("sale", [(p1, 4, 12)], party=c, date=day2)
        s.doc("transfer", [(p1, 3)], warehouse=s.wh, to_warehouse=wh2, date=day2)
        s.doc("transfer", [(p1, 1)], warehouse=wh2, to_warehouse=s.wh, date=day2)
        s.doc("count", [(p1, 11)], warehouse=s.wh, date=day2)  # 主仓 10+6-4-3+1=10 -> 盘盈 +1

        # p2 高价进货退货产生 fix=+27
        s.doc("purchase", [(p2, 10, 5)], party=v, date=day1)
        s.doc("purchase_return", [(p2, 9, 8)], party=v, date=day2)

        # 1) 按商品导出（show_all=True，应含 p3）
        rep_p = s.get("/reports/inventory", since=day2, until=day2, group="product", show_all=True)
        resp_p = self.export_raw(s, since=day2, until=day2, group="product", show_all=True)
        self.assertEqual(resp_p.headers["content-type"], "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        self.assertIn(f"filename*=UTF-8''{quote('商品收发汇总')}.xlsx", resp_p.headers["content-disposition"])
        _, ws_p, rows_p = read_book(resp_p.content)
        self.assertIn("导出核算抬头", rows_p[0][0])
        self.assertIn(f"{day2} 至 {day2}", rows_p[0][0])
        head_p = rows_p[1]
        self.assertEqual(
            head_p,
            ["商品编号", "商品名称", "规格", "分类", "品牌", "单位", "条码",
             "期初数量", "期初金额", "入库数量", "入库金额", "出库数量", "出库金额", "调整数量", "调整金额", "期末数量", "期末金额"],
        )
        # 3 个商品 + 1 行全期合计
        self.assertEqual(len(rows_p) - 2, 4)
        idx_p = {h: i for i, h in enumerate(head_p)}
        data_p = {r[idx_p["商品编号"]]: r for r in rows_p[2:-1]}
        self.assertEqual(set(data_p), {"00012", "00013", "00014"})
        self.assertEqual(data_p["00012"][idx_p["条码"]], "0690123400001")
        self.assertEqual(data_p["00012"][idx_p["商品名称"]], "=1+1可乐")
        self.assertEqual(data_p["00012"][idx_p["品牌"]], "=BRAND")
        # 编号、条码、等号开头字符串均以文字写入
        for target in ("00012", "0690123400001", "=1+1可乐", "=BRAND"):
            cell = next(cell for r in ws_p.iter_rows() for cell in r if cell.value == target)
            self.assertEqual(cell.data_type, "s", target)
        # 全期合计行核对
        foot_p = rows_p[-1]
        self.assertEqual(foot_p[0], "全期合计")
        self.assertEqual(dec_cell(foot_p[idx_p["期末数量"]]), D(rep_p["close_qty"]))
        self.assertEqual(dec_cell(foot_p[idx_p["期末金额"]]), D(rep_p["close_amount"]))
        # p3 零库存全为数值 0
        for col in ("期初数量", "入库数量", "出库数量", "调整数量", "期末数量", "期末金额"):
            self.assertEqual(dec_cell(data_p["00014"][idx_p[col]]), 0)

        # 2) 按来源导出
        rep_k = s.get("/reports/inventory", since=day2, until=day2, group="kind")
        resp_k = self.export_raw(s, since=day2, until=day2, group="kind")
        self.assertIn(f"filename*=UTF-8''{quote('商品收发来源汇总')}.xlsx", resp_k.headers["content-disposition"])
        _, _, rows_k = read_book(resp_k.content)
        head_k = rows_k[1]
        self.assertEqual(head_k, ["业务来源", "单数", "入库数量", "入库金额", "出库数量", "出库金额", "调整数量", "调整金额", "净变动数", "净变动额"])
        self.assertEqual(len(rows_k) - 2, rep_k["count"] + 1)
        idx_k = {h: i for i, h in enumerate(head_k)}
        by_src_k = {r[0]: r for r in rows_k[2:-1]}
        self.assertEqual((dec_cell(by_src_k["调拨单"][idx_k["入库数量"]]), dec_cell(by_src_k["调拨单"][idx_k["出库数量"]])), (4, 4))
        self.assertEqual(dec_cell(by_src_k["成本尾差"][idx_k["调整金额"]]), 27)
        self.assertEqual(dec_cell(rows_k[-1][idx_k["净变动数"]]), D(rep_k["close_qty"]) - D(rep_k["open_qty"]))
        self.assertEqual(dec_cell(rows_k[-1][idx_k["净变动额"]]), D(rep_k["close_amount"]) - D(rep_k["open_amount"]))

        # 3) 按商品分来源（矩阵）导出：各来源分列，核对横向守恒与纵向守恒
        rep_m = s.get("/reports/inventory", since=day2, until=day2, group="matrix", show_all=True)
        resp_m = self.export_raw(s, since=day2, until=day2, group="matrix", show_all=True)
        self.assertIn(f"filename*=UTF-8''{quote('商品分来源收发汇总')}.xlsx", resp_m.headers["content-disposition"])
        _, ws_m, rows_m = read_book(resp_m.content)
        head_m = rows_m[1]
        idx_m = {h: i for i, h in enumerate(head_m)}
        for must_col in (
            "商品编号", "商品名称", "条码", "期初数量", "期初金额",
            "进货单-入库数量", "进货单-入库金额",
            "销售单-出库数量", "销售单-出库金额",
            "进货退货单-出库数量", "进货退货单-出库金额",
            "调拨单-入库数量", "调拨单-入库金额", "调拨单-出库数量", "调拨单-出库金额",
            "盘点单-调整数量", "盘点单-调整金额",
            "成本尾差-调整数量", "成本尾差-调整金额",
            "入库合计数量", "入库合计金额", "出库合计数量", "出库合计金额",
            "调整合计数量", "调整合计金额", "期末数量", "期末金额",
        ):
            self.assertIn(must_col, idx_m, head_m)
        # 未发生的来源不出现列
        self.assertNotIn("零售收银-出库数量", idx_m)
        self.assertNotIn("积分兑换-出库数量", idx_m)

        in_qty_cols = [h for h in head_m if h.endswith("-入库数量")]
        out_qty_cols = [h for h in head_m if h.endswith("-出库数量")]
        adj_qty_cols = [h for h in head_m if h.endswith("-调整数量")]
        in_amt_cols = [h for h in head_m if h.endswith("-入库金额")]
        out_amt_cols = [h for h in head_m if h.endswith("-出库金额")]
        adj_amt_cols = [h for h in head_m if h.endswith("-调整金额")]

        # 逐行（含全期合计行）核对：各来源列合计 == 合计列，期初 + 入 - 出 + 调 == 期末
        for r in rows_m[2:]:
            self.assertEqual(sum((dec_cell(r[idx_m[h]]) for h in in_qty_cols), D(0)), dec_cell(r[idx_m["入库合计数量"]]), r)
            self.assertEqual(sum((dec_cell(r[idx_m[h]]) for h in out_qty_cols), D(0)), dec_cell(r[idx_m["出库合计数量"]]), r)
            self.assertEqual(sum((dec_cell(r[idx_m[h]]) for h in adj_qty_cols), D(0)), dec_cell(r[idx_m["调整合计数量"]]), r)
            self.assertEqual(
                dec_cell(r[idx_m["期初数量"]]) + dec_cell(r[idx_m["入库合计数量"]]) - dec_cell(r[idx_m["出库合计数量"]]) + dec_cell(r[idx_m["调整合计数量"]]),
                dec_cell(r[idx_m["期末数量"]]),
                r,
            )
            self.assertEqual(sum((dec_cell(r[idx_m[h]]) for h in in_amt_cols), D(0)), dec_cell(r[idx_m["入库合计金额"]]), r)
            self.assertEqual(sum((dec_cell(r[idx_m[h]]) for h in out_amt_cols), D(0)), dec_cell(r[idx_m["出库合计金额"]]), r)
            self.assertEqual(sum((dec_cell(r[idx_m[h]]) for h in adj_amt_cols), D(0)), dec_cell(r[idx_m["调整合计金额"]]), r)
            self.assertEqual(
                dec_cell(r[idx_m["期初金额"]]) + dec_cell(r[idx_m["入库合计金额"]]) - dec_cell(r[idx_m["出库合计金额"]]) + dec_cell(r[idx_m["调整合计金额"]]),
                dec_cell(r[idx_m["期末金额"]]),
                r,
            )

        # 纵向核对：所有数据行之和 == 全期合计行
        foot_m = rows_m[-1]
        self.assertEqual(foot_m[0], "全期合计")
        for col_i in range(7, len(head_m)):
            self.assertEqual(sum((dec_cell(r[col_i]) for r in rows_m[2:-1]), D(0)), dec_cell(foot_m[col_i]), head_m[col_i])
        self.assertEqual((dec_cell(foot_m[idx_m["期末数量"]]), dec_cell(foot_m[idx_m["期末金额"]])), (D(rep_m["close_qty"]), D(rep_m["close_amount"])))

        # 核对公式文本在矩阵 Excel 中仍为字符串
        cell_eq = next(cell for r in ws_m.iter_rows() for cell in r if cell.value == "=1+1可乐")
        self.assertEqual(cell_eq.data_type, "s")

        # 4) 按品牌筛选导出只含匹配品牌，且全量多页导出不能只导当前页（即使末页独有业务来源也应建列）
        resp_brand = self.export_raw(s, since=day2, until=day2, group="matrix", brand="农夫", show_all=True)
        _, _, rows_b = read_book(resp_brand.content)
        codes_b = [r[0] for r in rows_b[2:-1]]
        self.assertEqual(set(codes_b), {"00013", "00014"})

        # 多页导出验证：5 个商品、每页 2 条共 3 页，末页商品独有 stock_out 来源，导出须包含全部 5 行与该来源列
        p4 = s.product("第四品", code="00015", category=cat, brand="农夫", buy_price="2")
        p5 = s.product("第五品", code="00016", category=cat, brand="农夫", buy_price="2")
        s.doc("purchase", [(p4, 3, 2)], party=v, date=day2)
        s.doc("stock_in", [(p5, 2, 2)], reason="other", date=day1)
        s.doc("stock_out", [(p5, 1)], reason="loss", date=day2)
        from erp import inventory_flow
        with patch.object(inventory_flow, "EXPORT_PAGE_SIZE", 2):
            multi_resp = self.export_raw(s, since=day2, until=day2, group="matrix", show_all=True)
        _, _, multi_rows = read_book(multi_resp.content)
        multi_head = multi_rows[1]
        multi_idx = {h: i for i, h in enumerate(multi_head)}
        self.assertEqual(len(multi_rows) - 3, 5)  # 5 个商品数据行（不含说明、表头、全期合计）
        self.assertEqual({r[0] for r in multi_rows[2:-1]}, {"00012", "00013", "00014", "00015", "00016"})
        self.assertIn("其他出库单-出库数量", multi_idx)
        p5_row = next(r for r in multi_rows[2:-1] if r[0] == "00016")
        self.assertEqual(dec_cell(p5_row[multi_idx["其他出库单-出库数量"]]), 1)
        self.assertEqual(dec_cell(p5_row[multi_idx["期末数量"]]), 1)

        # 空期间导出：合法工作簿，仅说明行和表头行
        empty_resp = self.export_raw(s, since="2020-01-01", until="2020-01-31", group="matrix")
        _, _, rows_e = read_book(empty_resp.content)
        self.assertEqual(len(rows_e), 2)
        check(self, s.id)

    def test_export_and_matrix_permissions_no_cost_warehouse_cross_company_and_limit(self):
        """核对导出与矩阵的权限、禁成本彻底隐藏金额、限仓单向调拨、跨企业并发隔离与 20000 行超限拒绝。"""
        a, b = Shop("甲公司"), Shop("乙公司")
        wh2_a = a.warehouse("甲分仓")
        pa, ca, va = a.product("甲可乐", code="00101", brand="甲牌", buy_price="4"), a.party("customer"), a.party("supplier")
        pb, cb, vb = b.product("乙饼干", code="00201", brand="乙牌", buy_price="6"), b.party("customer"), b.party("supplier")
        day = {"since": a.today, "until": a.today}

        a.doc("purchase", [(pa, 10, 5)], party=va)
        a.doc("transfer", [(pa, 4)], warehouse=a.wh, to_warehouse=wh2_a)
        a.doc("purchase_return", [(pa, 5, 12)], party=va)  # 触发企业尾差 fix
        a.doc("sale", [(pa, 1, 10)], party=ca, warehouse=wh2_a)

        b.doc("purchase", [(pb, 20, 6)], party=vb)
        b.doc("sale", [(pb, 3, 12)], party=cb)

        # 拒绝路径：未登录、缺 report.view、缺 stock.view、仅本人、日期非法、停用
        self.refused(401, "请先登录", Client().get, "/export/inventory", **day)
        for role in ("keeper", "buyer"):
            who = a.staff(role)
            self.refused(403, "查看报表", self.export_raw, who, group="matrix", **day)
            a.put(f"/members/{who.account}", {"name": role, "role": role, "active": False})

        no_stock = a.staff("sales", perms=["report.view", "sale.view"], see_cost=True, own_only=False)
        self.refused(403, "查看库存", self.export_raw, no_stock, group="matrix", **day)
        a.put(f"/members/{no_stock.account}", {"name": "no_stock", "role": "sales", "active": False})

        own_only = a.staff("sales", perms=["report.view", "stock.view"], see_cost=True, own_only=True)
        self.refused(403, "只能看自己经手的", self.export_raw, own_only, group="matrix", **day)
        a.put(f"/members/{own_only.account}", {"name": "own", "role": "sales", "active": False})

        later = (dt.date.fromisoformat(a.today) + dt.timedelta(days=1)).isoformat()
        self.refused(422, "开始日期", self.export_raw, a, since=later, until=a.today, group="matrix")
        self.refused(422, "没有填", a.get, "/export/inventory", since=a.today)

        # 禁成本账号（店长）：matrix 接口与三种导出均彻底移除金额与尾差
        mgr = a.staff("manager")
        mm = mgr.get("/reports/inventory", group="matrix", **day)
        self.assert_matrix_conserves(mm, has_cost=False)
        self.assertNotIn("fix", {x["kind"] for x in mm["sources"]})

        for grp in ("product", "kind", "matrix"):
            raw = self.export_raw(mgr, group=grp, **day).content
            _, _, rows = read_book(raw)
            text = str(rows)
            self.assertNotRegex(text, "金额|成本|尾差")
            self.assertGreaterEqual(len(rows), 4)

        # 停用后立即拒绝导出
        a.put(f"/members/{mgr.account}", {"name": "manager", "role": "manager", "active": False})
        self.refused(403, "已停用", self.export_raw, mgr, group="matrix", **day)

        # 限仓财务（仅授权甲分仓）：矩阵导出只含分仓单向调入 4 与分仓销售 1，不含主仓和尾差 fix
        fin_wh2 = a.staff("finance", warehouses=[wh2_a])
        _, _, wh2_rows = read_book(self.export_raw(fin_wh2, group="matrix", **day).content)
        wh2_head = wh2_rows[1]
        wh2_idx = {h: i for i, h in enumerate(wh2_head)}
        self.assertNotIn("成本尾差-调整金额", wh2_idx)
        self.assertNotIn("进货单-入库数量", wh2_idx)
        self.assertEqual(dec_cell(wh2_rows[2][wh2_idx["调拨单-入库数量"]]), 4)
        self.assertEqual(dec_cell(wh2_rows[2][wh2_idx["调拨单-出库数量"]]), 0)
        self.assertEqual(dec_cell(wh2_rows[2][wh2_idx["销售单-出库数量"]]), 1)
        self.assertEqual(dec_cell(wh2_rows[2][wh2_idx["期末数量"]]), 3)
        # 限仓用户传越权主仓 + show_all=True，导出为空（仅说明+表头）
        _, _, bad_wh_rows = read_book(self.export_raw(fin_wh2, group="matrix", warehouse=a.wh, show_all=True, **day).content)
        self.assertEqual(len(bad_wh_rows), 2)

        # 跨企业并发导出互不串数
        with ThreadPoolExecutor(6) as pool:
            futs = [
                pool.submit(self.export_raw, who, group=grp, **day)
                for grp in ("product", "kind", "matrix")
                for who in (a, b)
            ]
            got = [f.result().content for f in futs]
        for i, raw in enumerate(got):
            _, _, rows = read_book(raw)
            txt = str(rows)
            if i % 2 == 0:
                self.assertIn("甲公司", txt)
                self.assertNotIn("乙饼干", txt)
                self.assertNotIn("乙公司", txt)
            else:
                self.assertIn("乙公司", txt)
                self.assertNotIn("甲可乐", txt)
                self.assertNotIn("甲公司", txt)

        # 跨企业传入对方商品/仓库 + show_all=True 导出为空
        _, _, cross_rows = read_book(self.export_raw(a, group="matrix", warehouse=b.wh, show_all=True, **day).content)
        self.assertEqual(len(cross_rows), 2)

        # 超限（> 20000 条）必须拒绝，不可静默删行；且直接调用导出函数也必须显式校验权限
        from erp import db as erp_db
        from erp import inventory_flow
        from erp.rules import Stop

        a.product("甲第二品", code="00102")
        with patch.object(inventory_flow, "EXPORT_LIMIT", 1):
            self.refused(413, "最多导出 1 条", self.export_raw, a, group="product", show_all=True, **day)

        async def check_direct_export_perm():
            conn = await asyncpg.connect(DB.url("erp_app", "biz0"))
            try:
                await erp_db._prepare(conn)
                async with conn.transaction():
                    me = await conn.fetchrow("SELECT * FROM enter($1, $2)", a.id, a.account)
                    w_no = erp_db.Work(conn, a.id, a.account, dict(me) | {"seats": 5, "expires": dt.date(2099, 1, 1)})
                    w_no.full = False
                    w_no.perms = {"stock.view"}  # 缺 report.view
                    with self.assertRaises(Stop) as exc:
                        await inventory_flow.export_inventory(w_no, since=dt.date.fromisoformat(a.today), until=dt.date.fromisoformat(a.today))
                    self.assertEqual(exc.exception.status, 403)
            finally:
                await conn.close()

        import asyncpg
        asyncio.run(check_direct_export_perm())

        check(self, a.id)
        check(self, b.id)


if __name__ == "__main__":
    unittest.main()
