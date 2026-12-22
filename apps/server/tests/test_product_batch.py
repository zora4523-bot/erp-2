"""商品批量操作（W009）：筛选多选、分类移动、启停、逐仓零库存停用、基本单位调价、权限、版本冲突、幂等与并发锁序。"""
import asyncio
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor

import asyncpg

from .support import CHECKS, DB, D, Client, Fail, Shop, check, rows
from erp.move import copy, move, restore  # noqa: E402

SECRET = {"cost", "buy_price", "value", "last", "profit", "gross", "stock_value", "all_value"}


def all_keys(x) -> set[str]:
    if isinstance(x, dict):
        return set(x) | {k for v in x.values() for k in all_keys(v)}
    return {k for v in x for k in all_keys(v)} if isinstance(x, list) else set()


class ProductBatchTest(unittest.TestCase):
    def refused(self, status, words, fn, *a, **k):
        with self.assertRaises(Fail) as e:
            fn(*a, **k)
        self.assertEqual(e.exception.status, status, e.exception)
        if words:
            self.assertIn(words, e.exception.body["error"])
        return e.exception

    def item_refs(self, shop: Shop, *pids: int) -> list[dict]:
        out = []
        for pid in pids:
            p = shop.get(f"/products/{pid}")
            out.append({"id": pid, "version": p["version"]})
        return out

    def setup_synthetic_shop(self) -> Shop:
        """真实合成账套：多分类、多仓库、多单位、套餐、草稿单与未履约订单。"""
        s = Shop("批量商品合成账套")
        s.put("/settings", {"allow_negative": True})
        s.wh2 = s.warehouse("二号分仓")
        s.cat1 = s.post("/categories", {"name": "饮品"})["id"]
        s.cat2 = s.post("/categories", {"name": "零食"})["id"]
        s.supplier = s.party("supplier", "合成供货商")
        s.buyer = s.party("customer", "合成客户")

        # p_zero: 买过又卖完，逐仓库存为 0，符合零库存停用
        s.p_zero = s.product(
            "零库苏打水", code="PB001", spec="330ml", category=s.cat1, brand="冰泉",
            unit="瓶", barcode="698000000001", buy_price="2.5", trade_price="10", retail_price="12", min_price="8",
            units=[{"name": "箱", "factor": "12", "barcode": "698000000101", "buy_price": "28", "trade_price": "110", "retail_price": "130"}],
        )
        s.doc("purchase", [(s.p_zero, 10, "2.5")], party=s.supplier)
        s.doc("sale", [(s.p_zero, 10, "10")], party=s.buyer)

        # p_offset: 主仓 +5、二号分仓 -5，合计库存 = 0 但逐仓非零！绝对不能停用
        s.p_offset = s.product(
            "跨仓对冲饮料", code="PB002", spec="500ml", category=s.cat1, brand="冰泉",
            unit="瓶", barcode="698000000002", buy_price="3", trade_price="15", retail_price="18", min_price="12",
        )
        s.doc("purchase", [(s.p_offset, 5, "3")], party=s.supplier, warehouse=s.wh)
        s.doc("sale", [(s.p_offset, 5, "15")], party=s.buyer, warehouse=s.wh2)

        # p_stock: 有正向库存
        s.p_stock = s.product(
            "在库薯片", code="PB003", spec="90g", category=s.cat2, brand="乐脆",
            unit="袋", barcode="698000000003", buy_price="4", trade_price="20", retail_price="25", min_price="16", low_stock="50",
        )
        s.doc("purchase", [(s.p_stock, 20, "4")], party=s.supplier)

        # p_off: 已停用商品
        s.p_off = s.product(
            "停用饼干", code="PB004", spec="200g", category=None, unit="盒",
            buy_price="5", trade_price="12", retail_price="15", min_price="10", active=False,
        )

        # p_zero_price: 批发价/零售价为 0（用于按比例调价校验）
        s.p_zero_price = s.product(
            "未定价新品", code="PB005", spec="1件", category=None, unit="件",
            buy_price="6", trade_price="0", retail_price="0", min_price="0",
        )
        return s

    def test_list_filters_and_no_cost_leak(self):
        """独立多选查询：筛选条件、逐仓零库存口径、版本返回，且绝不泄露进价/成本。"""
        s = self.setup_synthetic_shop()

        # 给 p_zero 加一个已停用套餐（不应拦截），另建 p_kit 挂在启用套餐中（应拦截）
        p_kit = s.product("套餐子件", code="PB006", category=s.cat1, unit="瓶", trade_price="8", retail_price="10", min_price="5")
        kit_active = s.post("/product-kits", {
            "name": "启用组合", "trade_price": "16", "retail_price": "20",
            "items": [{"product": p_kit, "qty": "2"}],
        })["id"]
        self.assertTrue(kit_active)
        kit_off = s.post("/product-kits", {
            "name": "停用组合", "trade_price": "20", "retail_price": "24", "active": False,
            "items": [{"product": s.p_zero, "qty": "2"}],
        })["id"]
        self.assertTrue(kit_off)

        # 另建 p_draft 挂草稿单，p_order 挂未履约销售订单
        p_draft = s.product("草稿占用商品", code="PB007", category=s.cat1, unit="瓶", trade_price="10", retail_price="12")
        s.doc("sale", [(p_draft, 2, "10")], party=s.buyer, approve=False)
        p_order = s.product("订单占用商品", code="PB008", category=s.cat1, unit="瓶", trade_price="10", retail_price="12")
        s.doc("sale_order", [(p_order, 5, "10")], party=s.buyer, approve=True)

        all_res = s.get("/products/batch/items", size=100)
        self.assertFalse(all_keys(all_res) & SECRET)
        self.assertTrue(all_res["can_price"])
        by_id = {r["id"]: r for r in all_res["rows"]}
        self.assertEqual(len(by_id), 8)
        for r in all_res["rows"]:
            self.assertGreaterEqual(r["version"], 1)

        # 关键校验：p_offset 合计为 0，但逐仓非零（主仓 +5、二号分仓 -5），不可停用
        offset_row = by_id[s.p_offset]
        self.assertEqual(D(offset_row["stock"]), D("0"))
        self.assertFalse(offset_row["all_warehouses_zero"])
        self.assertFalse(offset_row["can_disable"])
        self.assertEqual(len(offset_row["nonzero_warehouses"]), 2)

        # 关键校验：p_zero 逐仓为 0 且只有停用套餐，可停用
        zero_row = by_id[s.p_zero]
        self.assertTrue(zero_row["all_warehouses_zero"])
        self.assertTrue(zero_row["can_disable"])
        self.assertEqual(zero_row["active_kits"], [])
        self.assertEqual(zero_row["open_docs"], [])

        # 套餐/草稿/未履约订单均不可停用
        self.assertFalse(by_id[p_kit]["can_disable"])
        self.assertEqual(len(by_id[p_kit]["active_kits"]), 1)
        self.assertFalse(by_id[p_draft]["can_disable"])
        self.assertEqual(len(by_id[p_draft]["open_docs"]), 1)
        self.assertFalse(by_id[p_order]["can_disable"])
        self.assertEqual(len(by_id[p_order]["open_docs"]), 1)

        # 筛选核对
        self.assertEqual({r["id"] for r in s.get("/products/batch/items", q="LKSD")["rows"]}, {s.p_zero})
        self.assertEqual({r["id"] for r in s.get("/products/batch/items", q="698000000002")["rows"]}, {s.p_offset})
        self.assertEqual({r["id"] for r in s.get("/products/batch/items", category=s.cat2)["rows"]}, {s.p_stock})
        self.assertEqual({r["id"] for r in s.get("/products/batch/items", uncategorized="true")["rows"]}, {s.p_off, s.p_zero_price})
        self.assertEqual({r["id"] for r in s.get("/products/batch/items", status="inactive")["rows"]}, {s.p_off})
        self.assertNotIn(s.p_off, {r["id"] for r in s.get("/products/batch/items", status="active")["rows"]})

        # stock=zero 必须是逐仓为零，绝不包含 p_offset！
        zero_ids = {r["id"] for r in s.get("/products/batch/items", stock="zero")["rows"]}
        self.assertIn(s.p_zero, zero_ids)
        self.assertNotIn(s.p_offset, zero_ids)
        self.assertNotIn(s.p_stock, zero_ids)

        # stock=nonzero 必须包含 p_offset 和 p_stock
        nonzero_ids = {r["id"] for r in s.get("/products/batch/items", stock="nonzero")["rows"]}
        self.assertEqual(nonzero_ids, {s.p_offset, s.p_stock})

        # stock=minus 必须包含 p_offset（二号分仓 -5）
        minus_ids = {r["id"] for r in s.get("/products/batch/items", stock="minus")["rows"]}
        self.assertEqual(minus_ids, {s.p_offset})

        # stock=low 必须包含 p_stock (20 < 50)
        low_ids = {r["id"] for r in s.get("/products/batch/items", stock="low")["rows"]}
        self.assertEqual(low_ids, {s.p_stock})

        # eligible_disable=true 只包含真正可零库存停用的在用商品
        elig_ids = {r["id"] for r in s.get("/products/batch/items", eligible_disable="true")["rows"]}
        self.assertEqual(elig_ids, {s.p_zero, s.p_zero_price})
        check(self, s.id)

    def test_category_enable_and_zero_stock_disable_flow(self):
        """批量移动分类（含清空为未分类）、零库存停用（保留历史）、批量启用与审计日志。"""
        s = self.setup_synthetic_shop()

        # 1. 批量移动分类：p_zero (cat1->cat2), p_stock (cat2->cat2 无变更), p_off (None->cat2)
        refs = self.item_refs(s, s.p_zero, s.p_stock, s.p_off)
        prev = s.post("/products/batch/preview", {"action": "category", "category": s.cat2, "items": refs})
        self.assertTrue(prev["can_apply"])
        self.assertEqual(prev["summary"], {"total": 3, "ready": 2, "unchanged": 1, "blocked": 0})
        pmap = {x["id"]: x for x in prev["items"]}
        self.assertEqual((pmap[s.p_zero]["old_label"], pmap[s.p_zero]["new_label"], pmap[s.p_zero]["status"]), ("饮品", "零食", "ready"))
        self.assertEqual((pmap[s.p_stock]["old_label"], pmap[s.p_stock]["new_label"], pmap[s.p_stock]["status"]), ("零食", "零食", "unchanged"))
        self.assertEqual((pmap[s.p_off]["old_label"], pmap[s.p_off]["new_label"], pmap[s.p_off]["status"]), ("未分类", "零食", "ready"))

        res = s.post("/products/batch/apply", {"key": uuid.uuid4().hex, "action": "category", "category": s.cat2, "items": refs})
        self.assertTrue(res["ok"])
        self.assertFalse(res["repeated"])
        self.assertEqual((res["updated"], res["skipped"]), (2, 1))
        self.assertEqual(s.get(f"/products/{s.p_zero}")["category"], s.cat2)
        self.assertEqual(s.get(f"/products/{s.p_off}")["category"], s.cat2)
        # 无变更项版本不递增
        self.assertEqual(s.get(f"/products/{s.p_stock}")["version"], refs[1]["version"])
        self.assertEqual(s.get(f"/products/{s.p_zero}")["version"], refs[0]["version"] + 1)

        # 清空分类为未分类（category=None）
        refs_clear = self.item_refs(s, s.p_zero)
        res_clear = s.post("/products/batch/apply", {"key": uuid.uuid4().hex, "action": "category", "category": None, "items": refs_clear})
        self.assertEqual(res_clear["updated"], 1)
        self.assertIsNone(s.get(f"/products/{s.p_zero}")["category"])

        # 2. 符合条件的零库存停用（p_zero 曾买过卖完 + 有已作废草稿 + 有已终止订单，仍应允许停用，历史单据不删）
        void_draft = s.doc("sale", [(s.p_zero, 1, "10")], party=s.buyer, approve=False)
        s.act(void_draft, "void")
        closed_ord = s.doc("sale_order", [(s.p_zero, 2, "10")], party=s.buyer, approve=True)
        s.act(closed_ord, "close")
        before_moves = rows("SELECT count(*) AS n FROM stock_move WHERE company = $1 AND product = $2", s.id, s.p_zero)[0]["n"]
        before_lines = rows("SELECT count(*) AS n FROM doc_line WHERE company = $1 AND product = $2", s.id, s.p_zero)[0]["n"]

        refs_dis = self.item_refs(s, s.p_zero, s.p_zero_price)
        prev_dis = s.post("/products/batch/preview", {"action": "disable", "items": refs_dis})
        self.assertTrue(prev_dis["can_apply"])
        self.assertEqual(prev_dis["summary"]["ready"], 2)
        res_dis = s.post("/products/batch/apply", {"key": uuid.uuid4().hex, "action": "disable", "items": refs_dis})
        self.assertEqual(res_dis["updated"], 2)
        self.assertFalse(s.get(f"/products/{s.p_zero}")["active"])
        self.assertFalse(s.get(f"/products/{s.p_zero_price}")["active"])

        # 绝不删除商品、历史单据、流水或改动进价与大单位
        p_after = s.get(f"/products/{s.p_zero}")
        self.assertEqual(D(p_after["buy_price"]), D("2.5"))
        self.assertEqual(len(p_after["units"]), 1)
        self.assertEqual(p_after["units"][0]["barcode"], "698000000101")
        self.assertEqual(rows("SELECT count(*) AS n FROM stock_move WHERE company = $1 AND product = $2", s.id, s.p_zero)[0]["n"], before_moves)
        self.assertEqual(rows("SELECT count(*) AS n FROM doc_line WHERE company = $1 AND product = $2", s.id, s.p_zero)[0]["n"], before_lines)

        # 3. 批量启用：p_zero (False->True), p_off (False->True), p_stock (True->True 无变更)
        refs_en = self.item_refs(s, s.p_zero, s.p_off, s.p_stock)
        prev_en = s.post("/products/batch/preview", {"action": "enable", "items": refs_en})
        self.assertEqual(prev_en["summary"], {"total": 3, "ready": 2, "unchanged": 1, "blocked": 0})
        res_en = s.post("/products/batch/apply", {"key": uuid.uuid4().hex, "action": "enable", "items": refs_en})
        self.assertEqual((res_en["updated"], res_en["skipped"]), (2, 1))
        self.assertTrue(s.get(f"/products/{s.p_zero}")["active"])
        self.assertTrue(s.get(f"/products/{s.p_off}")["active"])

        # 核对操作日志已记录且不含秘密标记
        logs = s.get("/logs", size=20)["rows"]
        actions = {x["action"] for x in logs}
        self.assertTrue({"批量移动分类", "批量停用商品", "批量启用商品"} <= actions)
        check(self, s.id)

    def test_disable_safety_guards_and_atomicity(self):
        """零库存停用安全拦截：逐仓库存（含合计为0的正负对冲）、在用套餐、草稿单、未履约销/采订单，整批原子回滚。"""
        s = self.setup_synthetic_shop()

        def assert_atomic_reject(bad_pid: int, code: str, words: str):
            v_good = s.get(f"/products/{s.p_zero}")["version"]
            refs = self.item_refs(s, s.p_zero, bad_pid)
            prev = s.post("/products/batch/preview", {"action": "disable", "items": refs})
            self.assertFalse(prev["can_apply"])
            self.assertEqual(prev["summary"]["blocked"], 1)
            bad_item = next(x for x in prev["items"] if x["id"] == bad_pid)
            self.assertEqual(bad_item["status"], "blocked")
            self.assertIn(code, bad_item["codes"])

            err = self.refused(409, words, s.post, "/products/batch/apply", {"key": uuid.uuid4().hex, "action": "disable", "items": refs})
            self.assertEqual(err.body.get("code"), code)
            # 整批原子性：同批合法的 p_zero 绝对不能被停用，版本也不能变！
            good_after = s.get(f"/products/{s.p_zero}")
            self.assertTrue(good_after["active"])
            self.assertEqual(good_after["version"], v_good)

        # 1. 有正库存
        assert_atomic_reject(s.p_stock, "stock", "库存")

        # 2. 逐仓非零但合计为 0（主仓 +5、二号分仓 -5）
        assert_atomic_reject(s.p_offset, "stock", "库存")

        # 3. 单仓负库存
        p_neg = s.product("负库商品", unit="瓶", trade_price="10", retail_price="12")
        s.doc("sale", [(p_neg, 3, "10")], party=s.buyer)
        assert_atomic_reject(p_neg, "stock", "库存")

        # 4. 在用套餐保护
        p_kit = s.product("套餐保护商品", unit="瓶", trade_price="10", retail_price="12")
        kid = s.post("/product-kits", {"name": "在用礼盒", "trade_price": "10", "retail_price": "12", "items": [{"product": p_kit, "qty": "1"}]})["id"]
        assert_atomic_reject(p_kit, "kit", "套餐")
        # 停用套餐后放行
        s.post(f"/product-kits/{kid}/status", {"active": False, "version": 1})
        res_ok = s.post("/products/batch/apply", {"key": uuid.uuid4().hex, "action": "disable", "items": self.item_refs(s, p_kit)})
        self.assertEqual(res_ok["updated"], 1)
        self.assertFalse(s.get(f"/products/{p_kit}")["active"])

        # 5. 草稿单保护（任意单据类型，例如草稿销售单/草稿调拨单）
        p_draft = s.product("草稿保护商品", unit="瓶", trade_price="10", retail_price="12")
        did = s.doc("transfer", [(p_draft, 1)], to_warehouse=s.wh2, approve=False)
        assert_atomic_reject(p_draft, "doc", "单据")
        s.act(did, "void")
        res_ok2 = s.post("/products/batch/apply", {"key": uuid.uuid4().hex, "action": "disable", "items": self.item_refs(s, p_draft)})
        self.assertEqual(res_ok2["updated"], 1)

        # 6. 未履约销售订单保护
        p_so = s.product("销订保护商品", unit="瓶", trade_price="10", retail_price="12")
        so_id = s.doc("sale_order", [(p_so, 4, "10")], party=s.buyer, approve=True)
        assert_atomic_reject(p_so, "doc", "单据")
        s.act(so_id, "close")
        self.assertEqual(s.post("/products/batch/apply", {"key": uuid.uuid4().hex, "action": "disable", "items": self.item_refs(s, p_so)})["updated"], 1)

        # 7. 未履约进货订单保护
        p_po = s.product("采订保护商品", unit="瓶", trade_price="10", retail_price="12")
        po_id = s.doc("purchase_order", [(p_po, 6, "5")], party=s.supplier, approve=True)
        assert_atomic_reject(p_po, "doc", "单据")
        s.act(po_id, "close")
        self.assertEqual(s.post("/products/batch/apply", {"key": uuid.uuid4().hex, "action": "disable", "items": self.item_refs(s, p_po)})["updated"], 1)

        # 8. 部分履约销售订单保护（转单一部分但仍有剩余 -> 拦截；全部履约并清零库存 -> 放行）
        p_part = s.product("部分履约商品", unit="瓶", trade_price="10", retail_price="12")
        s.doc("purchase", [(p_part, 5, "4")], party=s.supplier)
        so_part = s.doc("sale_order", [(p_part, 5, "10")], party=s.buyer, approve=True)
        turn1 = s.get(f"/docs/{so_part}/turn", to="sale")
        s.post("/docs", {
            "key": uuid.uuid4().hex, "type": "sale", "src": so_part, "party": s.buyer, "warehouse": s.wh, "approve": True,
            "lines": [{**turn1["lines"][0], "qty": "5"}],
        })
        # 5 件已全部履约且库存归 0，应放行
        self.assertEqual(s.post("/products/batch/apply", {"key": uuid.uuid4().hex, "action": "disable", "items": self.item_refs(s, p_part)})["updated"], 1)

        p_part2 = s.product("仍欠交订单商品", unit="瓶", trade_price="10", retail_price="12")
        s.doc("purchase", [(p_part2, 2, "4")], party=s.supplier)
        so_part2 = s.doc("sale_order", [(p_part2, 5, "10")], party=s.buyer, approve=True)
        turn2 = s.get(f"/docs/{so_part2}/turn", to="sale")
        s.post("/docs", {
            "key": uuid.uuid4().hex, "type": "sale", "src": so_part2, "party": s.buyer, "warehouse": s.wh, "approve": True,
            "lines": [{**turn2["lines"][0], "qty": "2"}],
        })
        # 库存已归 0（买 2 卖 2），但原订单还剩 3 件未履约 -> 必须拦截！
        self.assertEqual(s.stock(p_part2)[0], D("0"))
        assert_atomic_reject(p_part2, "doc", "单据")

        # 9. 积分兑换草稿保护
        s.put("/settings", {"points_rate": "1"})
        s.doc("purchase", [(s.p_stock, 10, "4")], party=s.supplier)
        s.post("/retail/checkout", {
            "key": uuid.uuid4().hex, "type": "sale", "warehouse": s.wh, "party": s.buyer,
            "paid": "50", "paid_fund": s.funds["现金"], "approve": True,
            "lines": [{"product": s.p_stock, "qty": "2", "price": "25"}],
        })
        p_ex = s.product("兑换草稿商品", unit="瓶", trade_price="10", retail_price="12")
        ex_id = s.post("/exchanges", {
            "key": uuid.uuid4().hex, "party": s.buyer, "warehouse": s.wh, "approve": False,
            "lines": [{"product": p_ex, "qty": "1", "unit_points": "10"}],
        })["id"]
        assert_atomic_reject(p_ex, "doc", "单据")
        s.post(f"/exchanges/{ex_id}/act", {"do": "void"})
        self.assertEqual(s.post("/products/batch/apply", {"key": uuid.uuid4().hex, "action": "disable", "items": self.item_refs(s, p_ex)})["updated"], 1)

        # 10. 全部无变更（已停用商品再停用）-> preview can_apply=False，apply 422 noop 且不写空日志
        refs_noop = self.item_refs(s, p_ex)
        prev_noop = s.post("/products/batch/preview", {"action": "disable", "items": refs_noop})
        self.assertFalse(prev_noop["can_apply"])
        self.assertEqual(prev_noop["summary"], {"total": 1, "ready": 0, "unchanged": 1, "blocked": 0})
        err_noop = self.refused(422, "无需变更", s.post, "/products/batch/apply", {"key": uuid.uuid4().hex, "action": "disable", "items": refs_noop})
        self.assertEqual(err_noop.body.get("code"), "noop")
        check(self, s.id)

    def test_price_adjust_min_price_and_cost_protection(self):
        """批量调价：直接填价与按原价比例（2位/4位）、最低售价拦截（含老板）、不动进价/成本/大单位/条码/历史单据。"""
        s = self.setup_synthetic_shop()
        # 记下基线：采购进价、库存成本、大单位定价、历史销售单价
        before_stock = s.stock(s.p_stock)
        before_zero = s.get(f"/products/{s.p_zero}")
        before_cost = rows("SELECT qty, value, last FROM product_cost WHERE company = $1 AND product = $2", s.id, s.p_stock)[0]
        before_hist = rows("SELECT price, amount FROM doc_line WHERE company = $1 AND product = $2 ORDER BY doc, n", s.id, s.p_zero)

        # 1. 直接填价：批发价改为 18.5
        refs = self.item_refs(s, s.p_zero, s.p_stock)
        prev = s.post("/products/batch/preview", {
            "action": "price", "price_field": "trade_price", "price_mode": "fixed", "price_value": "18.5", "items": refs,
        })
        self.assertTrue(prev["can_apply"])
        self.assertFalse(all_keys(prev) & SECRET)
        res = s.post("/products/batch/apply", {
            "key": uuid.uuid4().hex, "action": "price", "price_field": "trade_price", "price_mode": "fixed", "price_value": "18.5", "items": refs,
        })
        self.assertEqual(res["updated"], 2)
        self.assertEqual(D(s.get(f"/products/{s.p_zero}")["trade_price"]), D("18.5"))
        self.assertEqual(D(s.get(f"/products/{s.p_stock}")["trade_price"]), D("18.5"))
        # 零售价未变
        self.assertEqual(D(s.get(f"/products/{s.p_zero}")["retail_price"]), D("12"))

        # 2. 按原价比例调零售价：115.5% 保留 2 位 vs 4 位
        # p_zero retail=12 -> 12 * 1.155 = 13.86；p_stock retail=25 -> 25 * 1.155 = 28.875 -> scale=2 为 28.88
        refs2 = self.item_refs(s, s.p_zero, s.p_stock)
        prev2 = s.post("/products/batch/preview", {
            "action": "price", "price_field": "retail_price", "price_mode": "percent", "price_value": "115.5", "price_scale": 2, "items": refs2,
        })
        pm2 = {x["id"]: x for x in prev2["items"]}
        self.assertEqual(D(pm2[s.p_zero]["new_value"]), D("13.86"))
        self.assertEqual(D(pm2[s.p_stock]["new_value"]), D("28.88"))
        # scale=4 时保留精确 28.875
        prev4 = s.post("/products/batch/preview", {
            "action": "price", "price_field": "retail_price", "price_mode": "percent", "price_value": "115.5", "price_scale": 4, "items": refs2,
        })
        self.assertEqual(D(next(x for x in prev4["items"] if x["id"] == s.p_stock)["new_value"]), D("28.875"))
        s.post("/products/batch/apply", {
            "key": uuid.uuid4().hex, "action": "price", "price_field": "retail_price", "price_mode": "percent", "price_value": "115.5", "price_scale": 4, "items": refs2,
        })
        self.assertEqual(D(s.get(f"/products/{s.p_stock}")["retail_price"]), D("28.875"))

        # 3. 最低售价拦截（整批原子回滚，即使老板也要守住最低售价）
        # p_zero min=8, p_stock min=16；直接设批发价 15 会令 p_stock 低于最低价 16
        refs3 = self.item_refs(s, s.p_zero, s.p_stock)
        prev_low = s.post("/products/batch/preview", {
            "action": "price", "price_field": "trade_price", "price_mode": "fixed", "price_value": "15", "items": refs3,
        })
        self.assertFalse(prev_low["can_apply"])
        self.assertIn("low", next(x for x in prev_low["items"] if x["id"] == s.p_stock)["codes"])
        err = self.refused(409, "最低售价", s.post, "/products/batch/apply", {
            "key": uuid.uuid4().hex, "action": "price", "price_field": "trade_price", "price_mode": "fixed", "price_value": "15", "items": refs3,
        })
        self.assertEqual(err.body.get("code"), "low")
        # 原子性：p_zero 仍保持 18.5
        self.assertEqual(D(s.get(f"/products/{s.p_zero}")["trade_price"]), D("18.5"))

        # 按比例打 50% 跌破最低价同样整批拦截；且失败不会耗掉该 key
        fail_key = "retry-after-fix-" + uuid.uuid4().hex[:12]
        self.refused(409, "最低售价", s.post, "/products/batch/apply", {
            "key": fail_key, "action": "price", "price_field": "trade_price", "price_mode": "percent", "price_value": "50", "items": refs3,
        })
        # 刚好等于最低售价（p_stock min=16）允许通过，且可复用上次失败回滚的 key
        res_eq = s.post("/products/batch/apply", {
            "key": fail_key, "action": "price", "price_field": "trade_price", "price_mode": "fixed", "price_value": "16", "items": refs3,
        })
        self.assertEqual(res_eq["updated"], 2)
        self.assertEqual(D(s.get(f"/products/{s.p_stock}")["trade_price"]), D("16"))
        # 低 0.0001（15.9999 < 16）仍然拦截
        refs3b = self.item_refs(s, s.p_stock)
        self.refused(409, "最低售价", s.post, "/products/batch/apply", {
            "key": uuid.uuid4().hex, "action": "price", "price_field": "trade_price", "price_mode": "fixed", "price_value": "15.9999", "items": refs3b,
        })

        # 4. 原价为 0 不能按原价比例调价（整批拒绝）
        refs_zp = self.item_refs(s, s.p_zero, s.p_zero_price)
        prev_zp = s.post("/products/batch/preview", {
            "action": "price", "price_field": "trade_price", "price_mode": "percent", "price_value": "110", "items": refs_zp,
        })
        self.assertFalse(prev_zp["can_apply"])
        self.assertIn("zero_base", next(x for x in prev_zp["items"] if x["id"] == s.p_zero_price)["codes"])
        self.refused(422, "原批发价为 0", s.post, "/products/batch/apply", {
            "key": uuid.uuid4().hex, "action": "price", "price_field": "trade_price", "price_mode": "percent", "price_value": "110", "items": refs_zp,
        })

        # 5. 非法动作与禁止字段：不可删商品、不可改采购进价、不可填 0 或负数、不可重复商品
        self.refused(422, "", s.post, "/products/batch/preview", {"action": "delete", "items": refs3})
        self.refused(422, "", s.post, "/products/batch/preview", {
            "action": "price", "price_field": "buy_price", "price_mode": "fixed", "price_value": "5", "items": refs3,
        })
        self.refused(422, "", s.post, "/products/batch/preview", {
            "action": "price", "price_field": "trade_price", "price_mode": "fixed", "price_value": "0", "items": refs3,
        })
        self.refused(422, "", s.post, "/products/batch/preview", {
            "action": "category", "category": s.cat1, "items": [refs3[0], refs3[0]],
        })

        # 6. 核对进价、成本、大单位、条码、库存与历史单据丝毫未动
        after_zero = s.get(f"/products/{s.p_zero}")
        self.assertEqual(D(after_zero["buy_price"]), D(before_zero["buy_price"]))
        self.assertEqual(after_zero["unit"], before_zero["unit"])
        self.assertEqual(after_zero["barcode"], before_zero["barcode"])
        self.assertEqual(after_zero["units"], before_zero["units"])
        self.assertEqual(s.stock(s.p_stock), before_stock)
        after_cost = rows("SELECT qty, value, last FROM product_cost WHERE company = $1 AND product = $2", s.id, s.p_stock)[0]
        self.assertEqual(tuple(after_cost), tuple(before_cost))
        after_hist = rows("SELECT price, amount FROM doc_line WHERE company = $1 AND product = $2 ORDER BY doc, n", s.id, s.p_zero)
        self.assertEqual(after_hist, before_hist)
        check(self, s.id)

    def test_permissions_scope_and_cross_company_isolation(self):
        """权限与跨企业隔离：仅全范围商品管理员可用，改价单独验 price.edit，限仓/仅本人/无权/跨企均拒绝。"""
        s = self.setup_synthetic_shop()
        other = Shop("另一家企业")
        other_cat = other.post("/categories", {"name": "别家分类"})["id"]
        other_p = other.product("别家商品", trade_price="10", retail_price="12")

        # 各类岗位账号（试用企业默认 5 席位：老板 + 4 员工，通过修改同一员工权限覆盖全部范围组合，顺带验实时生效）
        admin = s.staff(role="admin")
        prod_only = s.staff(role="buyer", perms=["product.edit", "stock.view"], see_cost=False, own_only=False, warehouses=None)
        prod_price_nocost = s.staff(role="buyer", perms=["product.edit", "price.edit"], see_cost=False, own_only=False, warehouses=None)
        restricted = s.staff(role="sales")

        refs = self.item_refs(s, s.p_zero)

        def assert_denied(who: Client):
            self.refused(403, "", who.get, "/products/batch/items")
            self.refused(403, "", who.post, "/products/batch/preview", {"action": "category", "category": s.cat2, "items": refs})
            self.refused(403, "", who.post, "/products/batch/apply", {"key": uuid.uuid4().hex, "action": "category", "category": s.cat2, "items": refs})
            self.refused(403, "", who.post, "/products/batch/preview", {
                "action": "price", "price_field": "trade_price", "price_mode": "fixed", "price_value": "12", "items": refs,
            })

        # 1. 缺 product.edit（销售员、只有 price.edit 的店长）及限仓 / 空仓 / 仅本人全部拒绝
        assert_denied(restricted)
        for cfg in (
            {"name": "仅改价店长", "role": "manager", "perms": ["price.edit", "sale.view"], "see_cost": False, "own_only": False, "warehouses": None},
            {"name": "限仓采购", "role": "buyer", "perms": ["product.edit", "price.edit"], "see_cost": True, "own_only": False, "warehouses": [s.wh]},
            {"name": "空仓采购", "role": "buyer", "perms": ["product.edit", "price.edit"], "see_cost": True, "own_only": False, "warehouses": []},
            {"name": "仅本人采购", "role": "buyer", "perms": ["product.edit", "price.edit"], "see_cost": True, "own_only": True, "warehouses": None},
        ):
            s.put(f"/members/{restricted.account}", cfg)
            assert_denied(restricted)

        # 2. 有 product.edit 无 price.edit（全范围）：可查、可移动分类/启停，但改价预览与执行均 403
        lst = prod_only.get("/products/batch/items")
        self.assertFalse(lst["can_price"])
        self.assertFalse(all_keys(lst) & SECRET)
        self.refused(403, "改价", prod_only.post, "/products/batch/preview", {
            "action": "price", "price_field": "trade_price", "price_mode": "fixed", "price_value": "12", "items": refs,
        })
        self.refused(403, "改价", prod_only.post, "/products/batch/apply", {
            "key": uuid.uuid4().hex, "action": "price", "price_field": "trade_price", "price_mode": "fixed", "price_value": "12", "items": refs,
        })
        res_cat = prod_only.post("/products/batch/apply", {"key": uuid.uuid4().hex, "action": "category", "category": s.cat2, "items": refs})
        self.assertEqual(res_cat["updated"], 1)

        # 3. 有 product.edit + price.edit（无成本权、全范围）：可批量调价且不泄露进价/成本
        refs2 = self.item_refs(s, s.p_zero)
        prev_p = prod_price_nocost.post("/products/batch/preview", {
            "action": "price", "price_field": "trade_price", "price_mode": "fixed", "price_value": "11", "items": refs2,
        })
        self.assertFalse(all_keys(prev_p) & SECRET)
        res_p = prod_price_nocost.post("/products/batch/apply", {
            "key": uuid.uuid4().hex, "action": "price", "price_field": "trade_price", "price_mode": "fixed", "price_value": "11", "items": refs2,
        })
        self.assertEqual(res_p["updated"], 1)
        self.assertFalse(all_keys(res_p) & SECRET)

        # 4. 管理员可用
        refs3 = self.item_refs(s, s.p_zero)
        res_adm = admin.post("/products/batch/apply", {"key": uuid.uuid4().hex, "action": "disable", "items": refs3})
        self.assertEqual(res_adm["updated"], 1)

        # 5. 跨企业隔离：别家拿不到本企商品，也改不了本企商品或用本企分类
        self.assertNotIn(s.p_zero, {r["id"] for r in other.get("/products/batch/items")["rows"]})
        other_refs = [{"id": s.p_zero, "version": s.get(f"/products/{s.p_zero}")["version"]}]
        prev_x = other.post("/products/batch/preview", {"action": "enable", "items": other_refs})
        self.assertFalse(prev_x["can_apply"])
        self.assertIn("missing", prev_x["items"][0]["codes"])
        self.refused(404, "找不到", other.post, "/products/batch/apply", {"key": uuid.uuid4().hex, "action": "enable", "items": other_refs})
        self.assertFalse(s.get(f"/products/{s.p_zero}")["active"])
        self.refused(404, "分类", other.post, "/products/batch/apply", {
            "key": uuid.uuid4().hex, "action": "category", "category": s.cat1, "items": self.item_refs(other, other_p),
        })

        # 同一个幂等 key 在两家企业各自独立
        shared_key = "shared-batch-" + uuid.uuid4().hex[:12]
        self.assertEqual(s.post("/products/batch/apply", {"key": shared_key, "action": "enable", "items": self.item_refs(s, s.p_zero)})["updated"], 1)
        self.assertEqual(other.post("/products/batch/apply", {"key": shared_key, "action": "category", "category": other_cat, "items": self.item_refs(other, other_p)})["updated"], 1)
        check(self, s.id)
        check(self, other.id)

    def test_batch_receipt_survives_single_company_restore(self):
        s = Shop()
        pid = s.product("茶包", trade_price="20", retail_price="26")
        body = dict(key=uuid.uuid4().hex, action="price", price_field="trade_price",
                    price_mode="percent", price_value="110", items=self.item_refs(s, pid))
        before = rows("SELECT name, day, n FROM counter WHERE company=$1 ORDER BY name, day", s.id)
        self.assertFalse(s.post("/products/batch/apply", body)["repeated"])
        self.assertEqual(rows("SELECT name, day, n FROM counter WHERE company=$1 ORDER BY name, day", s.id), before)
        async def backup():
            src = await asyncpg.connect(DB.url("erp_owner", "biz0"))
            dst = await asyncpg.connect(DB.url("erp_owner", "biz1"))
            try:
                await copy(src, dst, s.id)
            finally:
                await asyncio.gather(src.close(), dst.close())

        asyncio.run(backup())
        second = dict(body, key=uuid.uuid4().hex, items=self.item_refs(s, pid))
        self.assertFalse(s.post("/products/batch/apply", second)["repeated"])
        self.assertEqual(D(s.get(f"/products/{pid}")["trade_price"]), D("24.2"))
        self.assertGreater(asyncio.run(restore(s.id, DB.url("erp_owner", "biz1"), lambda _: True)), 0)
        # 原位恢复提升了账套代次，旧请求必须被拦，重新确认后才允许查询回执。
        with self.assertRaises(Fail) as stale:
            s.post("/products/batch/apply", body)
        self.assertEqual(stale.exception.status, 409)
        s.http.headers["X-ERP-Book"] = str(s.get("/me")["company"]["generation"])
        self.assertTrue(s.post("/products/batch/apply", body)["repeated"])
        self.assertEqual(D(s.get(f"/products/{pid}")["trade_price"]), D("22"))
        self.assertEqual(rows("SELECT count(*) AS n FROM product_batch_receipt WHERE company=$1", s.id)[0]["n"], 1)
        check(self, s.id)

    def test_version_conflict_idempotency_and_concurrency(self):
        """版本冲突回滚、重复请求不重复调价、并发风暴幂等、反序并发不死锁、与审核抢锁不破坏库存停用不变量。"""
        s = self.setup_synthetic_shop()
        p1 = s.product("并发甲", unit="瓶", trade_price="10", retail_price="12", min_price="5")
        p2 = s.product("并发乙", unit="瓶", trade_price="20", retail_price="24", min_price="10")
        p3 = s.product("并发丙", unit="瓶", trade_price="30", retail_price="36", min_price="15")

        # 1. 版本冲突：预览后单品被人改过，整批拒绝（409 changed）
        refs = self.item_refs(s, p1, p2)
        s.put(f"/products/{p2}", {"name": "并发乙改名", "unit": "瓶", "trade_price": "22", "retail_price": "24", "min_price": "10", "version": refs[1]["version"]})
        err = self.refused(409, "改过", s.post, "/products/batch/apply", {
            "key": uuid.uuid4().hex, "action": "price", "price_field": "trade_price", "price_mode": "percent", "price_value": "110", "items": refs,
        })
        self.assertEqual(err.body.get("code"), "changed")
        # p1 丝毫未变
        self.assertEqual(D(s.get(f"/products/{p1}")["trade_price"]), D("10"))

        # 2. 顺序重复提交（按原价 110%）：第二次带同 key 返回 repeated=True，绝不能调成 12.1！
        refs_ok = self.item_refs(s, p1, p2)
        key1 = "idem-" + uuid.uuid4().hex[:16]
        body1 = {"key": key1, "action": "price", "price_field": "trade_price", "price_mode": "percent", "price_value": "110", "items": refs_ok}
        r1 = s.post("/products/batch/apply", body1)
        self.assertFalse(r1["repeated"])
        self.assertEqual(r1["updated"], 2)
        self.assertEqual(D(s.get(f"/products/{p1}")["trade_price"]), D("11"))
        self.assertEqual(D(s.get(f"/products/{p2}")["trade_price"]), D("24.2"))
        log_count_before = rows("SELECT count(*) AS n FROM log WHERE company = $1 AND action = '批量调整批发价'", s.id)[0]["n"]

        r2 = s.post("/products/batch/apply", body1)
        self.assertTrue(r2["repeated"])
        self.assertEqual(r2["updated"], 2)
        self.assertEqual(D(s.get(f"/products/{p1}")["trade_price"]), D("11"))
        self.assertEqual(D(s.get(f"/products/{p2}")["trade_price"]), D("24.2"))
        self.assertEqual(rows("SELECT count(*) AS n FROM log WHERE company = $1 AND action = '批量调整批发价'", s.id)[0]["n"], log_count_before)

        # 同 key 但内容变了 -> 409 repeated
        err_rep = self.refused(409, "内容不同", s.post, "/products/batch/apply", body1 | {"price_value": "120"})
        self.assertEqual(err_rep.body.get("code"), "repeated")

        # 换新 key 仍带旧版本 -> 409 changed
        self.refused(409, "改过", s.post, "/products/batch/apply", body1 | {"key": uuid.uuid4().hex})

        # 3. 并发同 key 重复提交风暴（6 线程同时发 110% 调价）：只生效一次，绝不重复叠加！
        refs_storm = self.item_refs(s, p1, p2, p3)
        storm_key = "storm-" + uuid.uuid4().hex[:16]
        storm_body = {"key": storm_key, "action": "price", "price_field": "retail_price", "price_mode": "percent", "price_value": "110", "items": refs_storm}

        def hit_storm(_):
            c = Client().login(s.phone)
            return c.post("/products/batch/apply", storm_body)

        with ThreadPoolExecutor(6) as pool:
            outs = list(pool.map(hit_storm, range(6)))
        self.assertEqual(sum(1 for x in outs if not x["repeated"]), 1)
        self.assertEqual(sum(1 for x in outs if x["repeated"]), 5)
        self.assertEqual(D(s.get(f"/products/{p1}")["retail_price"]), D("13.2"))
        self.assertEqual(D(s.get(f"/products/{p2}")["retail_price"]), D("26.4"))
        self.assertEqual(D(s.get(f"/products/{p3}")["retail_price"]), D("39.6"))

        # 4. 并发反序提交重叠商品（[p1, p2, p3] vs [p3, p2, p1]）：统一按升序加锁，不死锁，一成一拒
        refs_fwd = self.item_refs(s, p1, p2, p3)
        refs_rev = list(reversed(refs_fwd))

        def run_cat(args):
            cat_id, items = args
            c = Client().login(s.phone)
            try:
                c.post("/products/batch/apply", {"key": uuid.uuid4().hex, "action": "category", "category": cat_id, "items": items})
                return "ok"
            except Fail as e:
                return f"{e.status}:{e.body.get('code')}"

        with ThreadPoolExecutor(2) as pool:
            outcomes = list(pool.map(run_cat, [(s.cat1, refs_fwd), (s.cat2, refs_rev)]))
        self.assertEqual(sorted(outcomes), ["409:changed", "ok"])

        # 5. 并发零库存停用 vs 进货审核（锁序与 engine.py 一致，绝不死锁且绝不出现“停用商品有库存”）
        for _ in range(4):
            px = s.product(f"抢锁商品-{uuid.uuid4().hex[:4]}", unit="瓶", trade_price="10", retail_price="12")
            px_refs = self.item_refs(s, px)

            def do_disable():
                c = Client().login(s.phone)
                try:
                    c.post("/products/batch/apply", {"key": uuid.uuid4().hex, "action": "disable", "items": px_refs})
                    return "disabled"
                except Fail as e:
                    self.assertIn(e.status, (409,), e)
                    return "refused"

            def do_purchase():
                c = Client().login(s.phone)
                try:
                    s.doc("purchase", [(px, 5, "3")], party=s.supplier, who=c)
                    return "bought"
                except Fail as e:
                    self.assertIn(e.status, (409,), e)
                    return "refused"

            with ThreadPoolExecutor(2) as pool:
                f1 = pool.submit(do_disable)
                f2 = pool.submit(do_purchase)
                r_dis, r_buy = f1.result(), f2.result()
            self.assertIn(r_dis, ("disabled", "refused"))
            self.assertIn(r_buy, ("bought", "refused"))
            # 无论谁先谁后，不能既停用又有库存！
            p_now = s.get(f"/products/{px}")
            tot, _, _ = s.stock(px)
            if not p_now["active"]:
                self.assertEqual(tot, D("0"))

        # 6. 搬库到 biz1 后幂等记录仍保留，重复提交同 key 不会二次调价
        asyncio.run(move(s.id, "biz1"))
        r_after_move = s.post("/products/batch/apply", body1)
        self.assertTrue(r_after_move["repeated"])
        self.assertEqual(D(s.get(f"/products/{p1}")["trade_price"]), D("11"))
        for name, sql in CHECKS.items():
            self.assertFalse(rows(sql, s.id, db_name="biz1"), name)
        asyncio.run(move(s.id, "biz0"))
        check(self, s.id)
