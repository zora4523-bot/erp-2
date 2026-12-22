"""商品收发存金额与按来源汇总报表回归测试（X14/X15/X16）。"""
import asyncio
import datetime as dt
import unittest
from copy import copy

from .support import DB, Client, D, Fail, Shop, check

AMOUNT_KEYS = {"open_amount", "in_amount", "out_amount", "adjust_amount", "close_amount", "net_amount", "includes_fix"}
SECRET_KEYS = {"cost", "buy_price", "profit", "gross", "stock_value", "all_value", "last"} | AMOUNT_KEYS


def all_keys(x) -> set[str]:
    if isinstance(x, dict):
        return set(x) | {k for v in x.values() for k in all_keys(v)}
    if isinstance(x, list):
        return {k for v in x for k in all_keys(v)}
    return set()


class InventoryFlowReport(unittest.TestCase):
    def refused(self, status, words, fn, *a, **k):
        with self.assertRaises(Fail) as e:
            fn(*a, **k)
        self.assertEqual(e.exception.status, status, e.exception)
        self.assertIn(words, e.exception.body["error"])

    def assert_product_balance(self, row: dict, has_cost: bool = True):
        self.assertEqual(D(row["open_qty"]) + D(row["in_qty"]) - D(row["out_qty"]) + D(row["adjust_qty"]), D(row["close_qty"]), row)
        if has_cost:
            self.assertEqual(D(row["open_amount"]) + D(row["in_amount"]) - D(row["out_amount"]) + D(row["adjust_amount"]), D(row["close_amount"]), row)
        else:
            self.assertFalse(set(row) & SECRET_KEYS, row)

    def assert_summary_reconciles(self, prod_rep: dict, kind_rep: dict, has_cost: bool = True):
        q_fields = ("open_qty", "in_qty", "out_qty", "adjust_qty", "close_qty")
        a_fields = ("open_amount", "in_amount", "out_amount", "adjust_amount", "close_amount")
        self.assert_product_balance(prod_rep, has_cost)
        self.assert_product_balance(kind_rep, has_cost)
        for f in q_fields:
            self.assertEqual(D(prod_rep[f]), D(kind_rep[f]), f)
        if has_cost:
            for f in a_fields:
                self.assertEqual(D(prod_rep[f]), D(kind_rep[f]), f)
        if prod_rep["count"] == len(prod_rep["rows"]):
            for f in q_fields:
                self.assertEqual(sum((D(r[f]) for r in prod_rep["rows"]), D(0)), D(prod_rep[f]), f)
            if has_cost:
                for f in a_fields:
                    self.assertEqual(sum((D(r[f]) for r in prod_rep["rows"]), D(0)), D(prod_rep[f]), f)
        if kind_rep["count"] == len(kind_rep["rows"]):
            for f in ("in_qty", "out_qty", "adjust_qty"):
                self.assertEqual(sum((D(r[f]) for r in kind_rep["rows"]), D(0)), D(kind_rep[f]), f)
            self.assertEqual(sum((D(r["net_qty"]) for r in kind_rep["rows"]), D(0)), D(kind_rep["close_qty"]) - D(kind_rep["open_qty"]))
            if has_cost:
                for f in ("in_amount", "out_amount", "adjust_amount"):
                    self.assertEqual(sum((D(r[f]) for r in kind_rep["rows"]), D(0)), D(kind_rep[f]), f)
                self.assertEqual(sum((D(r["net_amount"]) for r in kind_rep["rows"]), D(0)), D(kind_rep["close_amount"]) - D(kind_rep["open_amount"]))

    def test_all_business_types_fix_and_reconciliation(self):
        """覆盖期初、进货、进退、销售、销退、其他出入库、盘盈盘亏、调拨一出一入、企业尾差 fix 及 /reports/flow 兼容。"""
        s = Shop("收发存全业务")
        wh2 = s.warehouse("分仓")
        p1 = s.product("矿泉水", code="W01", buy_price="4")
        p2 = s.product("苏打水", code="S02", buy_price="5")
        c, v = s.party("customer", "王记超市"), s.party("supplier", "总代理")
        day1 = (dt.date.fromisoformat(s.today) - dt.timedelta(days=2)).isoformat()
        day2 = s.today

        # 期初（day1）：p1 期初入库 10@5=50；p2 进货 10@5=50
        s.doc("stock_in", [(p1, 10, 5)], reason="opening", date=day1)
        s.doc("purchase", [(p2, 10, 5)], party=v, date=day1)

        # 本期（day2）：
        # p1：进货 10@7=70（均价 6），销售 4（成本 24），销退 1（按原单成本 6），其他入库 2@0（赠品，均价 102/19），
        # 其他出库 1（成本 5.37），盘盈 +2（成本 10.74），调拨 3 到分仓（一出 -16.11 一入 +16.11）
        s.doc("purchase", [(p1, 10, 7)], party=v, date=day2)
        sale = s.doc("sale", [(p1, 4, 12)], party=c, date=day2)
        s.doc("sale_return", [{"product": p1, "qty": "1", "price": "12", "src_line": 1}], party=c, src=sale, date=day2)
        s.doc("stock_in", [(p1, 2, 0)], reason="gift", date=day2)
        s.doc("stock_out", [(p1, 1)], reason="loss", date=day2)
        s.doc("count", [(p1, 20)], date=day2)  # 账面 18 -> 盘盈 +2
        s.doc("transfer", [(p1, 3)], warehouse=s.wh, to_warehouse=wh2, date=day2)
        # 草稿不计入
        s.doc("sale", [(p1, 5, 12)], party=c, date=day2, approve=False)

        # p2：高价进货退货 9@8=72，产生企业级成本尾差 fix = +27；再盘亏 1（成本 -5）
        s.doc("purchase_return", [(p2, 9, 8)], party=v, date=day2)
        s.doc("count", [(p2, 0)], date=day2)

        rep_p = s.get("/reports/inventory", since=day2, until=day2, group="product")
        rep_k = s.get("/reports/inventory", since=day2, until=day2, group="kind")
        self.assertTrue(rep_p["includes_fix"])
        self.assertTrue(rep_k["includes_fix"])
        self.assert_summary_reconciles(rep_p, rep_k, has_cost=True)

        by_p = {r["id"]: r for r in rep_p["rows"]}
        self.assertEqual(set(by_p), {p1, p2})

        # p1 与真实库存和成本账完全一致
        p1_qty, p1_val, _ = s.stock(p1)
        r1 = by_p[p1]
        self.assertEqual([D(r1[k]) for k in ("open_qty", "in_qty", "out_qty", "adjust_qty", "close_qty")], [10, 16, 8, 2, p1_qty])
        self.assertEqual([D(r1[k]) for k in ("open_amount", "in_amount", "out_amount", "adjust_amount", "close_amount")], [50, D("92.11"), D("45.48"), D("10.74"), p1_val])

        # p2：期初 10/50，出库 9/72，调整 -1 / (+27 - 5 = +22)，期末 0/0
        p2_qty, p2_val, _ = s.stock(p2)
        r2 = by_p[p2]
        self.assertEqual([D(r2[k]) for k in ("open_qty", "in_qty", "out_qty", "adjust_qty", "close_qty")], [10, 0, 9, -1, p2_qty])
        self.assertEqual([D(r2[k]) for k in ("open_amount", "in_amount", "out_amount", "adjust_amount", "close_amount")], [50, 0, 72, 22, p2_val])

        # 按来源展开：只包含真实业务类型且复用标准名称
        by_k = {r["kind"]: r for r in rep_k["rows"]}
        self.assertEqual(set(by_k), {"purchase", "sale_return", "stock_in", "sale", "purchase_return", "stock_out", "transfer", "count", "fix"})
        self.assertEqual(by_k["purchase"]["name"], "进货单")
        self.assertEqual(by_k["sale"]["name"], "销售单")
        self.assertEqual(by_k["sale_return"]["name"], "销售退货单")
        self.assertEqual(by_k["purchase_return"]["name"], "进货退货单")
        self.assertEqual(by_k["stock_in"]["name"], "其他入库单")
        self.assertEqual(by_k["stock_out"]["name"], "其他出库单")
        self.assertEqual(by_k["transfer"]["name"], "调拨单")
        self.assertEqual(by_k["count"]["name"], "盘点单")
        self.assertEqual(by_k["fix"]["name"], "成本尾差")

        # 调拨在全仓口径下一出一入，净变动为 0
        tr = by_k["transfer"]
        self.assertEqual([D(tr[k]) for k in ("in_qty", "out_qty", "adjust_qty", "net_qty")], [3, 3, 0, 0])
        self.assertEqual([D(tr[k]) for k in ("in_amount", "out_amount", "adjust_amount", "net_amount")], [D("16.11"), D("16.11"), 0, 0])
        # fix 数量为 0，金额为 +27
        fx = by_k["fix"]
        self.assertEqual([D(fx[k]) for k in ("in_qty", "out_qty", "adjust_qty", "net_qty")], [0, 0, 0, 0])
        self.assertEqual([D(fx[k]) for k in ("in_amount", "out_amount", "adjust_amount", "net_amount")], [0, 0, 27, 27])
        # 盘点合计：p1 +2/+10.74 与 p2 -1/-5 -> +1/+5.74
        ct = by_k["count"]
        self.assertEqual([D(ct[k]) for k in ("adjust_qty", "adjust_amount", "net_qty", "net_amount")], [1, D("5.74"), 1, D("5.74")])
        self.assertEqual(ct["docs"], 2)

        # 原 /reports/flow 保持兼容
        old_flow = s.get("/reports/flow", since=day2, until=day2)
        self.assertEqual(old_flow["count"], 2)
        check(self, s.id)

    def test_opening_only_and_zero_history(self):
        """仅有期初的商品本期无发生额仍完整显示；期初已清零且本期无动销的商品不混入。"""
        s = Shop("仅有期初")
        c, v = s.party("customer"), s.party("supplier")
        p_keep = s.product("仅期初商品", code="OP1")
        p_zero = s.product("历史清零商品", code="ZR1")
        day1 = (dt.date.fromisoformat(s.today) - dt.timedelta(days=5)).isoformat()
        day2 = s.today

        s.doc("stock_in", [(p_keep, 12, "4.5")], reason="opening", date=day1)
        s.doc("purchase", [(p_zero, 5, 3)], party=v, date=day1)
        s.doc("sale", [(p_zero, 5, 6)], party=c, date=day1)

        rep_p = s.get("/reports/inventory", since=day2, until=day2, group="product")
        rep_k = s.get("/reports/inventory", since=day2, until=day2, group="kind")
        self.assert_summary_reconciles(rep_p, rep_k, has_cost=True)

        self.assertEqual([r["id"] for r in rep_p["rows"]], [p_keep])
        r = rep_p["rows"][0]
        self.assertEqual([D(r[k]) for k in ("open_qty", "in_qty", "out_qty", "adjust_qty", "close_qty")], [12, 0, 0, 0, 12])
        self.assertEqual([D(r[k]) for k in ("open_amount", "in_amount", "out_amount", "adjust_amount", "close_amount")], [54, 0, 0, 0, 54])

        # 本期无发生额，按来源展开为空，但顶部汇总仍保留期初/期末
        self.assertEqual(rep_k["count"], 0)
        self.assertEqual(rep_k["rows"], [])
        self.assertEqual((D(rep_k["open_qty"]), D(rep_k["close_qty"]), D(rep_k["open_amount"]), D(rep_k["close_amount"])), (12, 12, 54, 54))
        check(self, s.id)

    def test_unapprove_reverses_original_direction(self):
        """反审核冲回原方向，不会把反审核销售算成入库或把反审核进货算成出库，尾差同步冲回。"""
        s = Shop("反审核冲回")
        wh2 = s.warehouse("二仓")
        p, c, v = s.product("绿茶", buy_price="5"), s.party("customer"), s.party("supplier")
        day1 = (dt.date.fromisoformat(s.today) - dt.timedelta(days=2)).isoformat()
        day2 = s.today

        # 期初 10@5 = 50
        s.doc("stock_in", [(p, 10, 5)], reason="opening", date=day1)

        # 本期做各类单据并逐一反审核
        buy = s.doc("purchase", [(p, 6, 5)], party=v, date=day2)
        sale = s.doc("sale", [(p, 4, 10)], party=c, date=day2)
        tr = s.doc("transfer", [(p, 3)], warehouse=s.wh, to_warehouse=wh2, date=day2)
        cnt = s.doc("count", [(p, 11)], date=day2)  # 主仓此时 10+6-4-3 = 9 -> 盘盈 +2
        # 保留一张真实的销售 2 件（成本 10），其余全部反审核
        s.act(cnt, "unapprove")
        s.act(tr, "unapprove")
        s.act(sale, "unapprove")
        s.act(buy, "unapprove")

        # 带企业级尾差 fix 的高价进退：先审核再反审核
        pr = s.doc("purchase_return", [(p, 9, 8)], party=v, date=day2)
        s.act(pr, "unapprove")

        # 真实保留 1 张销售 2 件
        s.doc("sale", [(p, 2, 10)], party=c, date=day2)

        rep_p = s.get("/reports/inventory", since=day2, until=day2, group="product")
        rep_k = s.get("/reports/inventory", since=day2, until=day2, group="kind")
        self.assert_summary_reconciles(rep_p, rep_k, has_cost=True)

        self.assertEqual(rep_p["count"], 1)
        r = rep_p["rows"][0]
        self.assertEqual([D(r[k]) for k in ("open_qty", "in_qty", "out_qty", "adjust_qty", "close_qty")], [10, 0, 2, 0, 8])
        self.assertEqual([D(r[k]) for k in ("open_amount", "in_amount", "out_amount", "adjust_amount", "close_amount")], [50, 0, 10, 0, 40])

        # 按来源只剩销售单 1 张，被反审核的进货/调拨/盘点/进退/尾差全部归零不出现
        self.assertEqual([x["kind"] for x in rep_k["rows"]], ["sale"])
        self.assertEqual((rep_k["rows"][0]["docs"], D(rep_k["rows"][0]["out_qty"]), D(rep_k["rows"][0]["out_amount"])), (1, 2, 10))
        check(self, s.id)

    def test_warehouse_scope_stock_warehouses_and_fix_boundary(self):
        """限仓账号与按单仓筛选都不含企业级尾差 fix；调拨只计可见仓的一侧；stock_warehouses 空列表与 None 区分。"""
        s = Shop("限仓边界")
        wh2 = s.warehouse("分仓")
        p, c, v = s.product("红茶", buy_price="5"), s.party("customer"), s.party("supplier")
        day1 = (dt.date.fromisoformat(s.today) - dt.timedelta(days=1)).isoformat()
        day2 = s.today

        # 主仓期初 10@5=50；本期：调拨 4 到分仓（成本 20），分仓卖 1（成本 5），主仓高价进退 5@8=40 触发企业尾差 fix
        # 主仓 10-4-5=1，分仓 4-1=3，全公司 4 件，原账面 50-5-40=5，仍为正故不会负；改为进退 6@10=60 使全公司账面转负触发 fix
        # 重算：主仓 10-4=6，主仓高价进退 5@12=60 -> 全公司 qty=4-1+1=4, value=50-5-60=-15 < 0 -> settle(guide=5) 调到 20，fix = +35!
        s.doc("stock_in", [(p, 10, 5)], reason="opening", warehouse=s.wh, date=day1)
        s.doc("transfer", [(p, 4)], warehouse=s.wh, to_warehouse=wh2, date=day2)
        s.doc("sale", [(p, 1, 10)], party=c, warehouse=wh2, date=day2)
        s.doc("purchase_return", [(p, 5, 12)], party=v, warehouse=s.wh, date=day2)

        # 老板看全公司：包含企业尾差 fix=+35，期末金额 = product_cost.value (20)
        boss_all = s.get("/reports/inventory", since=day2, until=day2, group="product")
        boss_all_k = s.get("/reports/inventory", since=day2, until=day2, group="kind")
        self.assertTrue(boss_all["includes_fix"])
        self.assert_summary_reconciles(boss_all, boss_all_k, has_cost=True)
        self.assertEqual((D(boss_all["close_qty"]), D(boss_all["close_amount"])), s.stock(p)[:2])
        self.assertIn("fix", {r["kind"] for r in boss_all_k["rows"]})

        # 老板按单仓筛选主仓或分仓：不含 fix，仅各自仓库流水
        boss_wh1 = s.get("/reports/inventory", since=day2, until=day2, warehouse=s.wh, group="product")
        boss_wh1_k = s.get("/reports/inventory", since=day2, until=day2, warehouse=s.wh, group="kind")
        self.assertFalse(boss_wh1["includes_fix"])
        self.assert_summary_reconciles(boss_wh1, boss_wh1_k, has_cost=True)
        self.assertNotIn("fix", {r["kind"] for r in boss_wh1_k["rows"]})
        self.assertEqual([D(boss_wh1["rows"][0][k]) for k in ("open_qty", "in_qty", "out_qty", "adjust_qty", "close_qty")], [10, 0, 9, 0, 1])

        boss_wh2 = s.get("/reports/inventory", since=day2, until=day2, warehouse=wh2, group="product")
        boss_wh2_k = s.get("/reports/inventory", since=day2, until=day2, warehouse=wh2, group="kind")
        self.assertFalse(boss_wh2["includes_fix"])
        self.assert_summary_reconciles(boss_wh2, boss_wh2_k, has_cost=True)
        self.assertNotIn("fix", {r["kind"] for r in boss_wh2_k["rows"]})
        self.assertEqual([D(boss_wh2["rows"][0][k]) for k in ("open_qty", "in_qty", "out_qty", "adjust_qty", "close_qty")], [0, 4, 1, 0, 3])
        self.assertEqual([D(boss_wh2["rows"][0][k]) for k in ("open_amount", "in_amount", "out_amount", "adjust_amount", "close_amount")], [0, 20, 5, 0, 15])

        # 限仓财务（仅授权分仓 wh2）：看不到主仓和全局尾差 fix，也看不到主仓筛选结果
        fin_wh2 = s.staff("finance", warehouses=[wh2])
        got_p = fin_wh2.get("/reports/inventory", since=day2, until=day2, group="product")
        got_k = fin_wh2.get("/reports/inventory", since=day2, until=day2, group="kind")
        self.assertFalse(got_p["includes_fix"])
        self.assert_summary_reconciles(got_p, got_k, has_cost=True)
        self.assertEqual(got_p["rows"], boss_wh2["rows"])
        self.assertEqual(got_k["rows"], boss_wh2_k["rows"])
        # 指定越权仓库 wh1 返回空，不泄漏主仓数据
        cross_wh = fin_wh2.get("/reports/inventory", since=day2, until=day2, warehouse=s.wh, group="product")
        self.assertEqual((cross_wh["count"], cross_wh["rows"], D(cross_wh["close_qty"]), D(cross_wh["close_amount"])), (0, [], 0, 0))

        # 直接验证 getattr(w, 'stock_warehouses', w.warehouses) 以及空列表 [] != None
        import asyncpg
        from erp import db as erp_db
        from erp import inventory_flow

        async def run_scope_check():
            conn = await asyncpg.connect(DB.url("erp_app", "biz0"))
            try:
                await erp_db._prepare(conn)
                async with conn.transaction():
                    me = await conn.fetchrow("SELECT * FROM enter($1, $2)", s.id, s.account)
                    real_w = erp_db.Work(conn, s.id, s.account, dict(me) | {"seats": 5, "expires": dt.date(2099, 1, 1)})

                    # 普通货单可用两个仓，库存范围进一步限制到分仓。
                    w_sw = copy(real_w)
                    w_sw.warehouses = [s.wh, wh2]
                    w_sw.stock_warehouses = [wh2]
                    res_sw = await inventory_flow.inventory(w_sw, since=dt.date.fromisoformat(day2), until=dt.date.fromisoformat(day2))
                    self.assertFalse(res_sw["includes_fix"])
                    self.assertEqual((D(res_sw["close_qty"]), D(res_sw["close_amount"])), (3, 15))

                    # stock_warehouses = []（空列表与 None 不同）：零可见仓、零结果、不含 fix
                    w_empty = copy(real_w)
                    w_empty.stock_warehouses = []
                    res_empty = await inventory_flow.inventory(w_empty, since=dt.date.fromisoformat(day2), until=dt.date.fromisoformat(day2))
                    self.assertFalse(res_empty["includes_fix"])
                    self.assertEqual((res_empty["count"], res_empty["rows"], D(res_empty["close_qty"]), D(res_empty["close_amount"])), (0, [], 0, 0))
            finally:
                await conn.close()

        asyncio.run(run_scope_check())
        check(self, s.id)

    def test_permissions_no_cost_own_only_and_cross_company(self):
        """校验 report.view + stock.view、禁成本不返回金额与 fix、仅本人拒绝、跨企业隔离和参数校验。"""
        a, b = Shop("甲贸易"), Shop("乙商行")
        pa, ca, va = a.product("甲矿泉水", buy_price="4"), a.party("customer"), a.party("supplier")
        pb, cb, vb = b.product("乙饼干", buy_price="6"), b.party("customer"), b.party("supplier")
        a.doc("purchase", [(pa, 10, 5)], party=va)
        a.doc("purchase_return", [(pa, 9, 8)], party=va)  # 触发 fix=+27
        a.doc("sale", [(pa, 1, 10)], party=ca)
        b.doc("purchase", [(pb, 20, 6)], party=vb)
        b.doc("sale", [(pb, 3, 12)], party=cb)
        day = {"since": a.today, "until": a.today}

        # 未登录拒绝
        self.refused(401, "请先登录", Client().get, "/reports/inventory", **day)

        # 无 report.view（如仓管、采购）拒绝
        for role in ("keeper", "buyer"):
            who = a.staff(role)
            self.refused(403, "查看报表", who.get, "/reports/inventory", **day)
            a.put(f"/members/{who.account}", {"name": role, "role": role, "active": False})

        # 有 report.view 但无 stock.view 拒绝
        no_stock = a.staff("sales", perms=["report.view", "sale.view"], see_cost=True, own_only=False)
        self.refused(403, "查看库存", no_stock.get, "/reports/inventory", **day)
        a.put(f"/members/{no_stock.account}", {"name": "no_stock", "role": "sales", "active": False})

        # 仅本人岗位即使拥有 report.view + stock.view + see_cost 也拒绝
        own_only = a.staff("sales", perms=["report.view", "stock.view", "sale.view"], see_cost=True, own_only=True)
        self.refused(403, "只能看自己经手的", own_only.get, "/reports/inventory", **day)
        a.put(f"/members/{own_only.account}", {"name": "own", "role": "sales", "active": False})

        # 禁成本（店长：有 report.view + stock.view，see_cost=False）：可见数量，不返回任何金额字段且不出现 fix
        mgr = a.staff("manager")
        mp = mgr.get("/reports/inventory", group="product", **day)
        mk = mgr.get("/reports/inventory", group="kind", **day)
        self.assertFalse(all_keys(mp) & SECRET_KEYS, all_keys(mp) & SECRET_KEYS)
        self.assertFalse(all_keys(mk) & SECRET_KEYS, all_keys(mk) & SECRET_KEYS)
        self.assertNotIn("fix", {r["kind"] for r in mk["rows"]})
        self.assert_summary_reconciles(mp, mk, has_cost=False)
        self.assertEqual([D(mp["rows"][0][k]) for k in ("open_qty", "in_qty", "out_qty", "adjust_qty", "close_qty")], [0, 10, 10, 0, 0])

        # 停用后立即拒绝
        a.put(f"/members/{mgr.account}", {"name": "manager", "role": "manager", "active": False})
        self.refused(403, "已停用", mgr.get, "/reports/inventory", **day)

        # 跨企业隔离：甲企业查不到乙企业商品，传入乙企业商品或仓库 ID 返回空
        rep_a = a.get("/reports/inventory", **day)
        self.assertEqual([r["id"] for r in rep_a["rows"]], [pa])
        self.assertNotIn("乙饼干", str(rep_a))
        self.assertEqual(a.get("/reports/inventory", product=pb, **day)["count"], 0)
        self.assertEqual(a.get("/reports/inventory", warehouse=b.wh, **day)["count"], 0)

        # 非法参数校验
        self.refused(422, "没有填", a.get, "/reports/inventory", since=a.today)
        self.refused(422, "没有填", a.get, "/reports/inventory", until=a.today)
        self.refused(422, "", a.get, "/reports/inventory", group="bad", **day)
        later = (dt.date.fromisoformat(a.today) + dt.timedelta(days=1)).isoformat()
        self.refused(422, "开始日期", a.get, "/reports/inventory", since=later, until=a.today)
        check(self, a.id)
        check(self, b.id)

    def test_pagination_and_filters(self):
        """服务端分页与全期间汇总口径一致；支持按关键词 q、商品 product 与分页翻页。"""
        s = Shop("分页筛选")
        c, v = s.party("customer"), s.party("supplier")
        day1 = (dt.date.fromisoformat(s.today) - dt.timedelta(days=1)).isoformat()
        day2 = s.today
        prods = [s.product(f"测试饮料{i}", code=f"DRK0{i}", buy_price=str(i + 1)) for i in range(1, 8)]
        for i, p in enumerate(prods, 1):
            s.doc("stock_in", [(p, i, i)], reason="opening", date=day1)
            s.doc("purchase", [(p, 2, i + 1)], party=v, date=day2)
            s.doc("sale", [(p, 1, i + 5)], party=c, date=day2)
            if i == 1:
                s.doc("stock_out", [(p, 1)], reason="loss", date=day2)
                s.doc("count", [(p, i + 2)], date=day2)

        # 分页：size=3 -> 3 + 3 + 1 = 7，无重复，每页顶部汇总等于全量 7 个商品合计
        pages = [s.get("/reports/inventory", since=day2, until=day2, group="product", page=n, size=3) for n in (1, 2, 3)]
        self.assertEqual([len(p["rows"]) for p in pages], [3, 3, 1])
        self.assertTrue(all(p["count"] == 7 for p in pages))
        seen = [r["id"] for p in pages for r in p["rows"]]
        self.assertEqual(len(seen), 7)
        self.assertEqual(set(seen), set(prods))

        for fld in ("open_qty", "in_qty", "out_qty", "adjust_qty", "close_qty", "open_amount", "in_amount", "out_amount", "adjust_amount", "close_amount"):
            full_sum = sum((D(r[fld]) for p in pages for r in p["rows"]), D(0))
            for p in pages:
                self.assertEqual(D(p[fld]), full_sum, fld)

        # 按来源分页：size=2，每页全期间汇总不变
        kp1 = s.get("/reports/inventory", since=day2, until=day2, group="kind", page=1, size=2)
        kp2 = s.get("/reports/inventory", since=day2, until=day2, group="kind", page=2, size=2)
        self.assertEqual(kp1["count"], 4)  # purchase, sale, stock_out, count
        self.assertEqual((len(kp1["rows"]), len(kp2["rows"])), (2, 2))
        self.assertEqual(len({r["kind"] for r in kp1["rows"] + kp2["rows"]}), 4)
        self.assertEqual(D(kp1["close_amount"]), D(kp2["close_amount"]))
        self.assertEqual(D(kp1["close_amount"]), D(pages[0]["close_amount"]))

        # 按关键词 q 和按单商品 product 筛选：行与汇总同步缩小
        by_q = s.get("/reports/inventory", since=day2, until=day2, q="DRK03", group="product")
        self.assertEqual([r["id"] for r in by_q["rows"]], [prods[2]])
        self.assertEqual(D(by_q["close_qty"]), D(by_q["rows"][0]["close_qty"]))

        by_prod = s.get("/reports/inventory", since=day2, until=day2, product=prods[0], group="kind")
        self.assertEqual(by_prod["count"], 4)
        self.assertEqual(D(by_prod["close_qty"]), D(s.stock(prods[0])[0]))
        self.assertEqual(D(by_prod["close_amount"]), D(s.stock(prods[0])[1]))
        check(self, s.id)

    def test_negative_stock_fix_reapprove_and_moves_cost_contract(self):
        """负库存补货产生负尾差 fix、反审核再重审不重复计单、空期间及 /stock/moves 成本权限口径。"""
        s = Shop("负库存与重审")
        p, c, v = s.product("汽水", buy_price="4"), s.party("customer"), s.party("supplier")
        s.put("/settings", {"allow_negative": True})
        # 先卖 3 件（估成本 -12），再进 10@5=50 -> 剩 7 件应值 35，负尾差 fix = -3
        s.doc("sale", [(p, 3, 10)], party=c)
        buy = s.doc("purchase", [(p, 10, 5)], party=v)
        rep_p = s.get("/reports/inventory", since=s.today, until=s.today, group="product")
        rep_k = s.get("/reports/inventory", since=s.today, until=s.today, group="kind")
        self.assert_summary_reconciles(rep_p, rep_k, has_cost=True)
        self.assertEqual((D(rep_p["adjust_qty"]), D(rep_p["adjust_amount"])), (0, -3))
        self.assertEqual((D(rep_p["close_qty"]), D(rep_p["close_amount"])), s.stock(p)[:2])
        self.assertEqual(D(next(r for r in rep_k["rows"] if r["kind"] == "fix")["adjust_amount"]), -3)

        # 反审核再重审同一张进货单：docs 仍为 1，尾差和金额不重复累计
        s.act(buy, "unapprove")
        s.act(buy, "approve")
        rep_k2 = s.get("/reports/inventory", since=s.today, until=s.today, group="kind")
        self.assertEqual(next(r for r in rep_k2["rows"] if r["kind"] == "purchase")["docs"], 1)
        self.assertEqual((D(rep_k2["close_qty"]), D(rep_k2["close_amount"])), (7, 35))

        # 空期间返回全零且无行
        empty = s.get("/reports/inventory", since="2020-01-01", until="2020-01-31", group="product")
        self.assertEqual((empty["count"], empty["rows"], D(empty["close_qty"]), D(empty["close_amount"])), (0, [], 0, 0))

        # /stock/moves：有成本权限含 cost，无成本权限不返回 cost 键（而非 0）
        boss_moves = s.get("/stock/moves", product=p)["rows"]
        self.assertTrue(all("cost" in m for m in boss_moves))
        mgr = s.staff("manager")
        mgr_moves = mgr.get("/stock/moves", product=p)["rows"]
        self.assertTrue(mgr_moves)
        self.assertTrue(all("cost" not in m for m in mgr_moves))
        check(self, s.id)


