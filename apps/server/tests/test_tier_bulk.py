"""客户等级批量按比例更新折扣：预览、确认写入、权限、异常回滚、并发冲突、幂等重试与成交取价。"""
import asyncio
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor

import asyncpg

from .support import DB, D, Fail, Shop, check, rows

from erp.move import copy, move, restore  # noqa: E402

SECRET = {"cost", "buy_price", "profit", "gross", "stock_value", "all_value", "last"}


def keys(x) -> set[str]:
    if isinstance(x, dict):
        return set(x) | {k for v in x.values() for k in keys(v)}
    return {k for v in x for k in keys(v)} if isinstance(x, list) else set()


def to_apply_body(preview: dict, *, key: str | None = None, allow_below_min: bool = False, rows_override=None) -> dict:
    src_rows = preview["rows"] if rows_override is None else rows_override
    return {
        "key": key or uuid.uuid4().hex,
        "tier_version": preview["tier"]["version"],
        "base": preview["base"],
        "rate": preview["rate"],
        "mode": preview["mode"],
        "allow_below_min": allow_below_min,
        "items": [
            {
                "product": r["product"],
                "product_version": r["product_version"],
                "item_version": r["item_version"],
                "old_price": r["old_price"],
                "old_mode": r["old_mode"],
                "expected_price": r["new_price"],
            }
            for r in src_rows
        ],
    }


