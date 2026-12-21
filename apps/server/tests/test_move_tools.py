"""商品收发明细增强筛选、真实历史成本口径与 Excel 导出验收测试（W054）。"""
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

COST_KEYS = {"cost", "unit_cost", "after_cost", "came_cost", "went_cost", "after_cost_note"}
SECRET_KEYS = {"buy_price", "profit", "gross", "stock_value", "all_value", "last"} | COST_KEYS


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
    assert not isinstance(val, str), f"数值格不能是文本: {val!r}"
    if isinstance(val, float):
        assert not (math.copysign(1.0, val) < 0 and val == 0.0), f"发现 -0.0: {val!r}"
    return D(str(val))


class MoveTools(unittest.TestCase):
    def refused(self, status, words, fn, *a, **k):
        with self.assertRaises(Fail) as e:
            fn(*a, **k)
        self.assertEqual(e.exception.status, status, e.exception)
        self.assertIn(words, e.exception.body["error"])

    def export_raw(self, client: Client, **params):
        r = client.http.get("/export/stock-moves", params={k: v for k, v in params.items() if v is not None})
        if r.status_code >= 400:
            raise Fail(r)
        return r

    def test_download_contract(self):
        """接口声明必须把 /api/export/stock-moves 标成真实 Excel 二进制响应。"""
        from erp.main import app

        operation = app.openapi()["paths"]["/api/export/stock-moves"]["get"]
        content = operation["responses"]["200"]["content"]
        self.assertEqual(list(content), ["application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"])
        self.assertEqual(next(iter(content.values()))["schema"]["format"], "binary")

    def test_filters_historical_cost_and_single_warehouse_balance(self):
        """校验单仓历史成本口径（不拿今天单价乘历史库存）、fix 尾差、冲销及全套新增筛选。"""
        s = Shop("收发明细商行")
        cat_drink = s.post("/categories", {"name": "饮品"})["id"]
        cat_snack = s.post("/categories", {"name": "零食"})["id"]
        p1 = s.product("矿泉水", code="00088", barcode="0069012345678", brand="农夫山泉", category=cat_drink, buy_price="5", retail_price="12")
        p2 = s.product("苏打饼", code="00099", barcode="0069099999999", brand="太平", category=cat_snack, buy_price="4", retail_price="10")
        p_fix = s.product("尾差测试货", code="00100", brand="农夫山泉", category=cat_drink, buy_price="5")
        c1 = s.party("customer", "王记超市")
        v1 = s.party("supplier", "总代理商")
        maker2 = s.staff("admin", name="制单员小李")

        day1 = (dt.date.fromisoformat(s.today) - dt.timedelta(days=2)).isoformat()
        day2 = (dt.date.fromisoformat(s.today) - dt.timedelta(days=1)).isoformat()
        day3 = s.today

        # 1) 期初 10@5=50
        open_doc = s.doc("stock_in", [(p1, 10, 5)], reason="opening", date=day1, note="期初盘点入账")
        # 2) 制单员小李 进货 10@7=70（此时均价 6，结存 20，结存成本 120）
        buy_doc = s.doc("purchase", [(p1, 10, 7)], party=v1, who=maker2, date=day1, note="小李首批补货")
        # 3) 销售 4 件（成本 -24，单位成本 6，结存 16，结存成本 96）
        sale_doc = s.doc("sale", [(p1, 4, 12)], party=c1, date=day2, note="急单冷链配送")
        # 4) 销售退货 1 件（原单成本 +6，结存 17，结存成本 102）
        ret_doc = s.doc("sale_return", [{"product": p1, "qty": "1", "price": "12", "src_line": 1}], party=c1, src=sale_doc, date=day2, note="破损退回")
        # 5) 进货退货 2@7=-14（结存 15，结存成本 88）
        pr_doc = s.doc("purchase_return", [(p1, 2, 7)], party=v1, date=day2, note="退还总代")
        # 6) 临时销售 3 件后反审核冲销（一出一入，结存回到 15 / 88）
        void_sale = s.doc("sale", [(p1, 3, 12)], party=c1, date=day2, note="误录待冲销")
        s.act(void_sale, "unapprove")
        # 7) 零售收银 2 件 + 零售退货 1 件
        rt_sale = s.post("/retail/checkout", {"key": uuid.uuid4().hex, "type": "sale", "party": c1, "warehouse": s.wh,
                                              "lines": [{"product": p1, "qty": "2", "price": "12"}], "paid": "24", "note": "门店零售单"})
        s.post("/retail/return", {"key": uuid.uuid4().hex, "src": rt_sale["id"], "lines": [{"src_line": 1, "qty": "1"}], "note": "门店退货单"})
        # 8) 后期高价进货 10@20=200（显著拉高“今天”的均价，绝不能倒推篡改前面历史行的结存成本）
        s.doc("purchase", [(p1, 10, 20)], party=v1, date=day3, note="涨价补货")
        # 另一分类与品牌商品 p2
        s.doc("purchase", [(p2, 5, 4)], party=v1, date=day3, note="零食入库")

        # 单仓带企业级尾差 fix 的高价进退：10@5=50 -> 退 9@8=-72，触发 fix=+27 -> 结存 1 / 5.00
        s.doc("purchase", [(p_fix, 10, 5)], party=v1, date=day2)
        pr_fix = s.doc("purchase_return", [(p_fix, 9, 8)], party=v1, date=day2)

        # 验证 p1 历史流水口径与真实余额一致
        res_p1 = s.get("/stock/moves", product=p1, size=50)
        self.assertEqual(res_p1["after_cost_note"], "")
        rows_p1 = list(reversed(res_p1["rows"]))  # 按时间从早到晚核对
        self.assertEqual(rows_p1[0]["source"], "opening")
        self.assertEqual((D(rows_p1[0]["qty"]), D(rows_p1[0]["unit_cost"]), D(rows_p1[0]["cost"]), D(rows_p1[0]["after"]), D(rows_p1[0]["after_cost"])),
                         (10, 5, 50, 10, 50))
        self.assertEqual(rows_p1[0]["note"], "期初盘点入账")
        self.assertEqual((rows_p1[0]["code"], rows_p1[0]["barcode"], rows_p1[0]["brand"], rows_p1[0]["category_name"]),
                         ("00088", "0069012345678", "农夫山泉", "饮品"))

        # 第 2 笔进货（制单人小李）
        self.assertEqual(rows_p1[1]["maker_name"], "制单员小李")
        self.assertEqual((D(rows_p1[1]["unit_cost"]), D(rows_p1[1]["cost"]), D(rows_p1[1]["after"]), D(rows_p1[1]["after_cost"])),
                         (7, 70, 20, 120))

        # 第 3 笔销售：历史结存成本必须是 96.00，而不是 16 × 今天均价
        p1_qty_now, p1_val_now, _ = s.stock(p1)
        today_avg = p1_val_now / p1_qty_now
        self.assertGreater(today_avg, D("10"))
        self.assertEqual((D(rows_p1[2]["unit_cost"]), D(rows_p1[2]["cost"]), D(rows_p1[2]["after"]), D(rows_p1[2]["after_cost"])),
                         (6, -24, 16, 96))
        self.assertNotEqual(D(rows_p1[2]["after_cost"]), (D(rows_p1[2]["after"]) * today_avg).quantize(D("0.01")))

        # 第 4 笔销退、第 5 笔进退
        self.assertEqual((D(rows_p1[3]["unit_cost"]), D(rows_p1[3]["cost"]), D(rows_p1[3]["after"]), D(rows_p1[3]["after_cost"])),
                         (6, 6, 17, 102))
        self.assertEqual((D(rows_p1[4]["unit_cost"]), D(rows_p1[4]["cost"]), D(rows_p1[4]["after"]), D(rows_p1[4]["after_cost"])),
                         (7, -14, 15, 88))

        # 第 6/7 笔销售与反审核冲销：冲销后结存数量与结存成本精确回到 15 / 88
        self.assertFalse(rows_p1[5]["undo"])
        self.assertTrue(rows_p1[6]["undo"])
        self.assertEqual(rows_p1[6]["name"], "反审核销售单")
        self.assertEqual((D(rows_p1[6]["after"]), D(rows_p1[6]["after_cost"])), (15, 88))

        # 最新一笔结存数量与结存成本与 product_cost 完全一致
        self.assertEqual((D(rows_p1[-1]["after"]), D(rows_p1[-1]["after_cost"])), (p1_qty_now, p1_val_now))

        # 验证单仓 fix 尾差以及反审核冲回 fix
        fix_rows = list(reversed(s.get("/stock/moves", product=p_fix)["rows"]))
        self.assertEqual((D(fix_rows[0]["after"]), D(fix_rows[0]["after_cost"])), (10, 50))
        self.assertEqual((D(fix_rows[1]["after"]), D(fix_rows[1]["after_cost"])), (1, 5))
        self.assertEqual((D(fix_rows[1]["after"]), D(fix_rows[1]["after_cost"])), s.stock(p_fix)[:2])
        s.act(pr_fix, "unapprove")
        fix_after_undo = list(reversed(s.get("/stock/moves", product=p_fix)["rows"]))
        self.assertEqual((D(fix_after_undo[2]["after"]), D(fix_after_undo[2]["after_cost"])), (10, 50))
        self.assertEqual((D(fix_after_undo[2]["after"]), D(fix_after_undo[2]["after_cost"])), s.stock(p_fix)[:2])

        # 逐项核对新增筛选：业务单号、制单人、往来单位、品牌、类别、备注检索
        sale_no = s.get(f"/docs/{sale_doc}")["no"]
        by_no = s.get("/stock/moves", q=sale_no)
        self.assertEqual([r["doc"] for r in by_no["rows"]], [sale_doc])

        by_note = s.get("/stock/moves", q="急单冷链")
        self.assertEqual([r["doc"] for r in by_note["rows"]], [sale_doc])

        by_maker = s.get("/stock/moves", account=maker2.account)
        self.assertEqual([r["doc"] for r in by_maker["rows"]], [buy_doc])

        by_party_v = s.get("/stock/moves", party=v1, product=p1)
        self.assertEqual({r["doc"] for r in by_party_v["rows"]}, {buy_doc, pr_doc, rows_p1[-1]["doc"]})

        by_party_c = s.get("/stock/moves", party=c1, source="sale_return")
        self.assertEqual([r["doc"] for r in by_party_c["rows"]], [ret_doc])

        by_brand_q = s.get("/stock/moves", q="太平")
        self.assertEqual({r["product_name"] for r in by_brand_q["rows"]}, {"苏打饼"})

        by_brand_pq = s.get("/stock/moves", product_q="太平")
        self.assertEqual({r["product_name"] for r in by_brand_pq["rows"]}, {"苏打饼"})

        by_cat = s.get("/stock/moves", category=cat_snack)
        self.assertEqual({r["product_name"] for r in by_cat["rows"]}, {"苏打饼"})

        by_source_open = s.get("/stock/moves", source="opening")
        self.assertEqual([r["doc"] for r in by_source_open["rows"]], [open_doc])

        by_date = s.get("/stock/moves", since=day3, until=day3, category=cat_drink)
        # 当日既有涨价补货，又有当天开出的两张零售小票。
        self.assertEqual(by_date["count"], 3)
        self.assertEqual({r["note"] for r in by_date["rows"]}, {"涨价补货", "门店零售单", "门店退货单"})

        # 开始日期晚于结束日期 -> 422
        self.refused(422, "开始日期", s.get, "/stock/moves", since=day3, until=day1)
        self.refused(422, "开始日期", self.export_raw, s, since=day3, until=day1)
        check(self, s.id)

    def test_multi_warehouse_transfer_and_scoped_staff_hide_after_cost(self):
        """多仓移动平均、调拨以及限仓账号下，单仓结存成本无法精确重建，必须隐藏并给出说明。"""
        s = Shop("多仓口径")
        wh2 = s.warehouse("分仓")
        p_multi = s.product("经典红茶", code="00201", buy_price="5")
        p_tr = s.product("调拨绿茶", code="00202", buy_price="5")
        c, v = s.party("customer", "甲客户"), s.party("supplier", "甲供应商")

        # 经典多仓样例：主仓进 10@5 -> 分仓进 10@9（公司均价 7）-> 主仓卖 3（成本 -21，主仓余 7）
        s.doc("purchase", [(p_multi, 10, 5)], party=v, warehouse=s.wh)
        s.doc("purchase", [(p_multi, 10, 9)], party=v, warehouse=wh2)
        s.doc("sale", [(p_multi, 3, 12)], party=c, warehouse=s.wh)
        s.doc("transfer", [(p_multi, 2)], warehouse=s.wh, to_warehouse=wh2)

        res_m = s.get("/stock/moves", product=p_multi, size=20)
        self.assertIn("多仓", res_m["after_cost_note"])
        rows_m = list(reversed(res_m["rows"]))
        # 第 1 笔发生时仅主仓有流水，单仓结存成本精确为 50
        self.assertEqual((D(rows_m[0]["after"]), D(rows_m[0]["after_cost"])), (10, 50))
        # 第 2 笔进入分仓后、第 3 笔主仓销售、第 4/5 笔调拨一出一入，单仓结存成本均不可重建 -> None，但单位成本和金额精确
        for r, want_uc, want_cost in (
            (rows_m[1], 9, 90),
            (rows_m[2], 7, -21),
            (rows_m[3], 7, -14),
            (rows_m[4], 7, 14),
        ):
            self.assertEqual((D(r["unit_cost"]), D(r["cost"])), (want_uc, want_cost))
            self.assertIsNone(r["after_cost"])

        # 纯调拨商品：期初 10@5 在主仓，再调拨 4 到分仓，调出和调入两行都不显示误导性的单仓结存成本
        s.doc("stock_in", [(p_tr, 10, 5)], reason="opening", warehouse=s.wh)
        s.doc("transfer", [(p_tr, 4)], warehouse=s.wh, to_warehouse=wh2)
        res_tr = s.get("/stock/moves", product=p_tr)
        self.assertIn("多仓", res_tr["after_cost_note"])
        rows_tr = list(reversed(res_tr["rows"]))
        self.assertEqual(D(rows_tr[0]["after_cost"]), 50)
        self.assertIsNone(rows_tr[1]["after_cost"])
        self.assertIsNone(rows_tr[2]["after_cost"])

        # 限仓财务（仅看分仓 wh2，有看成本权限）：只看到分仓流水，单位成本与金额可见，结存成本一律隐藏并说明
        fin_wh2 = s.staff("finance", warehouses=[wh2])
        fin_res = fin_wh2.get("/stock/moves", product=p_multi)
        self.assertEqual({r["warehouse_name"] for r in fin_res["rows"]}, {"分仓"})
        self.assertTrue(all(r["after_cost"] is None for r in fin_res["rows"]))
        self.assertTrue(all(D(r["unit_cost"]) > 0 for r in fin_res["rows"]))
        self.assertIn("部分仓库", fin_res["after_cost_note"])
        # 越权传主仓返回空
        self.assertEqual(fin_wh2.get("/stock/moves", warehouse=s.wh)["count"], 0)

        # 验证 stock_warehouses 覆盖及空列表 [] != None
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
                    got = await reports.moves(w_sub, product=p_multi)
                    self.assertEqual({r["warehouse_name"] for r in got["rows"]}, {"分仓"})
                    self.assertTrue(all(r["after_cost"] is None for r in got["rows"]))
                    self.assertIn("部分仓库", got["after_cost_note"])

                    w_empty = copy(base_w)
                    w_empty.stock_warehouses = []
                    empty = await reports.moves(w_empty, product=p_multi)
                    self.assertEqual((empty["count"], empty["rows"]), (0, []))
            finally:
                await conn.close()

        asyncio.run(check_stock_warehouses())
        check(self, s.id)

    def test_permissions_masking_and_non_inference(self):
        """无权限拒绝、单据受限不可点与字段遮罩，传隐藏条件绝不能反推出任何受限单据。"""
        s = Shop("权限边界")
        s.put("/settings", {"points_rate": "1"})
        p = s.product("可乐", code="00301", brand="可口", buy_price="3", trade_price="8", retail_price="8")
        c_a = s.party("customer", "甲的客户")
        c_b = s.party("customer", "乙专属客户")
        c_ex = s.party("customer", "积分老客")
        v = s.party("supplier", "机密总代")

        # 1) 未登录与无 stock.view 权限拒绝（先测完并停用，保持总在用账号不超过 5 个试用席位）
        self.refused(401, "请先登录", Client().get, "/stock/moves")
        self.refused(401, "请先登录", self.export_raw, Client())
        no_stock = s.staff("sales", name="无库存权限", perms=["sale.view", "sale.edit"])
        self.refused(403, "查看库存", no_stock.get, "/stock/moves")
        self.refused(403, "查看库存", self.export_raw, no_stock)
        s.put(f"/members/{no_stock.account}", {"name": "无库存权限", "role": "sales", "active": False})

        sales_a = s.staff("sales", name="销售甲", perms=["sale.view", "sale.edit", "stock.view"])
        sales_b = s.staff("sales", name="销售乙", perms=["sale.view", "sale.edit", "stock.view"])
        buyer = s.staff("buyer", name="采购员")
        keeper = s.staff("keeper", name="仓管员", perms=["stock.view", "stock.edit"])

        # 老板把 c_b 设为销售乙专属
        s.put(f"/parties/{c_b}", {"kind": "customer", "name": "乙专属客户", "salesman": sales_b.account})
        s.put(f"/parties/{c_a}", {"kind": "customer", "name": "甲的客户", "salesman": sales_a.account})

        buy_doc = s.doc("purchase", [(p, 20, 3)], party=v, note="内部采购密约")
        sale_a = s.doc("sale", [(p, 2, 8)], party=c_a, who=sales_a, note="甲的正常销售")
        sale_b = s.doc("sale", [(p, 3, 8)], party=c_b, who=sales_b, note="乙的私密订单")
        # 积分兑换单
        s.post("/retail/checkout", {"key": uuid.uuid4().hex, "type": "sale", "party": c_ex, "warehouse": s.wh,
                                    "lines": [{"product": p, "qty": "2", "price": "8"}], "paid": "16"})
        ex_doc = s.post("/exchanges", {"key": uuid.uuid4().hex, "party": c_ex, "warehouse": s.wh, "approve": True,
                                       "lines": [{"product": p, "qty": "1", "unit_points": "5"}], "note": "兑换礼盒"})["id"]

        buy_no = s.get(f"/docs/{buy_doc}")["no"]
        sale_a_no = s.get(f"/docs/{sale_a}")["no"]
        sale_b_no = s.get(f"/docs/{sale_b}")["no"]

        # 2) 仅本人 + 无成本权限的销售甲：数量全都在，但他人单和进货单完全脱敏且不可点，无任何成本字段
        got_a = sales_a.get("/stock/moves", size=50)
        self.assertFalse(all_keys(got_a) & SECRET_KEYS, all_keys(got_a) & SECRET_KEYS)
        self.assertEqual(got_a["count"], 5)
        visible_docs_a = [r for r in got_a["rows"] if r["doc"] is not None]
        self.assertEqual([r["doc"] for r in visible_docs_a], [sale_a])
        self.assertEqual((visible_docs_a[0]["no"], visible_docs_a[0]["party_name"], visible_docs_a[0]["maker_name"], visible_docs_a[0]["note"]),
                         (sale_a_no, "甲的客户", "销售甲", "甲的正常销售"))
        for r in got_a["rows"]:
            if r["doc"] is None:
                self.assertEqual((r["no"], r["party_name"], r["maker_name"], r["note"]), (None, None, None, None))
        for secret_word in ("乙专属客户", "机密总代", "内部采购密约", "乙的私密订单", "积分老客", buy_no, sale_b_no):
            self.assertNotIn(secret_word, str(got_a))

        # 3) 反推断：销售甲传入任何隐藏单据的单号、备注、往来单位、制单人，无论查询还是导出都必须返回 0 条
        for params in (
            {"party": c_b},
            {"party": v},
            {"party": c_ex},
            {"account": sales_b.account},
            {"account": s.account},
            {"q": sale_b_no},
            {"q": buy_no},
            {"q": "乙的私密订单"},
            {"q": "内部采购密约"},
            {"q": "乙专属客户"},
            {"q": "机密总代"},
            {"q": "销售乙"},
        ):
            self.assertEqual(sales_a.get("/stock/moves", **params)["count"], 0, params)
            _, _, xrows = read_book(self.export_raw(sales_a, **params).content)
            self.assertEqual(len(xrows), 2, params)  # 仅有说明行 + 表头，0 条数据

        # 销售甲查自己的单、自己的客户、商品品牌都正常命中
        self.assertEqual([r["doc"] for r in sales_a.get("/stock/moves", party=c_a)["rows"]], [sale_a])
        self.assertEqual([r["doc"] for r in sales_a.get("/stock/moves", q=sale_a_no)["rows"]], [sale_a])
        self.assertEqual([r["doc"] for r in sales_a.get("/stock/moves", q="甲的正常销售")["rows"]], [sale_a])
        self.assertEqual([r["doc"] for r in sales_a.get("/stock/moves", account=sales_a.account)["rows"]], [sale_a])
        self.assertEqual(sales_a.get("/stock/moves", q="可口")["count"], 5)

        # 销售甲导出不能包含成本列或任何隐藏单据文字
        _, _, a_book = read_book(self.export_raw(sales_a).content)
        a_head = a_book[1]
        for forbidden in ("单位成本", "金额", "结存成本"):
            self.assertNotIn(forbidden, a_head)
        for secret_word in ("乙专属客户", "机密总代", "内部采购密约", "乙的私密订单", buy_no, sale_b_no):
            self.assertNotIn(secret_word, str(a_book))
        self.assertEqual(len(a_book) - 2, 5)

        # 4) 采购员（有 buy.view + stock.view + see_cost，无 sale.view）：不能通过条件反推销售单
        for params in ({"party": c_a}, {"q": sale_a_no}, {"q": "甲的正常销售"}, {"account": sales_a.account}):
            self.assertEqual(buyer.get("/stock/moves", **params)["count"], 0, params)
        self.assertEqual([r["doc"] for r in buyer.get("/stock/moves", party=v)["rows"]], [buy_doc])
        self.assertEqual([r["doc"] for r in buyer.get("/stock/moves", q="内部采购密约")["rows"]], [buy_doc])

        # 5) 仓管员（无 sale.view）：积分兑换单可见单据但看不到会员姓名，且不能按会员反推兑换单
        ex_moves = keeper.get("/stock/moves", source="exchange")["rows"]
        self.assertEqual((ex_moves[0]["doc"], ex_moves[0]["party_name"]), (ex_doc, None))
        self.assertEqual(keeper.get("/stock/moves", party=c_ex)["count"], 0)
        self.assertEqual(keeper.get("/stock/moves", q="积分老客")["count"], 0)

        # 6) 停用后立即拒绝
        s.put(f"/members/{sales_a.account}", {"name": "销售甲", "role": "sales", "active": False})
        self.refused(403, "已停用", sales_a.get, "/stock/moves")
        self.refused(403, "已停用", self.export_raw, sales_a)
        check(self, s.id)

    def test_export_workbook_cells_filters_order_safety_and_row_limit(self):
        """核对真实 Excel 单元格、前导零、公式注入转文本、全部业务类型、多页全量导、筛选一致与 20000 行上限。"""
        s = Shop("导出验证公司")
        s.put("/settings", {"print_title": "导出验证抬头"})
        wh2 = s.warehouse("二号仓")
        cat = s.post("/categories", {"name": "特饮"})["id"]
        p1 = s.product("=SUM(A1:A2)", code="00042", barcode="0069000012345", brand="=1+1", category=cat, buy_price="5", retail_price="12")
        p2 = s.product("普通绿茶", code="00043", barcode="0069000099999", brand="茶派", category=cat, buy_price="4")
        c = s.party("customer", "=2+2客户")
        v = s.party("supplier", "正规供应商")

        # 覆盖期初、进货、销售、销售退货、冲销、调拨
        s.doc("stock_in", [(p1, 10, 5)], reason="opening", note="=HYPERLINK(\"http://x\")")
        s.doc("purchase", [(p1, 6, 5)], party=v, note="正常补货")
        sale = s.doc("sale", [(p1, 4, 12)], party=c, note="销售发货")
        s.doc("sale_return", [{"product": p1, "qty": "1", "price": "12", "src_line": 1}], party=c, src=sale, note="客户退货")
        undo_sale = s.doc("sale", [(p1, 2, 12)], party=c, note="待冲销单")
        s.act(undo_sale, "unapprove")
        s.doc("stock_in", [(p2, 8, 4)], reason="opening", warehouse=s.wh, note="p2期初")
        s.doc("transfer", [(p2, 3)], warehouse=s.wh, to_warehouse=wh2, note="调拨至二仓")

        # 全量导出与分页接口逐行顺序、数值一致
        resp = self.export_raw(s)
        self.assertEqual(resp.headers["content-type"], "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        self.assertIn(f"filename*=UTF-8''{quote('商品收发明细')}.xlsx", resp.headers["content-disposition"])

        _, ws, xrows = read_book(resp.content)
        self.assertEqual(ws.title, "商品收发明细")
        note = xrows[0][0]
        head = xrows[1]
        data_rows = xrows[2:]
        self.assertIn("导出验证抬头", note)
        self.assertIn("多仓", note)

        expected_head = [
            "时间", "单据日期", "业务类型", "业务单号", "仓库",
            "商品编号", "商品名称", "规格", "品牌", "类别", "条码", "单位",
            "往来单位", "制单人", "变动数量", "结存数量",
            "单位成本", "金额", "结存成本", "单据备注", "商品档案备注",
        ]
        self.assertEqual(head, expected_head)

        # 用小分页 size=2 把接口全部页拼起来，核对导出不是只导当前页且顺序完全一致
        api_rows = []
        pg = 1
        while True:
            chunk = s.get("/stock/moves", page=pg, size=2)
            api_rows += chunk["rows"]
            if len(api_rows) >= chunk["count"] or not chunk["rows"]:
                break
            pg += 1
        self.assertEqual(len(data_rows), len(api_rows))
        self.assertGreaterEqual(len(data_rows), 9)

        idx = {name: i for i, name in enumerate(head)}
        types_seen = {r[idx["业务类型"]] for r in data_rows}
        self.assertTrue({"期初入库", "进货单", "销售单", "销售退货单", "反审核销售单", "调拨单"} <= types_seen, types_seen)

        for er, ar in zip(data_rows, api_rows):
            self.assertEqual(er[idx["业务类型"]], ar["name"])
            self.assertEqual(er[idx["业务单号"]] or "", ar["no"] or "")
            self.assertEqual(er[idx["仓库"]], ar["warehouse_name"])
            self.assertEqual(er[idx["商品编号"]] or "", ar["code"] or "")
            self.assertEqual(er[idx["条码"]] or "", ar["barcode"] or "")
            self.assertEqual(er[idx["品牌"]] or "", ar["brand"] or "")
            self.assertEqual(er[idx["类别"]] or "", ar["category_name"] or "")
            self.assertEqual(er[idx["往来单位"]] or "", ar["party_name"] or "")
            self.assertEqual(er[idx["制单人"]] or "", ar["maker_name"] or "")
            self.assertEqual(er[idx["单据备注"]] or "", ar["note"] or "")
            self.assertEqual(er[idx["商品档案备注"]] or "", ar["product_note"] or "")
            self.assertEqual(num_cell(er[idx["变动数量"]]), D(ar["qty"]))
            self.assertEqual(num_cell(er[idx["结存数量"]]), D(ar["after"]))
            self.assertEqual(num_cell(er[idx["单位成本"]]), D(ar["unit_cost"]))
            self.assertEqual(num_cell(er[idx["金额"]]), D(ar["cost"]))
            if ar["after_cost"] is None:
                self.assertIsNone(er[idx["结存成本"]])
            else:
                self.assertEqual(num_cell(er[idx["结存成本"]]), D(ar["after_cost"]))

        # 公式注入文本与前导零单元格必须是字符串类型 data_type == 's'
        for target in ("=SUM(A1:A2)", "=1+1", "=2+2客户", "=HYPERLINK(\"http://x\")", "00042", "0069000012345"):
            matched = [cell for row in ws.iter_rows(min_row=3) for cell in row if cell.value == target]
            self.assertTrue(matched, f"工作簿里找不到 {target}")
            self.assertTrue(all(cell.data_type == "s" for cell in matched), target)

        # 带筛选条件导出（按单仓商品 + 备注）与列表一致，单仓筛选时所有结存成本均精确且不带多仓隐藏提示
        filt_api = s.get("/stock/moves", product=p1, q="客户退货")["rows"]
        _, _, filt_book = read_book(self.export_raw(s, product=p1, q="客户退货").content)
        self.assertEqual(len(filt_book) - 2, len(filt_api))
        self.assertEqual(filt_book[2][idx["单据备注"]], "客户退货")
        self.assertEqual(num_cell(filt_book[2][idx["结存成本"]]), D(filt_api[0]["after_cost"]))
        self.assertNotIn("多仓", filt_book[0][0])

        # 超过 20000 行上限必须 413 拒绝，不可静默删行
        from erp import reports

        async def huge_page(*_a, **_kw):
            return {"count": 20001, "rows": []}

        with patch.object(reports, "moves", side_effect=huge_page):
            self.refused(413, "最多导出 20000 条", self.export_raw, s)

        check(self, s.id)

    def test_cross_company_isolation_and_concurrent_export(self):
        """跨企业隔离、并发导出与兼职账号切换企业不串数。"""
        a, b = Shop("甲公司"), Shop("乙公司")
        cat_a = a.post("/categories", {"name": "甲分类"})["id"]
        cat_b = b.post("/categories", {"name": "乙分类"})["id"]
        pa = a.product("甲饮料", code="00501", brand="甲牌", category=cat_a, buy_price="4")
        pb = b.product("乙食品", code="00601", brand="乙牌", category=cat_b, buy_price="6")
        ca, va = a.party("customer", "甲专属客户"), a.party("supplier", "甲供应商")
        cb, vb = b.party("customer", "乙专属客户"), b.party("supplier", "乙供应商")

        a_buy = a.doc("purchase", [(pa, 10, 4)], party=va, note="甲机密进货")
        a.doc("sale", [(pa, 2, 10)], party=ca, note="甲销售备注")
        b_buy = b.doc("purchase", [(pb, 15, 6)], party=vb, note="乙机密进货")
        b.doc("sale", [(pb, 3, 15)], party=cb, note="乙销售备注")
        b_no = b.get(f"/docs/{b_buy}")["no"]

        # 两家公司的首张进货单可能同号。检索和导出只能命中甲自己的商品。
        self.assertEqual(a.get(f"/docs/{a_buy}")["no"], b_no)
        same = a.get("/stock/moves", q=b_no)
        self.assertEqual([r["doc"] for r in same["rows"]], [a_buy])
        _, _, same_rows = read_book(self.export_raw(a, q=b_no).content)
        self.assertIn("甲机密进货", str(same_rows))
        self.assertNotIn("乙机密进货", str(same_rows))

        # 甲传入乙独有的 ID 和关键词全部返回 0
        for params in ({"product": pb}, {"warehouse": b.wh}, {"category": cat_b}, {"party": cb}, {"account": b.account}, {"q": "乙机密进货"}, {"q": "乙牌"}):
            self.assertEqual(a.get("/stock/moves", **params)["count"], 0, params)
            _, _, xrows = read_book(self.export_raw(a, **params).content)
            self.assertEqual(len(xrows), 2, params)

        # 并发导出两家企业互不串数
        with ThreadPoolExecutor(4) as pool:
            futs = [pool.submit(self.export_raw, who) for who in (a, b, a, b)]
            raws = [f.result().content for f in futs]

        for raw, own_tag, other_tag in ((raws[0], "甲", "乙"), (raws[1], "乙", "甲"), (raws[2], "甲", "乙"), (raws[3], "乙", "甲")):
            _, _, xrows = read_book(raw)
            text = str(xrows)
            self.assertIn(f"{own_tag}饮料" if own_tag == "甲" else f"{own_tag}食品", text)
            self.assertIn(f"{own_tag}销售备注", text)
            self.assertNotIn(f"{other_tag}机密进货", text)
            self.assertNotIn(f"{other_tag}专属客户", text)

        # 同一员工兼职两家企业：切换企业后只导出当前企业
        fin = a.staff("finance")
        code = b.post("/members", {"phone": fin.phone, "name": "兼职财务", "role": "finance"})["code"]
        fin.post("/join", {"company": b.id, "code": code, "password": "onlyme123"})
        fin = Client().login(fin.phone, "onlyme123")
        fin.post("/choose", {"company": a.id})
        _, _, fin_a = read_book(self.export_raw(fin).content)
        self.assertIn("甲饮料", str(fin_a))
        self.assertNotIn("乙食品", str(fin_a))
        fin.post("/choose", {"company": b.id})
        _, _, fin_b = read_book(self.export_raw(fin).content)
        self.assertIn("乙食品", str(fin_b))
        self.assertNotIn("甲饮料", str(fin_b))
        check(self, a.id)
        check(self, b.id)


if __name__ == "__main__":
    unittest.main()