if __name__ == "__main__":
    unittest.main()


class RetailFlow(unittest.TestCase):
    def test_exchange_source_and_void(self):
        import uuid
        s = Shop()
        s.put("/settings", {"points_rate": "1"})
        c = s.party(name="老顾客")
        p = s.product("赠品", retail_price="9", opening=[dict(warehouse=s.wh, qty=8, price=3)])
        s.post("/retail/checkout", dict(key=uuid.uuid4().hex, type="sale", party=c, warehouse=s.wh,
               lines=[dict(product=p, qty=2, price=9)], paid=18))
        ref = s.post("/exchanges", dict(key=uuid.uuid4().hex, party=c, warehouse=s.wh, approve=True,
                     lines=[dict(product=p, qty=2, unit_points=5)]))["id"]
        day = dict(since=s.today, until=s.today)
        rows = {x["kind"]: x for x in s.get("/reports/inventory", group="kind", **day)["rows"]}
        self.assertEqual(set(rows), {"exchange", "retail", "opening"})
        self.assertEqual((D(rows["exchange"]["out_qty"]), D(rows["exchange"]["out_amount"])), (2, 6))
        moves = s.get("/stock/moves", source="exchange", **day)["rows"]
        self.assertEqual([(r["doc"], r["party_name"], D(r["cost"])) for r in moves], [(ref, "老顾客", -6)])
        can = s.get(f"/docs/{ref}")["can"]
        self.assertTrue(can["exchange"])
        self.assertFalse(can["void"] or can["unapprove"])
        keeper = s.staff("keeper", perms=["stock.view", "stock.edit"])
        self.assertIsNone(keeper.get("/stock/moves", source="exchange", **day)["rows"][0]["party_name"])
        self.assertFalse(keeper.get(f"/docs/{ref}")["can"]["exchange"])
        s.post(f"/exchanges/{ref}/act", {"do": "unapprove"})
        self.assertFalse(s.get(f"/docs/{ref}")["can"]["approve"])
        s.post(f"/exchanges/{ref}/act", {"do": "approve"})
        s.post(f"/exchanges/{ref}/act", {"do": "void"})
        after = s.get("/reports/inventory", group="kind", **day)
        self.assertNotIn("exchange", [x["kind"] for x in after["rows"]])
        self.assertEqual((D(after["close_qty"]), D(after["close_amount"])), (6, 18))
        history = s.get("/stock/moves", source="exchange", **day)["rows"]
        self.assertEqual((len(history), sum(D(r["qty"]) for r in history)), (4, 0))
        check(self, s.id)

    def test_source_drilldown_separates_retail_and_wholesale(self):
        import uuid
        s = Shop()
        p = s.product("矿泉水", retail_price="8", opening=[dict(warehouse=s.wh, qty=10, price=3)])
        c = s.party(name="会员")
        s.doc("sale", [(p, 1, 8)], party=c)
        sale = s.post("/retail/checkout", dict(key=uuid.uuid4().hex, type="sale", party=c, warehouse=s.wh,
                      lines=[dict(product=p, qty=3, price=8)], paid=24))
        s.post("/retail/return", dict(key=uuid.uuid4().hex, src=sale["id"], lines=[dict(src_line=1, qty=1)]))
        query = dict(since=s.today, until=s.today, warehouse=s.wh, product_q="矿泉")
        report = s.get("/reports/inventory", since=s.today, until=s.today, warehouse=s.wh, group="kind", q="矿泉")
        kinds = {x["kind"]: x for x in report["rows"]}
        self.assertEqual(set(kinds), {"opening", "sale", "retail", "retail_return"})
        self.assertEqual((D(report["close_qty"]), D(report["close_amount"])), (7, 21))
        for source, expected in [("opening", 10), ("sale", -1), ("retail", -3), ("retail_return", 1)]:
            result = s.get("/stock/moves", source=source, **query)
            self.assertEqual(result["count"], 1)
            line = result["rows"][0]
            self.assertEqual(line["source"], source)
            self.assertEqual(line["name"], kinds[source]["name"])
            self.assertEqual(D(line["qty"]), expected)
            self.assertEqual(D(line["cost"]), expected*3)
        self.assertEqual(s.get("/stock/moves", kind="sale", **query)["count"], 2)
        self.assertEqual(s.get("/stock/moves", source="sale", product_q="果汁")["count"], 0)
        restricted = s.staff("sales")
        detail = restricted.get("/stock/moves", source="retail", **query)["rows"][0]
        self.assertNotIn("cost", detail)
        self.assertIsNone(detail["party_name"])
        self.assertIsNone(detail["doc"])