class TierBulkDiscount(unittest.TestCase):
    def refused(self, status, words, fn, *a, **k):
        with self.assertRaises(Fail) as e:
            fn(*a, **k)
        self.assertEqual(e.exception.status, status, e.exception)
        if words:
            self.assertIn(words, e.exception.body["error"])
        return e.exception

    def setup_shop(self):
        s = Shop("等级批量折扣")
        s.p1 = s.product(
            "可乐",
            buy_price="2",
            trade_price="10",
            retail_price="12",
            min_price="7",
            units=[
                {"name": "箱", "factor": "12", "buy_price": "22"},
                {"name": "提", "factor": "2.5", "trade_price": "24"},
            ],
        )
        s.p2 = s.product("雪碧", buy_price="1.5", trade_price="5.1234", retail_price="6.7891", min_price="3")
        s.p3 = s.product("矿泉水", buy_price="0.8", trade_price="20", retail_price="25", min_price="0")
        s.p_zero = s.product("零零售价品", buy_price="1", trade_price="10", retail_price="0", min_price="0")
        s.p_tiny = s.product("极低价品", buy_price="0.0001", trade_price="0.0001", retail_price="0.0001", min_price="0")
        s.v = s.party("supplier", "总代")
        s.c1 = s.party("customer", "王记批发", level="trade")
        s.c2 = s.party("customer", "李记零售", level="retail")
        s.doc("purchase", [(s.p1, 200, "2"), (s.p2, 200, "1.5"), (s.p3, 100, "0.8")], party=s.v)
        return s

    def item_map(self, s, tier_id: int) -> dict[int, dict]:
        return {r["product"]: r for r in s.get("/customer-prices/items", tier=tier_id, size=200)["rows"]}

    def test_preview_apply_distinction_precision_modes_and_scope(self):
        s = self.setup_shop()
        t1 = s.post("/customer-prices/tiers", {"name": "金牌客户", "sort": 10})["id"]
        t2 = s.post("/customer-prices/tiers", {"name": "银牌客户", "sort": 20})["id"]
        # p1 在 t1 已有配置，p2 在 t1 未配置，p3 不在本次选中范围；t2 已有独立定价
        s.put(f"/customer-prices/tiers/{t1}/items", {"items": [{"product": s.p1, "price": "9.5", "mode": "price"}]})
        s.put(f"/customer-prices/tiers/{t2}/items", {"items": [{"product": s.p1, "price": "8.8", "mode": "price"}]})

        # 1) 以基本单位零售价为基准，四位小数百分比 85.1234%，折后单价模式
        prev = s.post(
            f"/customer-prices/tiers/{t1}/discount/preview",
            {"products": [s.p1, s.p2], "base": "retail", "rate": "85.1234", "mode": "discounted"},
        )
        self.assertFalse(keys(prev) & SECRET)
        self.assertEqual(prev["tier"]["id"], t1)
        self.assertEqual(prev["tier"]["version"], 1)
        self.assertEqual(prev["base"], "retail")
        self.assertEqual(D(prev["rate"]), D("85.1234"))
        self.assertEqual(prev["mode"], "discounted")
        self.assertTrue(prev["can_below_min"])
        self.assertEqual(
            prev["summary"],
            {
                "total": 2,
                "configured": 1,
                "unconfigured": 1,
                "create_count": 1,
                "update_count": 1,
                "unchanged_count": 0,
                "below_min_count": 0,
                "blocked_count": 0,
            },
        )
        r1, r2 = prev["rows"]
        # p1: 已有价 (9.5, price, v1) -> 12 * 85.1234 / 100 = 10.214808 -> 10.2148
        self.assertTrue(r1["configured"])
        self.assertEqual((D(r1["base_price"]), D(r1["old_price"]), r1["old_mode"], r1["item_version"]), (D("12"), D("9.5"), "price", 1))
        self.assertEqual((D(r1["new_price"]), r1["new_mode"], r1["changed"], r1["blocked"], r1["below_min"]), (D("10.2148"), "discounted", True, False, False))
        # p2: 未配置 -> 6.7891 * 85.1234 / 100 = 5.7791127494 -> 5.7791
        self.assertFalse(r2["configured"])
        self.assertIsNone(r2["old_price"])
        self.assertIsNone(r2["old_mode"])
        self.assertIsNone(r2["item_version"])
        self.assertEqual((D(r2["base_price"]), D(r2["new_price"]), r2["new_mode"], r2["changed"], r2["blocked"]), (D("6.7891"), D("5.7791"), "discounted", True, False))

        # 确认一次性写入
        res = s.post(f"/customer-prices/tiers/{t1}/discount/apply", to_apply_body(prev))
        self.assertFalse(keys(res) & SECRET)
        self.assertEqual((res["created"], res["updated"], res["unchanged"], res["total"], res["repeated"]), (1, 1, 0, 2, False))

        t1_items = self.item_map(s, t1)
        self.assertEqual((D(t1_items[s.p1]["price"]), t1_items[s.p1]["mode"], t1_items[s.p1]["version"]), (D("10.2148"), "discounted", 2))
        self.assertEqual((D(t1_items[s.p2]["price"]), t1_items[s.p2]["mode"], t1_items[s.p2]["version"]), (D("5.7791"), "discounted", 1))
        # 未选中商品 p3、其他等级 t2、客户默认价别、库存与账目均未受影响
        self.assertIsNone(t1_items[s.p3]["price"])
        t2_items = self.item_map(s, t2)
        self.assertEqual((D(t2_items[s.p1]["price"]), t2_items[s.p1]["mode"], t2_items[s.p1]["version"]), (D("8.8"), "price", 1))
        self.assertEqual(s.get(f"/parties/{s.c1}")["level"], "trade")
        self.assertEqual(s.get(f"/parties/{s.c2}")["level"], "retail")

        # 操作日志不泄漏具体商品价格
        logs = " ".join(r["detail"] for r in s.get("/logs", size=100)["rows"])
        self.assertNotIn("10.2148", logs)
        self.assertNotIn("5.7791", logs)

        # 2) 以基本单位批发价为基准，四舍五入边界 (10 * 88.1255 / 100 = 8.81255 -> 8.8126)，填为单价模式
        prev2 = s.post(
            f"/customer-prices/tiers/{t1}/discount/preview",
            {"products": [s.p1], "base": "trade", "rate": "88.1255", "mode": "price"},
        )
        self.assertEqual(D(prev2["rows"][0]["new_price"]), D("8.8126"))
        res2 = s.post(f"/customer-prices/tiers/{t1}/discount/apply", to_apply_body(prev2))
        self.assertEqual((res2["created"], res2["updated"], res2["unchanged"]), (0, 1, 0))
        self.assertEqual((D(self.item_map(s, t1)[s.p1]["price"]), self.item_map(s, t1)[s.p1]["mode"], self.item_map(s, t1)[s.p1]["version"]), (D("8.8126"), "price", 3))

        # 3) 再次按相同结果更新：识别为无变化，不自增版本；仅切换填充方式则视为更新并自增版本；100% 边界有效
        prev3 = s.post(
            f"/customer-prices/tiers/{t1}/discount/preview",
            {"products": [s.p1], "base": "trade", "rate": "88.1255", "mode": "price"},
        )
        self.assertFalse(prev3["rows"][0]["changed"])
        self.assertEqual(prev3["summary"]["unchanged_count"], 1)
        res3 = s.post(f"/customer-prices/tiers/{t1}/discount/apply", to_apply_body(prev3))
        self.assertEqual((res3["created"], res3["updated"], res3["unchanged"]), (0, 0, 1))
        self.assertEqual(self.item_map(s, t1)[s.p1]["version"], 3)

        prev3_mode = s.post(
            f"/customer-prices/tiers/{t1}/discount/preview",
            {"products": [s.p1], "base": "trade", "rate": "88.1255", "mode": "discounted"},
        )
        self.assertTrue(prev3_mode["rows"][0]["changed"])
        res3_mode = s.post(f"/customer-prices/tiers/{t1}/discount/apply", to_apply_body(prev3_mode))
        self.assertEqual((res3_mode["created"], res3_mode["updated"], res3_mode["unchanged"]), (0, 1, 0))
        self.assertEqual((D(self.item_map(s, t1)[s.p1]["price"]), self.item_map(s, t1)[s.p1]["mode"], self.item_map(s, t1)[s.p1]["version"]), (D("8.8126"), "discounted", 4))

        prev_full = s.post(
            f"/customer-prices/tiers/{t1}/discount/preview",
            {"products": [s.p1], "base": "trade", "rate": "100", "mode": "discounted"},
        )
        self.assertEqual(D(prev_full["rows"][0]["new_price"]), D("10"))
        s.post(f"/customer-prices/tiers/{t1}/discount/apply", to_apply_body(prev_full))
        self.assertEqual(D(self.item_map(s, t1)[s.p1]["price"]), D("10"))

        # 4) 参数校验拒绝：0%、负数、超 100%、超 4 位小数、空商品、重复商品、缺失 mode、非法 key
        self.refused(422, "", s.post, f"/customer-prices/tiers/{t1}/discount/preview", {"products": [s.p1], "base": "retail", "rate": "0", "mode": "price"})
        self.refused(422, "", s.post, f"/customer-prices/tiers/{t1}/discount/preview", {"products": [s.p1], "base": "retail", "rate": "-5", "mode": "price"})
        self.refused(422, "", s.post, f"/customer-prices/tiers/{t1}/discount/preview", {"products": [s.p1], "base": "retail", "rate": "100.0001", "mode": "price"})
        self.refused(422, "4 位小数", s.post, f"/customer-prices/tiers/{t1}/discount/preview", {"products": [s.p1], "base": "retail", "rate": "85.12345", "mode": "price"})
        self.refused(422, "", s.post, f"/customer-prices/tiers/{t1}/discount/preview", {"products": [], "base": "retail", "rate": "85", "mode": "price"})
        self.refused(422, "重复", s.post, f"/customer-prices/tiers/{t1}/discount/preview", {"products": [s.p1, s.p1], "base": "retail", "rate": "85", "mode": "price"})
        self.refused(422, "", s.post, f"/customer-prices/tiers/{t1}/discount/preview", {"products": [s.p1], "base": "buy", "rate": "85", "mode": "price"})
        self.refused(422, "", s.post, f"/customer-prices/tiers/{t1}/discount/preview", {"products": [s.p1], "base": "retail", "rate": "85"})
        bad_apply = to_apply_body(prev3, key="bad:key!")
        self.refused(422, "", s.post, f"/customer-prices/tiers/{t1}/discount/apply", bad_apply)
        check(self, s.id)

    def test_sales_pricing_after_bulk_update_and_no_double_discount(self):
        s = self.setup_shop()
        sales = s.staff("sales", own_only=False)
        t_price = s.post("/customer-prices/tiers", {"name": "直降批客"})["id"]
        t_disc = s.post("/customer-prices/tiers", {"name": "折后零客"})["id"]
        s.put(f"/customer-prices/customers/{s.c1}", {"tier": t_price})
        s.put(f"/customer-prices/customers/{s.c2}", {"tier": t_disc})

        # 批发价 85% 按单价填充 -> 10 * 85% = 8.5；零售价 75% 按折后单价填充 -> 12 * 75% = 9
        p_a = s.post(f"/customer-prices/tiers/{t_price}/discount/preview", {"products": [s.p1], "base": "trade", "rate": "85", "mode": "price"})
        s.post(f"/customer-prices/tiers/{t_price}/discount/apply", to_apply_body(p_a))
        p_b = s.post(f"/customer-prices/tiers/{t_disc}/discount/preview", {"products": [s.p1], "base": "retail", "rate": "75", "mode": "discounted"})
        s.post(f"/customer-prices/tiers/{t_disc}/discount/apply", to_apply_body(p_b))

        # 适用价查询和大单位换算沿用既有成交取价
        q1 = s.get("/customer-prices/applicable", party=s.c1, product=s.p1)["rows"][0]
        self.assertEqual((q1["source"], q1["mode"], D(q1["price"]), D(q1["rate"]), D(q1["net"])), ("tier", "price", D("8.5"), 100, D("8.5")))
        self.assertEqual((D(q1["units"]["箱"]["price"]), D(q1["units"]["箱"]["rate"])), (D("102"), 100))

        q2 = s.get("/customer-prices/applicable", party=s.c2, product=s.p1)["rows"][0]
        self.assertEqual((q2["source"], q2["mode"], D(q2["price"]), D(q2["rate"]), D(q2["net"])), ("tier", "discounted", D("12"), D("75"), D("9")))
        self.assertEqual((D(q2["units"]["箱"]["price"]), D(q2["units"]["箱"]["rate"]), D(q2["units"]["箱"]["net"])), (D("144"), D("75"), D("108")))

        # 无改价权限销售员按批量更新后的等级价开单，重复打折被拒
        d1 = s.doc("sale", [{"product": s.p1, "unit": "箱", "qty": "2", "price": "102", "rate": "100"}], who=sales, party=s.c1)
        self.assertEqual(D(s.get(f"/docs/{d1}")["total"]), D("204"))
        d2 = s.doc("sale_order", [{"product": s.p1, "qty": "4", "price": "12", "rate": "75"}], who=sales, party=s.c2)
        self.assertEqual(D(s.get(f"/docs/{d2}")["total"]), D("36"))
        self.refused(403, "没有改价的权限", s.doc, "sale", [{"product": s.p1, "qty": "1", "price": "8.5", "rate": "85"}], who=sales, party=s.c1)
        self.refused(403, "没有改价的权限", s.doc, "sale", [{"product": s.p1, "qty": "1", "price": "9", "rate": "75"}], who=sales, party=s.c2)
        check(self, s.id)

    def test_atomic_rejections_inactive_zero_and_below_min(self):
        s = self.setup_shop()
        manager = s.staff("manager")
        t = s.post("/customer-prices/tiers", {"name": "校验等级"})["id"]

        # 1) 停用等级：预览和确认均被拒绝
        s.put(f"/customer-prices/tiers/{t}", {"name": "校验等级", "active": False, "version": 1})
        self.refused(409, "已停用", s.post, f"/customer-prices/tiers/{t}/discount/preview", {"products": [s.p1], "base": "retail", "rate": "90", "mode": "price"})
        s.put(f"/customer-prices/tiers/{t}", {"name": "校验等级", "active": True, "version": 2})

        # 预览时启用，确认前停用等级 -> 整批拒绝不写入
        prev_tier = s.post(f"/customer-prices/tiers/{t}/discount/preview", {"products": [s.p1], "base": "retail", "rate": "90", "mode": "price"})
        s.put(f"/customer-prices/tiers/{t}", {"name": "校验等级", "active": False, "version": 3})
        self.refused(409, "已停用", s.post, f"/customer-prices/tiers/{t}/discount/apply", to_apply_body(prev_tier))
        self.assertIsNone(self.item_map(s, t)[s.p1]["price"])
        s.put(f"/customer-prices/tiers/{t}", {"name": "校验等级", "active": True, "version": 4})

        # 2) 停用商品：预览标阻塞，提交整批失败不留一半（同批正常商品 p1 也不写入）
        p_off = s.product("停用饮料", trade_price="10", retail_price="12")
        s.put(f"/products/{p_off}", {"name": "停用饮料", "unit": "瓶", "trade_price": "10", "retail_price": "12", "active": False})
        prev_off = s.post(f"/customer-prices/tiers/{t}/discount/preview", {"products": [s.p1, p_off], "base": "retail", "rate": "90", "mode": "price"})
        self.assertEqual(prev_off["summary"]["blocked_count"], 1)
        self.assertIn("inactive", prev_off["rows"][1]["issues"])
        self.assertTrue(prev_off["rows"][1]["blocked"])
        self.refused(409, "已停用", s.post, f"/customer-prices/tiers/{t}/discount/apply", to_apply_body(prev_off))
        self.assertIsNone(self.item_map(s, t)[s.p1]["price"])

        # 3) 零基准价与折后零价：预览标阻塞，提交整批失败不留一半
        prev_zero = s.post(f"/customer-prices/tiers/{t}/discount/preview", {"products": [s.p1, s.p_zero], "base": "retail", "rate": "90", "mode": "price"})
        self.assertEqual(prev_zero["summary"]["blocked_count"], 1)
        self.assertIn("zero_base", prev_zero["rows"][1]["issues"])
        self.assertIsNone(prev_zero["rows"][1]["new_price"])
        bad_zero_body = to_apply_body(prev_zero)
        bad_zero_body["items"][1]["expected_price"] = "1"
        self.refused(422, "为 0", s.post, f"/customer-prices/tiers/{t}/discount/apply", bad_zero_body)
        self.assertIsNone(self.item_map(s, t)[s.p1]["price"])

        prev_tiny = s.post(f"/customer-prices/tiers/{t}/discount/preview", {"products": [s.p1, s.p_tiny], "base": "retail", "rate": "10", "mode": "price"})
        self.assertEqual(prev_tiny["summary"]["blocked_count"], 1)
        self.assertIn("zero_new", prev_tiny["rows"][1]["issues"])
        bad_tiny_body = to_apply_body(prev_tiny)
        bad_tiny_body["items"][1]["expected_price"] = "0.0001"
        self.refused(422, "为 0", s.post, f"/customer-prices/tiers/{t}/discount/apply", bad_tiny_body)
        self.assertIsNone(self.item_map(s, t)[s.p1]["price"])

        # 4) 低于最低售价（p1 trade=10, min=7，60% -> 6 < 7）：不可静默覆盖，无 price.low 不可强行写入
        prev_low_owner = s.post(f"/customer-prices/tiers/{t}/discount/preview", {"products": [s.p3, s.p1], "base": "trade", "rate": "60", "mode": "price"})
        self.assertTrue(prev_low_owner["can_below_min"])
        self.assertEqual(prev_low_owner["summary"]["below_min_count"], 1)
        self.assertEqual(prev_low_owner["summary"]["blocked_count"], 0)
        self.assertTrue(prev_low_owner["rows"][1]["below_min"])
        # 老板未显式确认 allow_below_min -> 409 拒绝，同批 p3 也不写入
        e_low = self.refused(409, "低于最低售价", s.post, f"/customer-prices/tiers/{t}/discount/apply", to_apply_body(prev_low_owner, allow_below_min=False))
        self.assertEqual(e_low.body.get("code"), "low")
        self.assertIsNone(self.item_map(s, t)[s.p3]["price"])
        self.assertIsNone(self.item_map(s, t)[s.p1]["price"])

        # 店长无 price.low：预览标记 blocked，默认提交 409，强行 allow_below_min=True 返回 403，均不留一半
        prev_low_mgr = manager.post(f"/customer-prices/tiers/{t}/discount/preview", {"products": [s.p3, s.p1], "base": "trade", "rate": "60", "mode": "price"})
        self.assertFalse(prev_low_mgr["can_below_min"])
        self.assertEqual(prev_low_mgr["summary"]["blocked_count"], 1)
        self.assertTrue(prev_low_mgr["rows"][1]["blocked"])
        self.refused(409, "低于最低售价", manager.post, f"/customer-prices/tiers/{t}/discount/apply", to_apply_body(prev_low_mgr, allow_below_min=False))
        self.refused(403, "低于最低售价", manager.post, f"/customer-prices/tiers/{t}/discount/apply", to_apply_body(prev_low_mgr, allow_below_min=True))
        self.assertIsNone(self.item_map(s, t)[s.p3]["price"])
        self.assertIsNone(self.item_map(s, t)[s.p1]["price"])

        # 恰好等于最低售价（70% -> 7 == 7）不属于低于最低售价，店长可直接写入
        prev_eq = manager.post(f"/customer-prices/tiers/{t}/discount/preview", {"products": [s.p1], "base": "trade", "rate": "70", "mode": "price"})
        self.assertFalse(prev_eq["rows"][0]["below_min"])
        self.assertFalse(prev_eq["rows"][0]["blocked"])
        manager.post(f"/customer-prices/tiers/{t}/discount/apply", to_apply_body(prev_eq))
        self.assertEqual(D(self.item_map(s, t)[s.p1]["price"]), D("7"))

        # 老板显式确认 allow_below_min=True 后可写入，开单时仍遵循 price.low 限制
        prev_low2 = s.post(f"/customer-prices/tiers/{t}/discount/preview", {"products": [s.p3, s.p1], "base": "trade", "rate": "60", "mode": "price"})
        s.post(f"/customer-prices/tiers/{t}/discount/apply", to_apply_body(prev_low2, allow_below_min=True))
        self.assertEqual(D(self.item_map(s, t)[s.p3]["price"]), D("12"))
        self.assertEqual(D(self.item_map(s, t)[s.p1]["price"]), D("6"))
        s.put(f"/customer-prices/customers/{s.c1}", {"tier": t})
        self.refused(409, "低于最低售价", s.doc, "sale", [{"product": s.p1, "qty": "1", "price": "6"}], who=manager, party=s.c1)
        s.doc("sale", [{"product": s.p1, "qty": "1", "price": "6"}], party=s.c1)
        check(self, s.id)

    def test_permissions_scopes_and_cross_company_isolation(self):
        a, b = self.setup_shop(), self.setup_shop()
        rows("UPDATE company SET seats = 20 WHERE id = $1", a.id, db_name="platform")
        wh2 = a.warehouse("分仓")
        ta = a.post("/customer-prices/tiers", {"name": "A渠道"})["id"]
        tb = b.post("/customer-prices/tiers", {"name": "B渠道"})["id"]

        admin = a.staff("admin")
        manager = a.staff("manager")
        wh_manager = a.staff("manager", warehouses=[wh2])
        empty_wh_manager = a.staff("manager", warehouses=[])
        own_manager = a.staff("manager", own_only=True)
        sales = a.staff("sales")
        sales_with_price = a.staff("sales", perms=["sale.view", "sale.edit", "customer.edit", "price.edit"], own_only=True)
        empty_wh_sales = a.staff("sales", warehouses=[])
        buyer = a.staff("buyer")
        keeper = a.staff("keeper")
        finance = a.staff("finance")

        # 老板、管理员、全企业店长可预览并更新，且不返回成本字段
        for ok, rate in ((admin, "90"), (manager, "88")):
            prev = ok.post(f"/customer-prices/tiers/{ta}/discount/preview", {"products": [a.p1], "base": "retail", "rate": rate, "mode": "price"})
            self.assertFalse(keys(prev) & SECRET)
            res = ok.post(f"/customer-prices/tiers/{ta}/discount/apply", to_apply_body(prev))
            self.assertFalse(keys(res) & SECRET)

        # 所有越权、限仓、限本人岗位对预览和确认均返回 403
        valid_prev = a.post(f"/customer-prices/tiers/{ta}/discount/preview", {"products": [a.p1], "base": "retail", "rate": "85", "mode": "price"})
        valid_apply = to_apply_body(valid_prev)
        for denied in (wh_manager, empty_wh_manager, own_manager, sales, sales_with_price, empty_wh_sales, buyer, keeper, finance):
            self.refused(403, "", denied.post, f"/customer-prices/tiers/{ta}/discount/preview", {"products": [a.p1], "base": "retail", "rate": "85", "mode": "price"})
            self.refused(403, "", denied.post, f"/customer-prices/tiers/{ta}/discount/apply", valid_apply)

        # 跨企业隔离：B 不能访问 A 的等级或商品；同 key 跨企业互不干扰
        self.refused(404, "", b.post, f"/customer-prices/tiers/{ta}/discount/preview", {"products": [b.p1], "base": "retail", "rate": "85", "mode": "price"})
        self.refused(404, "", b.post, f"/customer-prices/tiers/{tb}/discount/preview", {"products": [a.p1], "base": "retail", "rate": "85", "mode": "price"})
        self.refused(404, "", b.post, f"/customer-prices/tiers/{ta}/discount/apply", valid_apply)
        bad_prod_apply = to_apply_body(b.post(f"/customer-prices/tiers/{tb}/discount/preview", {"products": [b.p1], "base": "retail", "rate": "85", "mode": "price"}))
        bad_prod_apply["items"][0]["product"] = a.p1
        self.refused(404, "", b.post, f"/customer-prices/tiers/{tb}/discount/apply", bad_prod_apply)

        shared_key = "same-company-key-0001"
        pa = a.post(f"/customer-prices/tiers/{ta}/discount/preview", {"products": [a.p1], "base": "retail", "rate": "85", "mode": "price"})
        pb = b.post(f"/customer-prices/tiers/{tb}/discount/preview", {"products": [b.p1], "base": "retail", "rate": "85", "mode": "price"})
        ra = a.post(f"/customer-prices/tiers/{ta}/discount/apply", to_apply_body(pa, key=shared_key))
        rb = b.post(f"/customer-prices/tiers/{tb}/discount/apply", to_apply_body(pb, key=shared_key))
        self.assertFalse(ra["repeated"])
        self.assertFalse(rb["repeated"])

    def test_idempotent_retry_and_concurrent_same_key(self):
        s = self.setup_shop()
        t1 = s.post("/customer-prices/tiers", {"name": "重试等级"})["id"]
        t2 = s.post("/customer-prices/tiers", {"name": "其他等级"})["id"]
        s.put(f"/customer-prices/tiers/{t1}/items", {"items": [{"product": s.p1, "price": "9.5", "mode": "price"}]})

        prev = s.post(f"/customer-prices/tiers/{t1}/discount/preview", {"products": [s.p1, s.p2], "base": "retail", "rate": "80", "mode": "discounted"})
        req_key = uuid.uuid4().hex
        body = to_apply_body(prev, key=req_key)

        # 首次提交成功
        r1 = s.post(f"/customer-prices/tiers/{t1}/discount/apply", body)
        self.assertEqual((r1["created"], r1["updated"], r1["unchanged"], r1["repeated"]), (1, 1, 0, False))
        self.assertEqual((D(self.item_map(s, t1)[s.p1]["price"]), self.item_map(s, t1)[s.p1]["version"]), (D("9.6"), 2))
        bulk_logs_before = [r for r in s.get("/logs", size=100)["rows"] if r["action"] == "批量更新等级折扣"]
        self.assertEqual(len(bulk_logs_before), 1)
        self.assertNotIn(req_key, str(bulk_logs_before))
        self.refused(409, "已经", s.staff("admin").post, f"/customer-prices/tiers/{t1}/discount/apply", body)

        # 相同请求重试：返回 repeated=True，不重复打折、不增版本、不重复写日志
        r2 = s.post(f"/customer-prices/tiers/{t1}/discount/apply", body)
        self.assertEqual((r2["created"], r2["updated"], r2["unchanged"], r2["repeated"]), (1, 1, 0, True))
        self.assertEqual((D(self.item_map(s, t1)[s.p1]["price"]), self.item_map(s, t1)[s.p1]["version"]), (D("9.6"), 2))
        self.assertEqual(len([r for r in s.get("/logs", size=100)["rows"] if r["action"] == "批量更新等级折扣"]), 1)

        # 即使后续有人单独改了价格，旧请求同 key 重试也绝不会把同事新改的价格覆盖回去
        s.put(f"/customer-prices/tiers/{t1}/items", {"items": [{"product": s.p1, "price": "9.1", "mode": "price"}]})
        r3 = s.post(f"/customer-prices/tiers/{t1}/discount/apply", body)
        self.assertTrue(r3["repeated"])
        self.assertEqual((D(self.item_map(s, t1)[s.p1]["price"]), self.item_map(s, t1)[s.p1]["mode"], self.item_map(s, t1)[s.p1]["version"]), (D("9.1"), "price", 3))

        # 复用同一个 key 但参数不同（不同折扣或不同等级）-> 409 repeated
        diff_body = dict(body, rate="75")
        e_rep = self.refused(409, "已经", s.post, f"/customer-prices/tiers/{t1}/discount/apply", diff_body)
        self.assertEqual(e_rep.body.get("code"), "repeated")
        prev_t2 = s.post(f"/customer-prices/tiers/{t2}/discount/preview", {"products": [s.p1], "base": "retail", "rate": "80", "mode": "price"})
        self.refused(409, "已经", s.post, f"/customer-prices/tiers/{t2}/discount/apply", to_apply_body(prev_t2, key=req_key))

        # 客户端篡改 expected_price -> 服务端强制核验拒绝
        prev_t2_ok = s.post(f"/customer-prices/tiers/{t2}/discount/preview", {"products": [s.p1], "base": "retail", "rate": "80", "mode": "price"})
        tampered = to_apply_body(prev_t2_ok)
        tampered["items"][0]["expected_price"] = "8.0"
        self.refused(409, "不一致", s.post, f"/customer-prices/tiers/{t2}/discount/apply", tampered)
        self.assertIsNone(self.item_map(s, t2)[s.p1]["price"])

        # 并发相同 key 重试：6 线程同时提交同一请求，全部 200，仅 1 次写入，其余 repeated=True
        same_key = uuid.uuid4().hex
        same_body = to_apply_body(prev_t2_ok, key=same_key)
        with ThreadPoolExecutor(6) as pool:
            outs = list(pool.map(lambda _: s.post(f"/customer-prices/tiers/{t2}/discount/apply", same_body), range(6)))
        self.assertEqual(sum(1 for x in outs if not x["repeated"]), 1)
        self.assertEqual(sum(1 for x in outs if x["repeated"]), 5)
        self.assertEqual((D(self.item_map(s, t2)[s.p1]["price"]), self.item_map(s, t2)[s.p1]["version"]), (D("9.6"), 1))

    def test_same_request_cannot_apply_to_two_tiers_in_parallel(self):
        s = self.setup_shop()
        key = uuid.uuid4().hex
        work = []
        for name in ("甲", "乙"):
            t = s.post("/customer-prices/tiers", {"name": name})["id"]
            path = f"/customer-prices/tiers/{t}/discount"
            prev = s.post(path + "/preview", {"products": [s.p1], "base": "retail", "rate": "85", "mode": "price"})
            work.append((path, to_apply_body(prev, key=key)))

        def apply(job):
            try:
                return s.post(job[0] + "/apply", job[1])["created"]
            except Fail as error:
                self.assertEqual(error.body["code"], "repeated")
                return error.status

        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sorted(pool.map(apply, work)), [1, 409])
        self.assertEqual(rows("SELECT count(*) AS n FROM tier_batch_receipt WHERE company=$1", s.id)[0]["n"], 1)

    def test_concurrent_modifications_never_overwrite_and_move_restore(self):
        s = self.setup_shop()
        t1 = s.post("/customer-prices/tiers", {"name": "并发一"})["id"]
        t2 = s.post("/customer-prices/tiers", {"name": "并发二"})["id"]
        s.put(f"/customer-prices/tiers/{t1}/items", {"items": [{"product": s.p1, "price": "9.5", "mode": "price"}]})

        # 1) 预览后等级被编辑（版本变化）-> 409 changed
        p_tver = s.post(f"/customer-prices/tiers/{t1}/discount/preview", {"products": [s.p1], "base": "retail", "rate": "85", "mode": "price"})
        s.put(f"/customer-prices/tiers/{t1}", {"name": "并发一改名", "active": True, "version": 1})
        e1 = self.refused(409, "刚刚改过", s.post, f"/customer-prices/tiers/{t1}/discount/apply", to_apply_body(p_tver))
        self.assertEqual(e1.body.get("code"), "changed")
        self.assertEqual(D(self.item_map(s, t1)[s.p1]["price"]), D("9.5"))

        # 2) 预览后商品零售价/资料被编辑（product.version 变化）-> 409 changed，不静默按新基准覆盖
        p_pver = s.post(f"/customer-prices/tiers/{t1}/discount/preview", {"products": [s.p1, s.p2], "base": "retail", "rate": "85", "mode": "price"})
        prod1 = s.get(f"/products/{s.p1}")
        s.put(f"/products/{s.p1}", {
            "code": prod1["code"], "name": prod1["name"], "unit": prod1["unit"],
            "trade_price": prod1["trade_price"], "retail_price": "15", "min_price": prod1["min_price"],
            "units": [{"name": u["name"], "factor": u["factor"], "trade_price": u["trade_price"], "retail_price": u["retail_price"]} for u in prod1["units"]],
            "version": prod1["version"],
        })
        e2 = self.refused(409, "刚刚改过", s.post, f"/customer-prices/tiers/{t1}/discount/apply", to_apply_body(p_pver))
        self.assertEqual(e2.body.get("code"), "changed")
        self.assertIsNone(self.item_map(s, t1)[s.p2]["price"])

        # 3) 预览后已有配置商品被同事单行修改 -> 409 changed
        p_iver = s.post(f"/customer-prices/tiers/{t1}/discount/preview", {"products": [s.p1, s.p2], "base": "retail", "rate": "80", "mode": "price"})
        s.put(f"/customer-prices/tiers/{t1}/items", {"items": [{"product": s.p1, "price": "9.2", "mode": "price"}]})
        e3 = self.refused(409, "刚刚改过", s.post, f"/customer-prices/tiers/{t1}/discount/apply", to_apply_body(p_iver))
        self.assertEqual(e3.body.get("code"), "changed")
        self.assertEqual(D(self.item_map(s, t1)[s.p1]["price"]), D("9.2"))
        self.assertIsNone(self.item_map(s, t1)[s.p2]["price"])

        # 4) 预览时未配置的商品被同事抢先定价 -> 409 changed，不静默覆盖
        p_unconf = s.post(f"/customer-prices/tiers/{t1}/discount/preview", {"products": [s.p2, s.p3], "base": "retail", "rate": "80", "mode": "price"})
        s.put(f"/customer-prices/tiers/{t1}/items", {"items": [{"product": s.p2, "price": "4.8", "mode": "price"}]})
        e4 = self.refused(409, "设置", s.post, f"/customer-prices/tiers/{t1}/discount/apply", to_apply_body(p_unconf))
        self.assertEqual(e4.body.get("code"), "changed")
        self.assertEqual(D(self.item_map(s, t1)[s.p2]["price"]), D("4.8"))
        self.assertIsNone(self.item_map(s, t1)[s.p3]["price"])

        # 5) 删除后重建回 version=1 但价格变了 -> 仍被 old_price 校验拦下；预览后被删除或商品被停用 -> 均整批拒绝不留一半
        p_recreate = s.post(f"/customer-prices/tiers/{t1}/discount/preview", {"products": [s.p2], "base": "retail", "rate": "80", "mode": "price"})
        s.call("DELETE", f"/customer-prices/tiers/{t1}/items/{s.p2}")
        s.put(f"/customer-prices/tiers/{t1}/items", {"items": [{"product": s.p2, "price": "4.6", "mode": "price"}]})
        self.refused(409, "刚刚改过", s.post, f"/customer-prices/tiers/{t1}/discount/apply", to_apply_body(p_recreate))
        self.assertEqual(D(self.item_map(s, t1)[s.p2]["price"]), D("4.6"))

        p_del = s.post(f"/customer-prices/tiers/{t1}/discount/preview", {"products": [s.p2, s.p3], "base": "retail", "rate": "80", "mode": "price"})
        s.call("DELETE", f"/customer-prices/tiers/{t1}/items/{s.p2}")
        e_del = self.refused(409, "刚刚改过", s.post, f"/customer-prices/tiers/{t1}/discount/apply", to_apply_body(p_del))
        self.assertEqual(e_del.body.get("code"), "changed")
        self.assertIsNone(self.item_map(s, t1)[s.p3]["price"])

        p_temp = s.product("即将停用", trade_price="10", retail_price="12")
        p_deact = s.post(f"/customer-prices/tiers/{t1}/discount/preview", {"products": [s.p3, p_temp], "base": "retail", "rate": "80", "mode": "price"})
        s.put(f"/products/{p_temp}", {"name": "即将停用", "unit": "瓶", "trade_price": "10", "retail_price": "12", "active": False})
        e_deact = self.refused(409, "已停用", s.post, f"/customer-prices/tiers/{t1}/discount/apply", to_apply_body(p_deact))
        self.assertEqual(e_deact.body.get("code"), "inactive")
        self.assertIsNone(self.item_map(s, t1)[s.p3]["price"])
        s.put(f"/customer-prices/tiers/{t1}/items", {"items": [{"product": s.p2, "price": "4.6", "mode": "price"}]})

        # 6) 多线程真实竞态：6 线程基于同一份预览快照以不同折扣抢写同一批商品 -> 仅 1 个成功，其余 409 changed，无死锁无 500
        previews = [
            s.post(f"/customer-prices/tiers/{t1}/discount/preview", {"products": [s.p1, s.p2], "base": "retail", "rate": f"{80 + i}", "mode": "price"})
            for i in range(6)
        ]

        def race(p):
            try:
                s.post(f"/customer-prices/tiers/{t1}/discount/apply", to_apply_body(p))
                return ("ok", p["rate"], p["rows"][0]["new_price"], p["rows"][1]["new_price"])
            except Fail as e:
                return ("fail", e.status, e.body.get("code"))

        with ThreadPoolExecutor(6) as pool:
            results = list(pool.map(race, previews))
        winners = [r for r in results if r[0] == "ok"]
        losers = [r for r in results if r[0] == "fail"]
        self.assertEqual(len(winners), 1, results)
        self.assertEqual(len(losers), 5, results)
        self.assertTrue(all(x[1] == 409 and x[2] == "changed" for x in losers), losers)
        cur_items = self.item_map(s, t1)
        self.assertEqual(D(cur_items[s.p1]["price"]), D(winners[0][2]))
        self.assertEqual(D(cur_items[s.p2]["price"]), D(winners[0][3]))

        # 7) 互不重叠商品并发更新 + 跨等级并发更新 + 单行更新混合 -> 无死锁无 500
        prev_t1_p3 = s.post(f"/customer-prices/tiers/{t1}/discount/preview", {"products": [s.p3], "base": "retail", "rate": "90", "mode": "price"})
        prev_t2_all = s.post(f"/customer-prices/tiers/{t2}/discount/preview", {"products": [s.p1, s.p2, s.p3], "base": "trade", "rate": "90", "mode": "discounted"})

        move_body = to_apply_body(prev_t2_all)

        def mixed(i):
            if i == 0:
                s.post(f"/customer-prices/tiers/{t1}/discount/apply", to_apply_body(prev_t1_p3))
            elif i == 1:
                s.post(f"/customer-prices/tiers/{t2}/discount/apply", move_body)
            else:
                s.put(f"/customer-prices/tiers/{t1}/items", {"items": [{"product": s.p1, "price": f"{10 + i * 0.1:.2f}", "mode": "price"}]})
            return True

        with ThreadPoolExecutor(6) as pool:
            self.assertEqual(list(pool.map(mixed, range(6))), [True] * 6)
        self.assertEqual(D(self.item_map(s, t1)[s.p3]["price"]), D("22.5"))
        self.assertEqual(D(self.item_map(s, t2)[s.p3]["price"]), D("18"))

        # 8) 搬库与单企业恢复后，批量折扣写入的价格表完整保留
        s.put(f"/customer-prices/customers/{s.c1}", {"tier": t2})

        async def backup():
            a, b = [await asyncpg.connect(DB.url("erp_owner", n)) for n in ("biz0", "biz1")]
            try:
                await copy(a, b, s.id)
            finally:
                await a.close()
                await b.close()

        asyncio.run(backup())
        s.put(f"/customer-prices/tiers/{t2}/items", {"items": [{"product": s.p3, "price": "19.9", "mode": "price"}]})
        asyncio.run(restore(s.id, DB.url("erp_owner", "biz1"), lambda _: True))
        # 原位恢复提升了账套代次，旧请求必须被拦，重新确认后才允许查询回执。
        with self.assertRaises(Fail) as stale:
            s.post(f"/customer-prices/tiers/{t2}/discount/apply", move_body)
        self.assertEqual(stale.exception.status, 409)
        s.http.headers["X-ERP-Book"] = str(s.get("/me")["company"]["generation"])
        self.assertEqual(D(s.get("/customer-prices/applicable", party=s.c1, product=s.p3)["rows"][0]["net"]), D("18"))

        self.assertTrue(s.post(f"/customer-prices/tiers/{t2}/discount/apply", move_body)["repeated"])
        asyncio.run(move(s.id, "biz1"))
        self.assertTrue(s.post(f"/customer-prices/tiers/{t2}/discount/apply", move_body)["repeated"])
        self.assertEqual(D(s.get("/customer-prices/applicable", party=s.c1, product=s.p3)["rows"][0]["net"]), D("18"))
        asyncio.run(move(s.id, "biz0"))
        self.assertEqual(D(s.get("/customer-prices/applicable", party=s.c1, product=s.p3)["rows"][0]["net"]), D("18"))
        check(self, s.id)


if __name__ == "__main__":
    unittest.main()
