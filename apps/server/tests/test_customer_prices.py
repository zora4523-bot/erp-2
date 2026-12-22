"""多级客户商品定价：等级、客户归属、价格表、权限范围、换算、最低价、单据验收与搬库恢复。"""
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


class CustomerPrices(unittest.TestCase):
    def refused(self, status, words, fn, *a, **k):
        with self.assertRaises(Fail) as e:
            fn(*a, **k)
        self.assertEqual(e.exception.status, status, e.exception)
        if words:
            self.assertIn(words, e.exception.body["error"])
        return e.exception

    def setup_shop(self):
        s = Shop("定价测试")
        s.p1 = s.product("可乐", buy_price="2", trade_price="10", retail_price="12", min_price="7",
                         units=[{"name": "箱", "factor": "12", "buy_price": "22"}, {"name": "提", "factor": "2.5", "trade_price": "24"}])
        s.p2 = s.product("雪碧", buy_price="1.5", trade_price="5", retail_price="6", min_price="4")
        s.p3 = s.product("新品", buy_price="1", trade_price="0", retail_price="0", min_price="0")
        s.v = s.party("supplier", "总代")
        s.c1 = s.party("customer", "王记批发", level="trade")
        s.c2 = s.party("customer", "李记零售", level="retail")
        s.doc("purchase", [(s.p1, 200, "2"), (s.p2, 200, "1.5"), (s.p3, 50, "1")], party=s.v)
        return s

    def test_tier_customer_item_lifecycle_and_validation(self):
        s = self.setup_shop()
        t1 = s.post("/customer-prices/tiers", {"name": "金牌客户", "sort": 10, "note": "核心渠道"})
        t2 = s.post("/customer-prices/tiers", {"name": "银牌客户", "sort": 20})
        self.refused(409, "同名", s.post, "/customer-prices/tiers", {"name": "金牌客户"})
        self.refused(422, "", s.post, "/customer-prices/tiers", {"name": "   "})

        tiers = s.get("/customer-prices/tiers")["rows"]
        self.assertEqual([t["name"] for t in tiers], ["金牌客户", "银牌客户"])
        s.put(f"/customer-prices/tiers/{t1['id']}", {"name": "金牌VIP", "sort": 5, "note": "调整", "active": True, "version": 1})
        self.refused(409, "刚刚改过", s.put, f"/customer-prices/tiers/{t1['id']}", {"name": "旧版本", "version": 1})
        self.refused(409, "同名", s.put, f"/customer-prices/tiers/{t2['id']}", {"name": "金牌VIP", "version": 1})

        # 分配、换等级、幂等重复、取消分配、错误对象拒绝
        s.put(f"/customer-prices/customers/{s.c1}", {"tier": t1["id"]})
        s.put(f"/customer-prices/customers/{s.c1}", {"tier": t1["id"]})
        self.assertEqual(s.get("/customer-prices/customers", tier=t1["id"])["count"], 1)
        s.put(f"/customer-prices/customers/{s.c1}", {"tier": t2["id"]})
        self.assertEqual(s.get("/customer-prices/customers", tier=t1["id"])["count"], 0)
        self.assertEqual(s.get("/customer-prices/customers", tier=t2["id"])["count"], 1)
        s.post("/customer-prices/customers/batch", {"tier": t1["id"], "parties": [s.c1, s.c2]})
        self.assertEqual(s.get("/customer-prices/customers", tier=t1["id"])["count"], 2)
        s.put(f"/customer-prices/customers/{s.c2}", {"tier": None})
        s.put(f"/customer-prices/customers/{s.c2}", {"tier": None})
        self.assertEqual(s.get("/customer-prices/customers", tier=t1["id"])["count"], 1)

        self.refused(422, "供应商", s.put, f"/customer-prices/customers/{s.v}", {"tier": t1["id"]})
        self.refused(404, "", s.put, "/customer-prices/customers/99999999", {"tier": t1["id"]})
        self.refused(404, "", s.put, f"/customer-prices/customers/{s.c1}", {"tier": 99999999})
        inactive_c = s.party("customer", "停用客")
        s.put(f"/parties/{inactive_c}", {"kind": "customer", "name": "停用客", "active": False})
        self.refused(409, "已停用", s.put, f"/customer-prices/customers/{inactive_c}", {"tier": t1["id"]})
        s.put(f"/customer-prices/tiers/{t2['id']}", {"name": "银牌客户", "active": False, "version": 1})
        self.refused(409, "已停用", s.put, f"/customer-prices/customers/{s.c2}", {"tier": t2["id"]})

        # 设置、更新、校验、清除价格表，且普通日志不泄漏价格金额
        s.put(f"/customer-prices/tiers/{t1['id']}/items", {"items": [{"product": s.p1, "price": "8.1234", "mode": "price"}, {"product": s.p2, "price": "4.5", "mode": "discounted"}]})
        self.refused(422, "", s.put, f"/customer-prices/tiers/{t1['id']}/items", {"items": [{"product": s.p1, "price": "0", "mode": "price"}]})
        self.refused(422, "只能设置一行", s.put, f"/customer-prices/tiers/{t1['id']}/items", {"items": [{"product": s.p1, "price": "8"}, {"product": s.p1, "price": "9"}]})
        inactive_p = s.product("停用货")
        s.put(f"/products/{inactive_p}", {"name": "停用货", "unit": "瓶", "active": False})
        self.refused(409, "已停用", s.put, f"/customer-prices/tiers/{t1['id']}/items", {"items": [{"product": inactive_p, "price": "5"}]})

        items = s.get("/customer-prices/items", tier=t1["id"], configured="true")
        self.assertEqual(items["count"], 2)
        logs = " ".join(r["detail"] for r in s.get("/logs", size=100)["rows"])
        self.assertNotIn("8.1234", logs)

        s.call("DELETE", f"/customer-prices/tiers/{t1['id']}/items/{s.p2}")
        self.assertEqual(s.get("/customer-prices/items", tier=t1["id"], configured="true")["count"], 1)

    def test_permissions_and_scopes(self):
        s = self.setup_shop()
        rows("UPDATE company SET seats = 20 WHERE id = $1", s.id, db_name="platform")
        b = s.warehouse("分仓")
        t = s.post("/customer-prices/tiers", {"name": "渠道价"})["id"]
        s.put(f"/customer-prices/customers/{s.c1}", {"tier": t})
        s.put(f"/customer-prices/tiers/{t}/items", {"items": [{"product": s.p1, "price": "8.5", "mode": "price"}]})

        admin = s.staff("admin")
        manager = s.staff("manager")
        wh_manager = s.staff("manager", warehouses=[b])
        empty_wh_manager = s.staff("manager", warehouses=[])
        own_manager = s.staff("manager", own_only=True)
        sales = s.staff("sales")
        sales_with_price = s.staff("sales", perms=["sale.view", "sale.edit", "customer.edit", "price.edit"], own_only=True)
        empty_wh_sales = s.staff("sales", warehouses=[])
        buyer = s.staff("buyer")
        keeper = s.staff("keeper")
        finance = s.staff("finance")

        # 老板、管理员、全企业店长可维护；店长看不到任何成本字段
        for ok in (admin, manager):
            got = ok.get("/customer-prices/items", tier=t)
            self.assertFalse(keys(got) & SECRET)
            ok.put(f"/customer-prices/tiers/{t}/items", {"items": [{"product": s.p1, "price": "8.5", "mode": "price"}]})

        # 限仓、空仓、本人岗位及缺权限岗位均不能读取或修改全企业等级表
        for denied in (wh_manager, empty_wh_manager, own_manager, sales, sales_with_price, empty_wh_sales, buyer, keeper, finance):
            self.refused(403, "", denied.get, "/customer-prices/tiers")
            self.refused(403, "", denied.post, "/customer-prices/tiers", {"name": "越权"})
            self.refused(403, "", denied.get, "/customer-prices/customers")
            self.refused(403, "", denied.put, f"/customer-prices/customers/{s.c1}", {"tier": None})
            self.refused(403, "", denied.get, "/customer-prices/items", tier=t)
            self.refused(403, "", denied.put, f"/customer-prices/tiers/{t}/items", {"items": [{"product": s.p1, "price": "7.5"}]})

        # 无改价权限的销售员只能查询自己可见客户的适用价；空仓无授权
        other_sales = s.staff("sales")
        mine_c = s.party("customer", "自己的VIP", salesman=sales.account)
        theirs_c = s.party("customer", "同事的VIP", salesman=other_sales.account)
        s.put(f"/customer-prices/customers/{mine_c}", {"tier": t})
        s.put(f"/customer-prices/customers/{theirs_c}", {"tier": t})

        q_pub = sales.get("/customer-prices/applicable", party=s.c1, product=s.p1)
        self.assertEqual((D(q_pub["rows"][0]["price"]), D(q_pub["rows"][0]["rate"]), q_pub["rows"][0]["source"]), (D("8.5"), 100, "tier"))
        self.assertFalse(keys(q_pub) & SECRET)
        q_mine = sales.get("/customer-prices/applicable", party=mine_c, product=s.p1)
        self.assertEqual(D(q_mine["rows"][0]["price"]), D("8.5"))

        self.refused(403, "不归你管", sales.get, "/customer-prices/applicable", party=theirs_c, product=s.p1)
        self.refused(403, "", empty_wh_sales.get, "/customer-prices/applicable", party=s.c1, product=s.p1)
        self.refused(403, "", buyer.get, "/customer-prices/applicable", party=s.c1, product=s.p1)
        self.refused(422, "客户", sales.get, "/customer-prices/applicable", party=s.v, product=s.p1)
        self.refused(404, "", sales.get, "/customer-prices/applicable", party=99999999, product=s.p1)
        # 限单仓但有可用仓的店长/收银可查可见客户当前适用价，但不能看全企业等级表
        q_wh = wh_manager.get("/customer-prices/applicable", party=s.c1, product=s.p1)
        self.assertEqual(D(q_wh["rows"][0]["price"]), D("8.5"))
        self.assertNotIn("tier_price", keys(buyer.get("/products", party=s.c1, kind="sale")))
        # 别人的客户通过 /products 也不能读出 tier_price
        self.assertNotIn("tier_price", keys(sales.get("/products", party=theirs_c, kind="sale")))

    def test_cross_company_isolation_and_rls(self):
        a, b = self.setup_shop(), self.setup_shop()
        ta = a.post("/customer-prices/tiers", {"name": "A金牌"})["id"]
        tb = b.post("/customer-prices/tiers", {"name": "B金牌"})["id"]
        a.put(f"/customer-prices/customers/{a.c1}", {"tier": ta})
        a.put(f"/customer-prices/tiers/{ta}/items", {"items": [{"product": a.p1, "price": "8.2"}]})

        self.refused(404, "", b.put, f"/customer-prices/tiers/{ta}", {"name": "篡改"})
        self.refused(404, "", b.get, "/customer-prices/items", tier=ta)
        self.refused(404, "", b.put, f"/customer-prices/customers/{a.c1}", {"tier": tb})
        self.refused(404, "", b.put, f"/customer-prices/customers/{b.c1}", {"tier": ta})
        self.refused(404, "", b.put, f"/customer-prices/tiers/{tb}/items", {"items": [{"product": a.p1, "price": "7"}]})
        self.refused(404, "", b.get, "/customer-prices/applicable", party=a.c1, product=b.p1)
        self.refused(404, "", b.get, "/customer-prices/applicable", party=b.c1, product=a.p1)
        # /products 传别家客户时，不适用等级价
        b_prods = {r["id"]: r for r in b.get("/products", party=a.c1, kind="sale")["rows"]}
        self.assertEqual(b_prods[b.p1].get("tier_price", {}), {})

        async def check_rls():
            conn = await asyncpg.connect(DB.url("erp_app", "biz0"))
            try:
                with self.assertRaises(asyncpg.PostgresError):
                    await conn.fetch("SELECT * FROM customer_price_tier")
                async with conn.transaction():
                    await conn.execute("SELECT set_config('app.company', $1, true)", str(a.id))
                    for tbl in ("customer_price_tier", "customer_price_party", "customer_price_item"):
                        self.assertEqual({r["company"] for r in await conn.fetch(f"SELECT company FROM {tbl}")}, {a.id}, tbl)
                with self.assertRaises(asyncpg.InsufficientPrivilegeError):
                    async with conn.transaction():
                        await conn.execute("SELECT set_config('app.company', $1, true)", str(a.id))
                        await conn.execute("DELETE FROM customer_price_tier WHERE id = $1", ta)
            finally:
                await conn.close()
        asyncio.run(check_rls())

    def test_priority_modes_unit_conversion_and_deactivation_fallback(self):
        s = self.setup_shop()
        # 无等级客户保持旧逻辑：历史记忆 > party.level 默认价
        self.assertEqual(D(s.get("/customer-prices/applicable", party=s.c1, product=s.p1)["rows"][0]["price"]), 10)
        self.assertEqual(D(s.get("/customer-prices/applicable", party=s.c2, product=s.p1)["rows"][0]["price"]), 12)
        s.doc("sale", [(s.p1, 1, "9.2")], party=s.c1)
        q_mem = s.get("/customer-prices/applicable", party=s.c1, product=s.p1)["rows"][0]
        self.assertEqual((q_mem["source"], D(q_mem["price"]), D(q_mem["rate"])), ("last", D("9.2"), 100))

        # 启用等级后：等级价优先于历史记忆(9.2)和默认价(10/12)，且不改 party.level
        t_price = s.post("/customer-prices/tiers", {"name": "直降价"})["id"]
        t_disc = s.post("/customer-prices/tiers", {"name": "折后价"})["id"]
        s.put(f"/customer-prices/customers/{s.c1}", {"tier": t_price})
        s.put(f"/customer-prices/customers/{s.c2}", {"tier": t_disc})
        s.put(f"/customer-prices/tiers/{t_price}/items", {"items": [{"product": s.p1, "price": "8.5", "mode": "price"}]})
        s.put(f"/customer-prices/tiers/{t_disc}/items", {"items": [{"product": s.p1, "price": "9", "mode": "discounted"}, {"product": s.p3, "price": "3.5", "mode": "discounted"}]})

        # 模式 price：填为单价，折扣 100%，大单位正确按基本单位换算（含小数倍数）
        r1 = s.get("/customer-prices/applicable", party=s.c1, product=s.p1)["rows"][0]
        self.assertEqual((r1["source"], r1["mode"], D(r1["price"]), D(r1["rate"]), D(r1["net"])), ("tier", "price", D("8.5"), 100, D("8.5")))
        self.assertEqual((D(r1["units"]["箱"]["price"]), D(r1["units"]["箱"]["rate"])), (D("102"), 100))
        self.assertEqual((D(r1["units"]["提"]["price"]), D(r1["units"]["提"]["rate"])), (D("21.25"), 100))
        r1_box = s.get("/customer-prices/applicable", party=s.c1, product=s.p1, unit="箱")["rows"][0]
        self.assertEqual((r1_box["unit"], D(r1_box["price"]), D(r1_box["rate"])), ("箱", D("102"), 100))
        self.assertEqual(s.get(f"/parties/{s.c1}")["level"], "trade")
        self.assertEqual(s.get(f"/parties/{s.c2}")["level"], "retail")

        # 模式 discounted：以 party.level 零售价(12) 为单价，折后单价 = 9 → 75 折；大单位箱 = 144 × 75% = 108；无原价商品(p3)回退为单价+100%
        r2 = s.get("/customer-prices/applicable", party=s.c2, product=s.p1)["rows"][0]
        self.assertEqual((r2["source"], r2["mode"], D(r2["price"]), D(r2["rate"]), D(r2["net"])), ("tier", "discounted", D("12"), D("75"), D("9")))
        self.assertEqual((D(r2["units"]["箱"]["price"]), D(r2["units"]["箱"]["rate"]), D(r2["units"]["箱"]["net"])), (D("144"), D("75"), D("108")))
        r2_p3 = s.get("/customer-prices/applicable", party=s.c2, product=s.p3)["rows"][0]
        self.assertEqual((D(r2_p3["price"]), D(r2_p3["rate"]), D(r2_p3["net"])), (D("3.5"), 100, D("3.5")))
        # 批量查询与大单位带独立批发价(提=24)时的折后单价：9 * 2.5 = 22.5，22.5 / 24 = 93.75%
        c_trade_disc = s.party("customer", "批发折后", level="trade")
        s.put(f"/customer-prices/customers/{c_trade_disc}", {"tier": t_disc})
        batch = s.get("/customer-prices/applicable", party=c_trade_disc, products=f"{s.p1},{s.p2}")["rows"]
        self.assertEqual([r["product"] for r in batch], [s.p1, s.p2])
        self.assertEqual((D(batch[0]["units"]["提"]["price"]), D(batch[0]["units"]["提"]["rate"]), D(batch[0]["units"]["提"]["net"])), (D("24"), D("93.75"), D("22.5")))
        self.assertEqual((batch[1]["source"], D(batch[1]["price"]), D(batch[1]["rate"])), ("default", D("5"), 100))
        self.refused(422, "没有", s.get, "/customer-prices/applicable", party=s.c1, product=s.p1, unit="桶")
        # 折后指定价高于原价时不出现 >100% 折扣，安全回退为单价 + 100%
        s.put(f"/customer-prices/tiers/{t_disc}/items", {"items": [{"product": s.p2, "price": "8", "mode": "discounted"}]})
        r_over = s.get("/customer-prices/applicable", party=s.c2, product=s.p2)["rows"][0]
        self.assertEqual((D(r_over["price"]), D(r_over["rate"]), D(r_over["net"])), (D("8"), 100, D("8")))
        s.put(f"/customer-prices/tiers/{t_disc}/items", {"items": [{"product": s.p2, "price": None}]})

        # /products 带客户时返回 tier_price，供应商不返回等级价
        prods_c2 = {r["id"]: r for r in s.get("/products", party=s.c2, kind="sale")["rows"]}
        self.assertEqual((D(prods_c2[s.p1]["tier_price"]["瓶"]["price"]), D(prods_c2[s.p1]["tier_price"]["瓶"]["rate"])), (D("12"), D("75")))
        self.assertEqual((D(prods_c2[s.p1]["tier_price"]["箱"]["price"]), D(prods_c2[s.p1]["tier_price"]["箱"]["rate"])), (D("144"), D("75")))
        prods_v = {r["id"]: r for r in s.get("/products", party=s.v, kind="sale")["rows"]}
        self.assertEqual(prods_v[s.p1].get("tier_price", {}), {})

        # 停用等级后立即回退到历史记忆(9.2) / 默认价(12)；重新启用后恢复
        s.put(f"/customer-prices/tiers/{t_price}", {"name": "直降价", "active": False, "version": 1})
        q_back = s.get("/customer-prices/applicable", party=s.c1, product=s.p1)["rows"][0]
        self.assertEqual((q_back["source"], D(q_back["price"]), D(q_back["rate"])), ("last", D("9.2"), 100))
        s.put(f"/customer-prices/tiers/{t_price}", {"name": "直降价", "active": True, "version": 2})
        self.assertEqual(D(s.get("/customer-prices/applicable", party=s.c1, product=s.p1)["rows"][0]["price"]), D("8.5"))

        # 循环小数折后价碰到等于最低价时不误判低于最低价
        p_rep = s.product("循环测试", trade_price="11", min_price="3")
        s.doc("purchase", [(p_rep, 20, "1")], party=s.v)
        s.put(f"/customer-prices/tiers/{t_disc}/items", {"items": [{"product": p_rep, "price": "3", "mode": "discounted"}]})
        c_rep = s.party("customer", "批发循环", level="trade")
        s.put(f"/customer-prices/customers/{c_rep}", {"tier": t_disc})
        q_rep = s.get("/customer-prices/applicable", party=c_rep, product=p_rep)["rows"][0]
        sales = s.staff("sales", own_only=False)
        s.doc("sale", [{"product": p_rep, "qty": "1", "price": q_rep["price"], "rate": q_rep["rate"]}], who=sales, party=c_rep)

    def test_sales_doc_order_min_price_draft_and_turn_acceptance(self):
        s = self.setup_shop()
        sales = s.staff("sales", own_only=False)
        manager = s.staff("manager")
        t_price = s.post("/customer-prices/tiers", {"name": "A级"})["id"]
        t_disc = s.post("/customer-prices/tiers", {"name": "B级"})["id"]
        s.put(f"/customer-prices/customers/{s.c1}", {"tier": t_price})
        s.put(f"/customer-prices/customers/{s.c2}", {"tier": t_disc})
        # 先留一条历史记忆，确认等级价覆盖它
        s.doc("sale", [(s.p1, 1, "9.5")], party=s.c1)
        s.put(f"/customer-prices/tiers/{t_price}/items", {"items": [{"product": s.p1, "price": "8.5", "mode": "price"}, {"product": s.p3, "price": "4", "mode": "price"}]})
        s.put(f"/customer-prices/tiers/{t_disc}/items", {"items": [{"product": s.p1, "price": "9", "mode": "discounted"}]})

        # 无改价权限销售员按等级价开销售单和销售订单（基本单位与大单位、直降与折后、无默认价商品）
        d1 = s.doc("sale", [{"product": s.p1, "unit": "箱", "qty": "2", "price": "102", "rate": "100"}, {"product": s.p3, "qty": "3", "price": "4"}], who=sales, party=s.c1)
        self.assertEqual(D(s.get(f"/docs/{d1}")["total"]), D("216"))
        d2 = s.doc("sale_order", [{"product": s.p1, "qty": "4", "price": "12", "rate": "75"}], who=sales, party=s.c2)
        self.assertEqual(D(s.get(f"/docs/{d2}")["total"]), D("36"))

        # 换客户：c1(8.5/100) vs c2(12/75) 互不混用；禁止重复打折或回退用旧默认价/历史记忆/任意改价
        self.refused(403, "没有改价的权限", s.doc, "sale", [{"product": s.p1, "qty": "1", "price": "8.5", "rate": "90"}], who=sales, party=s.c1)
        self.refused(403, "没有改价的权限", s.doc, "sale", [{"product": s.p1, "qty": "1", "price": "9.5", "rate": "100"}], who=sales, party=s.c1)
        self.refused(403, "没有改价的权限", s.doc, "sale", [{"product": s.p1, "qty": "1", "price": "10", "rate": "100"}], who=sales, party=s.c1)
        self.refused(403, "没有改价的权限", s.doc, "sale", [{"product": s.p1, "qty": "1", "price": "8.5", "rate": "100"}], who=sales, party=s.c2)
        self.refused(403, "没有改价的权限", s.doc, "sale", [{"product": s.p1, "qty": "1", "price": "9", "rate": "75"}], who=sales, party=s.c2)
        self.refused(403, "没有改价的权限", s.doc, "sale", [{"product": s.p3, "qty": "1", "price": "3.5"}], who=sales, party=s.c1)

        # 最低售价限制：等级价低于 min_price(7) 时，无 price.low 的销售员与店长均被拒，老板可开
        s.put(f"/customer-prices/tiers/{t_price}/items", {"items": [{"product": s.p1, "price": "6.5", "mode": "price"}]})
        self.refused(409, "低于最低售价", s.doc, "sale", [{"product": s.p1, "qty": "1", "price": "6.5"}], who=sales, party=s.c1)
        self.refused(409, "低于最低售价", s.doc, "sale", [{"product": s.p1, "unit": "箱", "qty": "1", "price": "78"}], who=sales, party=s.c1)
        self.refused(409, "低于最低售价", s.doc, "sale", [{"product": s.p1, "qty": "1", "price": "6.5"}], who=manager, party=s.c1)
        s.doc("sale", [{"product": s.p1, "qty": "1", "price": "6.5"}], party=s.c1)

        # 草稿不静默重算：先存草稿，再改价/停用等级，草稿保持原价可改数量并审核；换客户不能把旧客低价带给新客
        s.put(f"/customer-prices/tiers/{t_price}/items", {"items": [{"product": s.p1, "price": "8", "mode": "price"}]})
        draft = s.doc("sale", [{"product": s.p1, "qty": "2", "price": "8"}], who=sales, party=s.c1, approve=False)
        s.put(f"/customer-prices/tiers/{t_price}/items", {"items": [{"product": s.p1, "price": "9.5", "mode": "price"}]})
        s.put(f"/customer-prices/tiers/{t_price}", {"name": "A级", "active": False, "version": 1})
        self.assertEqual(D(sales.get(f"/docs/{draft}")["lines"][0]["price"]), D("8"))
        # 换客户偷带旧价被拒
        self.refused(403, "没有改价的权限", sales.put, f"/docs/{draft}", {"key": uuid.uuid4().hex, "type": "sale", "warehouse": s.wh, "party": s.c2, "lines": [{"product": s.p1, "qty": "2", "price": "8"}]})
        # 同客户改数量并审核，保持草稿原价 8
        sales.put(f"/docs/{draft}", {"key": uuid.uuid4().hex, "type": "sale", "warehouse": s.wh, "party": s.c1, "approve": True, "lines": [{"product": s.p1, "qty": "3", "price": "8"}]})
        self.assertEqual(D(s.get(f"/docs/{draft}")["total"]), D("24"))

        # 原单转单与退货先遵从原单价格：d2 订单按 (12, 75%) 下单，之后修改 B 级定价为 11
        s.put(f"/customer-prices/tiers/{t_disc}/items", {"items": [{"product": s.p1, "price": "11", "mode": "price"}]})
        turned_preview = sales.get(f"/docs/{d2}/turn", to="sale")
        self.assertEqual((D(turned_preview["lines"][0]["price"]), D(turned_preview["lines"][0]["rate"])), (D("12"), D("75")))
        d2_sale = s.doc("sale", [{"product": s.p1, "qty": "2", "price": "12", "rate": "75", "src_line": 1}], who=sales, party=s.c2, src=d2)
        self.refused(403, "和原单不一样", s.doc, "sale_return", [{"product": s.p1, "qty": "1", "price": "11", "rate": "100", "src_line": 1}], who=sales, party=s.c2, src=d2_sale)
        s.doc("sale_return", [{"product": s.p1, "qty": "1", "price": "12", "rate": "75", "src_line": 1}], who=sales, party=s.c2, src=d2_sale)
        check(self, s.id)

    def test_concurrency_and_move_restore(self):
        s = self.setup_shop()
        # 并发重复新建同名等级：只成功 1 个，其余返回 409，无 500
        def make_same(_):
            try:
                return ("ok", s.post("/customer-prices/tiers", {"name": "并发同名"})["id"])
            except Fail as e:
                return ("fail", e.status)

        with ThreadPoolExecutor(6) as pool:
            res = list(pool.map(make_same, range(6)))
        self.assertEqual([x[0] for x in res].count("ok"), 1)
        self.assertTrue(all(x[1] == 409 for x in res if x[0] == "fail"))
        t1 = next(x[1] for x in res if x[0] == "ok")
        t2 = s.post("/customer-prices/tiers", {"name": "并发二号"})["id"]

        # 并发分配客户与并发更新价格表，无死锁、无 500
        def worker(i):
            tid = t1 if i % 2 == 0 else t2
            s.put(f"/customer-prices/customers/{s.c1}", {"tier": tid})
            s.put(f"/customer-prices/tiers/{tid}/items", {"items": [{"product": s.p1, "price": f"{8 + (i % 3) * 0.1:.2f}"}, {"product": s.p2, "price": "4.2"}]})
            return True

        with ThreadPoolExecutor(6) as pool:
            self.assertEqual(list(pool.map(worker, range(12))), [True] * 12)

        # 搬库与单企业恢复保留定价表完整
        s.put(f"/customer-prices/customers/{s.c1}", {"tier": t1})
        s.put(f"/customer-prices/tiers/{t1}/items", {"items": [{"product": s.p1, "price": "8.4", "mode": "price"}]})

        async def backup():
            a, b = [await asyncpg.connect(DB.url("erp_owner", n)) for n in ("biz0", "biz1")]
            try:
                await copy(a, b, s.id)
            finally:
                await a.close()
                await b.close()

        asyncio.run(backup())
        s.put(f"/customer-prices/tiers/{t1}/items", {"items": [{"product": s.p1, "price": "9.9", "mode": "price"}]})
        asyncio.run(restore(s.id, DB.url("erp_owner", "biz1"), lambda _: True))
        self.assertEqual(D(s.get("/customer-prices/applicable", party=s.c1, product=s.p1)["rows"][0]["price"]), D("8.4"))

        asyncio.run(move(s.id, "biz1"))
        self.assertEqual(D(s.get("/customer-prices/applicable", party=s.c1, product=s.p1)["rows"][0]["price"]), D("8.4"))
        asyncio.run(move(s.id, "biz0"))
        self.assertEqual(D(s.get("/customer-prices/applicable", party=s.c1, product=s.p1)["rows"][0]["price"]), D("8.4"))
        check(self, s.id)


if __name__ == "__main__":
    unittest.main()
