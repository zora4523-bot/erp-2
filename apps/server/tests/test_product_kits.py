"""商品套餐：维护、条码冲突、权限范围、按标价比例精确展开、销售开单/退货、并发幂等与跨企业搬库。"""
import asyncio
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import asyncpg

from .support import DB, D, Client, Fail, Shop, check, rows

import erp  # noqa: E402
from erp.docs import LineIn  # noqa: E402
from erp.move import copy, move, restore  # noqa: E402
from erp.product_kits import allocate_kit_lines  # noqa: E402
from erp.rules import cents  # noqa: E402

SECRET = {"cost", "buy_price", "profit", "gross", "stock_value", "all_value", "last"}


def keys(x) -> set[str]:
    if isinstance(x, dict):
        return set(x) | {k for v in x.values() for k in keys(v)}
    return {k for v in x for k in keys(v)} if isinstance(x, list) else set()


class ProductKits(unittest.TestCase):
    def refused(self, status, words, fn, *a, **k):
        with self.assertRaises(Fail) as e:
            fn(*a, **k)
        self.assertEqual(e.exception.status, status, e.exception)
        if words:
            self.assertIn(words, e.exception.body["error"])
        return e.exception

    def setup_goods(self):
        s = Shop("套餐测试企业")
        s.cat = s.post("/categories", {"name": "礼盒分类"})["id"]
        s.a = s.product("可乐", spec="550ml", unit="瓶", barcode="690100000001", buy_price="2", trade_price="10", retail_price="12", min_price="8",
                        units=[{"name": "箱", "factor": "12", "barcode": "690100000012"}])
        s.b = s.product("薯片", spec="100g", unit="袋", barcode="690100000002", buy_price="3", trade_price="20", retail_price="24", min_price="15")
        s.c = s.product("矿泉水", spec="500ml", unit="瓶", barcode="690100000003", buy_price="1", trade_price="15", retail_price="18", min_price="10")
        s.supplier = s.party("supplier", "总供货商")
        s.buyer = s.party("customer", "大客户")
        s.doc("purchase", [(s.a, 100, 2), (s.b, 100, 3), (s.c, 100, 1)], party=s.supplier)
        return s

    def kit_body(self, items, **kw):
        return {
            "name": "夏日组合套餐",
            "trade_price": "36",
            "retail_price": "43.2",
            "items": [{"product": p, "qty": str(q)} for p, q in items],
            **kw,
        }

    def test_crud_search_barcode_and_toggle(self):
        """套餐新建、自动编号、列表搜索、按条码查找、修改组成、启停与日志不泄露价格。"""
        s = self.setup_goods()
        created = s.post("/product-kits", self.kit_body([(s.a, 2), (s.b, 1)], category=s.cat, barcode="690900000001", note="促销装"))
        kid = created["id"]
        self.assertTrue(created["code"].startswith("TC"))
        self.assertEqual(created["version"], 1)

        # 详情核对：包含基本单位、数量与汇总，不出现成本字段
        detail = s.get(f"/product-kits/{kid}")
        self.assertEqual(detail["name"], "夏日组合套餐")
        self.assertEqual(detail["category"], s.cat)
        self.assertEqual(detail["category_name"], "礼盒分类")
        self.assertEqual(detail["barcode"], "690900000001")
        self.assertTrue(detail["active"])
        self.assertTrue(detail["usable"])
        self.assertEqual(D(detail["trade_list_total"]), D("40"))
        self.assertEqual(D(detail["retail_list_total"]), D("48"))
        self.assertEqual([(x["product"], x["unit"], D(x["qty"])) for x in detail["items"]], [(s.a, "瓶", D(2)), (s.b, "袋", D(1))])
        self.assertFalse(keys(detail) & SECRET)

        # 列表搜索：名称、拼音首字母、编号、条码、分类、子商品名称
        for params in ({"q": "夏日"}, {"q": "XRZH"}, {"q": created["code"]}, {"q": "690900000001"}, {"q": "薯片"}, {"category": s.cat}, {"code": "690900000001"}):
            got = s.get("/product-kits", **params)
            self.assertEqual([r["id"] for r in got["rows"]], [kid], params)
            self.assertFalse(keys(got) & SECRET)
        self.assertEqual(s.get("/product-kits", q="不存在的套餐")["count"], 0)

        # 按条码找
        by_code = s.get("/product-kits/barcode", barcode="690900000001")
        self.assertEqual(by_code["id"], kid)
        self.refused(404, "找不到", s.get, "/product-kits/barcode", barcode="690999999999")

        # 修改套餐名称、编号、条码和组成
        updated = s.put(f"/product-kits/{kid}", {
            "code": "KIT-SUMMER-01",
            "name": "夏日升级套餐",
            "barcode": "690900000002",
            "category": s.cat,
            "trade_price": "45",
            "retail_price": "54",
            "note": "含矿泉水",
            "active": True,
            "version": detail["version"],
            "items": [{"product": s.a, "qty": "2"}, {"product": s.b, "qty": "1"}, {"product": s.c, "qty": "1"}],
        })
        self.assertEqual(updated["version"], 2)
        detail2 = s.get(f"/product-kits/{kid}")
        self.assertEqual(detail2["code"], "KIT-SUMMER-01")
        self.assertEqual(detail2["barcode"], "690900000002")
        self.assertEqual(len(detail2["items"]), 3)
        self.assertEqual(D(detail2["trade_list_total"]), D("55"))
        self.refused(404, "找不到", s.get, "/product-kits/barcode", barcode="690900000001")
        self.assertEqual(s.get("/product-kits/barcode", barcode="690900000002")["id"], kid)

        # 启停操作（幂等）
        off = s.post(f"/product-kits/{kid}/status", {"active": False, "version": detail2["version"]})
        self.assertFalse(off["active"])
        self.assertEqual(off["version"], 3)
        off_again = s.post(f"/product-kits/{kid}/status", {"active": False, "version": off["version"]})
        self.assertEqual(off_again["version"], 3)
        self.assertEqual(s.get("/product-kits", active="true")["count"], 0)
        self.assertEqual([r["id"] for r in s.get("/product-kits", active="false")["rows"]], [kid])

        on = s.post(f"/product-kits/{kid}/status", {"active": True, "version": off["version"]})
        self.assertTrue(on["active"])
        self.assertEqual([r["id"] for r in s.get("/product-kits", active="true")["rows"]], [kid])

        # 操作日志不记录敏感金额
        kit_logs = [r for r in s.get("/logs")["rows"] if "套餐" in r["action"]]
        self.assertGreaterEqual(len(kit_logs), 3)
        joined = " ".join(r["detail"] for r in kit_logs)
        for num in ("36", "43.2", "45", "54"):
            self.assertNotIn(num, joined)

    def test_validation_barcode_conflicts_and_disabled_items(self):
        """重复、数量无效、商品/大单位/套餐条码双向冲突、明细商品停用处理。"""
        s = self.setup_goods()
        # 名称空、组成空、数量无效、重复商品、不存在商品、不存在分类
        self.refused(422, "名称", s.post, "/product-kits", self.kit_body([(s.a, 1)], name="   "))
        self.refused(422, "", s.post, "/product-kits", self.kit_body([]))
        self.refused(422, "大于 0", s.post, "/product-kits", self.kit_body([(s.a, 0)]))
        self.refused(422, "", s.post, "/product-kits", self.kit_body([(s.a, -1)]))
        self.refused(422, "重复", s.post, "/product-kits", self.kit_body([(s.a, 1), (s.a, 2)]))
        self.refused(422, "不存在", s.post, "/product-kits", self.kit_body([(9999999, 1)]))
        self.refused(422, "分类", s.post, "/product-kits", self.kit_body([(s.a, 1)], category=9999999))

        # 套餐条码不能与商品条码、大单位条码冲突
        self.refused(409, "条码", s.post, "/product-kits", self.kit_body([(s.a, 1)], barcode="690100000001"))
        self.refused(409, "条码", s.post, "/product-kits", self.kit_body([(s.a, 1)], barcode="690100000012"))

        k1 = s.post("/product-kits", self.kit_body([(s.a, 2), (s.b, 1)], code="KIT-001", barcode="690900000011"))["id"]
        # 套餐编号冲突、套餐之间条码冲突
        self.refused(409, "编号", s.post, "/product-kits", self.kit_body([(s.a, 1)], code="KIT-001"))
        self.refused(409, "条码", s.post, "/product-kits", self.kit_body([(s.a, 1)], barcode="690900000011"))
        # 双向防护：新建/修改商品或大单位时也不能占用已有套餐条码
        self.refused(409, "", s.post, "/products", {"name": "新商品撞条码", "unit": "个", "barcode": "690900000011"})
        self.refused(409, "", s.post, "/products", {"name": "新商品大单位撞条码", "unit": "个", "units": [{"name": "箱", "factor": "10", "barcode": "690900000011"}]})
        self.refused(409, "", s.put, f"/products/{s.c}", {"name": "矿泉水", "unit": "瓶", "barcode": "690900000011"})

        # 套餐引用了分类时，该分类不能被删除
        k_cat = s.post("/product-kits", self.kit_body([(s.a, 1)], category=s.cat))["id"]
        self.refused(409, "", s.call, "DELETE", f"/categories/{s.cat}")
        self.assertTrue(k_cat > 0)

        # 多个套餐可以同时不填条码
        k2 = s.post("/product-kits", self.kit_body([(s.a, 1)], barcode=""))["id"]
        k3 = s.post("/product-kits", self.kit_body([(s.b, 1)], barcode="   "))["id"]
        self.assertNotEqual(k2, k3)

        # 停用商品不能加入新建套餐
        d = s.product("停用样品", unit="个", trade_price="5", retail_price="6", active=False)
        self.refused(409, "已停用", s.post, "/product-kits", self.kit_body([(s.a, 1), (d, 1)]))

        # 套餐创建后，子商品被停用（先清零库存再停用）
        e = s.product("限时赠饮", unit="瓶", trade_price="10", retail_price="12")
        k4 = s.post("/product-kits", self.kit_body([(s.a, 1), (e, 1)], barcode="690900000044", trade_price="18", retail_price="20"))["id"]
        s.put(f"/products/{e}", {"name": "限时赠饮", "unit": "瓶", "trade_price": "10", "retail_price": "12", "active": False})

        # 维护人看得到且标明不可用；销售看不到也用不了
        mgr_detail = s.get(f"/product-kits/{k4}")
        self.assertFalse(mgr_detail["usable"])
        self.assertEqual(mgr_detail["disabled_items"], 1)
        self.refused(409, "已停用", s.post, f"/product-kits/{k4}/expand", {"price_type": "trade", "sets": "1"})

        sales = s.staff("sales")
        self.assertNotIn(k4, [r["id"] for r in sales.get("/product-kits")["rows"]])
        self.refused(409, "已停用", sales.get, f"/product-kits/{k4}")
        self.refused(409, "已停用", sales.get, "/product-kits/barcode", barcode="690900000044")
        self.refused(409, "已停用", sales.post, f"/product-kits/{k4}/expand", {"price_type": "trade", "sets": "1"})

        # 维护人允许停用含停用子商品的套餐，但子商品未恢复前不能重新启用
        s.post(f"/product-kits/{k4}/status", {"active": False})
        self.refused(409, "已停用", s.post, f"/product-kits/{k4}/status", {"active": True})
        # 子商品重新启用后，套餐可恢复启用并展开
        s.put(f"/products/{e}", {"name": "限时赠饮", "unit": "瓶", "trade_price": "10", "retail_price": "12", "active": True})
        s.post(f"/product-kits/{k4}/status", {"active": True})
        self.assertIn(k4, [r["id"] for r in sales.get("/product-kits")["rows"]])
        self.assertEqual(D(sales.post(f"/product-kits/{k4}/expand", {"price_type": "trade", "sets": "1"})["total"]), D("18"))
        self.assertTrue(k1 > 0)

    def test_permissions_and_warehouse_scope(self):
        """维护须 product.edit+price.edit 且不限仓不限本人；销售只读适用套餐；空仓列表无授权。"""
        s = self.setup_goods()
        wh2 = s.warehouse("二号仓")
        active_kit = s.post("/product-kits", self.kit_body([(s.a, 2), (s.b, 1)], barcode="690900000101"))["id"]
        inactive_kit = s.post("/product-kits", self.kit_body([(s.a, 1), (s.b, 1)], barcode="690900000102", active=False))["id"]

        # 合法维护人：老板、管理员、不限仓不限本人的采购员
        admin = s.staff("admin")
        buyer = s.staff("buyer")  # 默认 product.edit + price.edit, own_only=False, warehouses=None
        k_buyer = buyer.post("/product-kits", self.kit_body([(s.a, 1), (s.c, 1)], name="采购建套餐", trade_price="20", retail_price="25"))["id"]
        buyer.post(f"/product-kits/{k_buyer}/status", {"active": False})
        buyer.post(f"/product-kits/{k_buyer}/status", {"active": True})
        admin.put(f"/product-kits/{k_buyer}", self.kit_body([(s.a, 1), (s.c, 1)], name="管理员改套餐", trade_price="20", retail_price="25"))
        # 采购员没有 sale.view + sale.edit，不能调用展开开单接口
        self.refused(403, "", buyer.post, f"/product-kits/{active_kit}/expand", {"price_type": "trade", "sets": "1"})

        # 维护人可用 usable=true 仅筛选适用套餐，分页正确
        self.assertEqual(s.get("/product-kits", usable="true", page=1, size=1)["size"], 1)
        self.assertNotIn(inactive_kit, [r["id"] for r in s.get("/product-kits", usable="true")["rows"]])

        # 通过调整同一员工的角色/权限/数据范围，验证全部拒绝矩阵（控制在试用 5 席位内）
        probe = s.staff("buyer")
        def set_probe(role="buyer", **kw):
            # 同一账号连续模拟不同授权，显式恢复岗位预设，避免上一次的自定义权限残留。
            s.put(f"/members/{probe.account}", {"name": "测试员", "role": role, "active": True,
                                             "perms": None, "own_only": None, **kw})

        # 限仓、空仓、限本人、缺任一维护权限，一律不能维护
        denied_maint = [
            ("buyer", {"warehouses": [s.wh], "own_only": False}),
            ("buyer", {"warehouses": [], "own_only": False}),
            ("buyer", {"warehouses": None, "own_only": True}),
            ("buyer", {"perms": ["product.edit"], "warehouses": None, "own_only": False}),
            ("buyer", {"perms": ["price.edit"], "warehouses": None, "own_only": False}),
            ("manager", {"warehouses": None, "own_only": False}),
            ("sales", {"warehouses": None, "own_only": True}),
            ("keeper", {"warehouses": None, "own_only": False}),
            ("finance", {"warehouses": None, "own_only": False}),
            ("sales", {"perms": ["sale.edit"], "warehouses": None, "own_only": False}),
        ]
        for role, kw in denied_maint:
            set_probe(role, **kw)
            self.refused(403, "", probe.post, "/product-kits", self.kit_body([(s.a, 1)]))
            self.refused(403, "", probe.put, f"/product-kits/{active_kit}", self.kit_body([(s.a, 1)]))
            self.refused(403, "", probe.post, f"/product-kits/{active_kit}/status", {"active": False})

        # 无 sale.view+sale.edit 且无维护权的账号，连读取和展开都拒绝
        denied_read = [
            ("buyer", {"perms": ["product.edit"], "warehouses": None, "own_only": False}),
            ("buyer", {"perms": ["price.edit"], "warehouses": None, "own_only": False}),
            ("buyer", {"warehouses": [], "own_only": False}),
            ("keeper", {"warehouses": None, "own_only": False}),
            ("finance", {"warehouses": None, "own_only": False}),
            ("sales", {"perms": ["sale.edit"], "warehouses": None, "own_only": False}),
            ("sales", {"warehouses": [], "own_only": True}),
        ]
        for role, kw in denied_read:
            set_probe(role, **kw)
            self.refused(403, "", probe.get, "/product-kits")
            self.refused(403, "", probe.get, f"/product-kits/{active_kit}")
            self.refused(403, "", probe.get, "/product-kits/barcode", barcode="690900000101")
            self.refused(403, "", probe.post, f"/product-kits/{active_kit}/expand", {"price_type": "trade", "sets": "1"})

        # 销售员和店长：只能读启用中的适用套餐，不能看停用列表、停用详情或停用条码
        for role in ("sales", "manager"):
            set_probe(role, warehouses=None)
            listed = probe.get("/product-kits")
            self.assertFalse(listed["can_manage"])
            ids = [r["id"] for r in listed["rows"]]
            self.assertIn(active_kit, ids)
            self.assertNotIn(inactive_kit, ids)
            self.refused(403, "", probe.get, "/product-kits", active="false")
            self.refused(409, "停用", probe.get, f"/product-kits/{inactive_kit}")
            self.refused(409, "停用", probe.get, "/product-kits/barcode", barcode="690900000102")
            self.assertEqual(probe.get("/product-kits/barcode", barcode="690900000101")["id"], active_kit)
            self.assertEqual(D(probe.post(f"/product-kits/{active_kit}/expand", {"price_type": "trade", "sets": "1"})["total"]), D("36"))

        # 限仓销售员：只能查和展开自己仓库范围，跨仓参数被拒，且返回的库存按本仓范围计算
        s.doc("transfer", [(s.a, 15)], to_warehouse=wh2)
        set_probe("sales", warehouses=[s.wh])
        det = probe.get(f"/product-kits/{active_kit}", warehouse=s.wh)
        self.assertEqual(D(det["items"][0]["stock"]), D("85"))
        self.refused(403, "仓库", probe.get, f"/product-kits/{active_kit}", warehouse=wh2)
        self.refused(403, "仓库", probe.post, f"/product-kits/{active_kit}/expand", {"price_type": "trade", "sets": "1", "warehouse": wh2})
        exp = probe.post(f"/product-kits/{active_kit}/expand", {"price_type": "trade", "sets": "1", "warehouse": s.wh})
        self.assertEqual(D(exp["items"][0]["stock"]), D("85"))

    def test_expand_precision_and_min_price(self):
        """按标价比例分摊四位单价与分金额；精度不足拒绝不产生价差；禁止绕过最低价。"""
        s = self.setup_goods()
        manager = s.staff("manager")  # 有 sale.view + sale.edit + price.edit，无 price.low
        sales = s.staff("sales")      # 无 price.edit，无 price.low

        # 1) 正常精确展开：可乐 2×10=20, 薯片 1×20=20, 标价合计 40；批发价 36（九折），零售价 43.2（九折）
        kit = s.post("/product-kits", self.kit_body([(s.a, 2), (s.b, 1)], name="经典双享装", trade_price="36", retail_price="43.2"))["id"]
        exp_trade = manager.post(f"/product-kits/{kit}/expand", {"price_type": "trade", "sets": "2"})
        self.assertEqual(D(exp_trade["total"]), D("72"))
        self.assertEqual(D(exp_trade["list_total"]), D("80"))
        self.assertEqual(len(exp_trade["lines"]), 2)
        for raw_line, item in zip(exp_trade["lines"], exp_trade["items"]):
            model = LineIn.model_validate(raw_line)
            self.assertFalse(model.gift)
            self.assertEqual(model.rate, D("100"))
            self.assertIn("经典双享装", model.note)
            self.assertEqual(cents(model.qty * model.price), D(item["amount"]))
        self.assertEqual([(D(x["qty"]), D(x["price"]), D(x["amount"])) for x in exp_trade["items"]],
                         [(D(4), D("9"), D("36")), (D(2), D("18"), D("36"))])
        self.assertEqual(sum((D(x["amount"]) for x in exp_trade["items"]), D(0)), D("72"))

        # 零售价展开：可乐 2×12=24, 薯片 1×24=24, 零售价 43.2, 3 套 = 129.60
        exp_retail = manager.post(f"/product-kits/{kit}/expand", {"price_type": "retail", "sets": "3"})
        self.assertEqual(D(exp_retail["total"]), D("129.6"))
        self.assertEqual([(D(x["qty"]), D(x["price"]), D(x["amount"])) for x in exp_retail["items"]],
                         [(D(6), D("10.8"), D("64.8")), (D(3), D("21.6"), D("64.8"))])

        # 2) 非整分总价（10.125 × 1 = 10.125）必须拒绝；2 套（20.25）精确可展开
        p1 = s.product("豆奶", unit="盒", trade_price="10", retail_price="12")
        p2 = s.product("饼干", unit="盒", trade_price="20", retail_price="24")
        k_frac = s.post("/product-kits", self.kit_body([(p1, 1), (p2, 1)], name="零头检验包", trade_price="10.125", retail_price="0"))["id"]
        e1 = self.refused(422, "精确到分", manager.post, f"/product-kits/{k_frac}/expand", {"price_type": "trade", "sets": "1"})
        self.assertEqual(e1.body.get("code"), "precision")
        exp2 = manager.post(f"/product-kits/{k_frac}/expand", {"price_type": "trade", "sets": "2"})
        self.assertEqual(D(exp2["total"]), D("20.25"))
        self.assertEqual([(D(x["qty"]), D(x["price"]), D(x["amount"])) for x in exp2["items"]],
                         [(D(2), D("3.375"), D("6.75")), (D(2), D("6.75"), D("13.5"))])
        # 未设置零售价时，按零售价展开拒绝
        self.refused(422, "零售价", manager.post, f"/product-kits/{k_frac}/expand", {"price_type": "retail", "sets": "1"})

        # 3) 四位单价无法精确还原分摊行金额（3×10=30, 1×15=15; 100套总价 1000 -> 行1分摊 666.67, 数量 300 -> 2.2222*300=666.66, 2.2223*300=666.69）
        k_imprecise = s.post("/product-kits", self.kit_body([(p1, 3), (s.c, 1)], name="大批量精度包", trade_price="10", retail_price="12"))["id"]
        e2 = self.refused(422, "无法精确还原", s.post, f"/product-kits/{k_imprecise}/expand", {"price_type": "trade", "sets": "100"})
        self.assertEqual(e2.body.get("code"), "precision")

        # 4) 子商品缺少标价时无法按标价比例分摊
        p_noprice = s.product("未定价品", unit="个", trade_price="0", retail_price="10")
        k_noprice = s.post("/product-kits", self.kit_body([(p1, 1), (p_noprice, 1)], name="缺标价包", trade_price="15", retail_price="18"))["id"]
        self.refused(422, "批发价", manager.post, f"/product-kits/{k_noprice}/expand", {"price_type": "trade", "sets": "1"})
        self.assertEqual(D(manager.post(f"/product-kits/{k_noprice}/expand", {"price_type": "retail", "sets": "1"})["total"]), D("18"))

        # 5) 套数无效：0、负数、非整数
        for bad_sets in ("0", "-1", "1.5"):
            self.refused(422, "", manager.post, f"/product-kits/{kit}/expand", {"price_type": "trade", "sets": bad_sets})

        # 6) 禁止绕过最低价：可乐 min=8, 薯片 min=15；标价 2×10 + 1×20 = 40；套餐价 30 -> 可乐分摊 7.5 < 8，薯片分摊 15
        k_low = s.post("/product-kits", self.kit_body([(s.a, 2), (s.b, 1)], name="跌破底价包", trade_price="30", retail_price="30"))["id"]
        e_mgr = self.refused(409, "低于最低售价", manager.post, f"/product-kits/{k_low}/expand", {"price_type": "trade", "sets": "1"})
        self.assertEqual(e_mgr.body.get("code"), "low")
        e_sal = self.refused(409, "低于最低售价", sales.post, f"/product-kits/{k_low}/expand", {"price_type": "trade", "sets": "1"})
        self.assertEqual(e_sal.body.get("code"), "low")
        # 有 price.low 权限的老板仍可按权限展开
        exp_owner = s.post(f"/product-kits/{k_low}/expand", {"price_type": "trade", "sets": "1"})
        self.assertEqual(D(exp_owner["total"]), D("30"))
        self.assertEqual(D(exp_owner["items"][0]["price"]), D("7.5"))

        # 直接复用 Python 函数 allocate_kit_lines 返回真实 LineIn 实例，并支持小数基本单位数量
        kit_meta = {"id": 1, "code": "TC00001", "name": "火锅食材包", "active": True, "trade_price": D("45"), "retail_price": D("54")}
        comp_items = [
            {"product": s.a, "code": "A", "name": "肥牛", "spec": "", "unit": "斤", "qty": D("0.5"), "trade_price": D("40"), "retail_price": D("50"), "min_price": D("30"), "active": True, "stock": D("10")},
            {"product": s.b, "code": "B", "name": "羊肉", "spec": "", "unit": "斤", "qty": D("0.5"), "trade_price": D("60"), "retail_price": D("70"), "min_price": D("40"), "active": True, "stock": D("10")},
        ]
        models, details, total, list_total = allocate_kit_lines(kit_meta, comp_items, price_type="trade", sets=3)
        self.assertEqual(total, D("135.00"))
        self.assertEqual(list_total, D("150"))
        self.assertTrue(all(isinstance(m, LineIn) for m in models))
        self.assertEqual([(m.qty, m.price, d["amount"]) for m, d in zip(models, details)],
                         [(D("1.5"), D("36.0000"), D("54.00")), (D("1.5"), D("54.0000"), D("81.00"))])

    def test_sales_billing_stock_return_and_rejections(self):
        """展开后的真实 LineIn 直接走已有授权销售开单出库，核对子件数量/金额/库存、退货与拒绝场景。"""
        s = self.setup_goods()
        manager = s.staff("manager")  # 有 sale.view + sale.edit + sale.approve + price.edit
        sales = s.staff("sales")      # 无 price.edit
        # 标价：可乐 2×10=20, 薯片 3×20=60, 矿泉水 1×15=15 (合计 95)；批发套餐价 85.50（精确九折：9 / 18 / 13.5，均高于最低价 8 / 15 / 10）
        kit = s.post("/product-kits", self.kit_body([(s.a, 2), (s.b, 3), (s.c, 1)], name="聚会大礼包", trade_price="85.5", retail_price="102.6"))["id"]

        exp = manager.post(f"/product-kits/{kit}/expand", {"price_type": "trade", "sets": "2", "warehouse": s.wh})
        self.assertEqual(D(exp["total"]), D("171"))
        self.assertEqual([(D(x["qty"]), D(x["price"]), D(x["amount"])) for x in exp["items"]],
                         [(D(4), D("9"), D("36")), (D(6), D("18"), D("108")), (D(2), D("13.5"), D("27"))])

        # 无改价权销售直接提交折后展开行到 /docs 会被原销售改价规则拒绝（未附整套信息）
        self.refused(403, "改价", s.doc, "sale", exp["lines"], who=sales, party=s.buyer)

        # 有授权店长直接把展开结果作为 lines 提交开单出库
        sale_id = s.doc("sale", exp["lines"], who=manager, party=s.buyer, approve=True)
        sale = s.get(f"/docs/{sale_id}")
        self.assertEqual(sale["status"], "done")
        self.assertEqual(D(sale["goods"]), D("171"))
        self.assertEqual(D(sale["total"]), D("171"))
        self.assertEqual([(x["product"], D(x["qty"]), D(x["price"]), D(x["amount"])) for x in sale["lines"]],
                         [(s.a, D(4), D("9"), D("36")), (s.b, D(6), D("18"), D("108")), (s.c, D(2), D("13.5"), D("27"))])
        for line in sale["lines"]:
            self.assertIn("聚会大礼包", line["note"])

        # 核对子件库存扣减（整套按子件流转，无新库存账）与全部账目勾稽
        self.assertEqual(s.stock(s.a)[0], D("96"))
        self.assertEqual(s.stock(s.b)[0], D("94"))
        self.assertEqual(s.stock(s.c)[0], D("98"))
        self.assertEqual(s.balance(s.buyer), D("171"))
        check(self, s.id)

        # 按原销售单部分退回（退回 1 套对应子件：2瓶可乐、3袋薯片、1瓶矿泉水）
        turn = manager.get(f"/docs/{sale_id}/turn", to="sale_return")
        ret_lines = [{"product": x["product"], "unit": x["unit"], "qty": str(D(x["qty"]) / 2), "price": x["price"], "src_line": x["src_line"]} for x in turn["lines"]]
        ret_id = s.doc("sale_return", ret_lines, who=manager, party=s.buyer, src=sale_id, approve=True)
        ret = s.get(f"/docs/{ret_id}")
        self.assertEqual(D(ret["total"]), D("85.5"))
        self.assertEqual(s.stock(s.a)[0], D("98"))
        self.assertEqual(s.stock(s.b)[0], D("97"))
        self.assertEqual(s.stock(s.c)[0], D("99"))
        self.assertEqual(s.balance(s.buyer), D("85.5"))
        check(self, s.id)

        # 库存不足拒绝场景：展开 40 套（薯片需要 120 袋 > 当前 97 袋），开单出库必须被拒且不扣任何子件库存
        exp_big = manager.post(f"/product-kits/{kit}/expand", {"price_type": "trade", "sets": "40", "warehouse": s.wh})
        self.refused(409, "库存", s.doc, "sale", exp_big["lines"], who=manager, party=s.buyer, approve=True)
        self.assertEqual(s.stock(s.a)[0], D("98"))
        self.assertEqual(s.stock(s.b)[0], D("97"))
        self.assertEqual(s.stock(s.c)[0], D("99"))
        check(self, s.id)

    def test_checked_kit_price_and_no_loose_component_discount(self):
        s = self.setup_goods()
        seller = s.staff("sales", own_only=False, perms=["sale.view", "sale.edit", "sale.approve"])
        s.put("/settings", {"price_memory": True, "points_rate": "1"})
        kit = s.post("/product-kits", self.kit_body([(s.a, 2), (s.b, 1)]))["id"]
        quoted = seller.post(f"/product-kits/{kit}/expand", {"price_type": "trade", "sets": "1"})
        group = dict(kit=kit, version=quoted["kit"]["version"], sets="1", price_type="trade", first_line=1, last_line=2)
        offer = dict(key=uuid.uuid4().hex, type="sale", approve=True, warehouse=s.wh, party=s.buyer,
                     lines=quoted["lines"], kits=[group])
        self.refused(422, "完整", seller.post, "/docs", offer | {"lines": quoted["lines"][:1]})
        self.refused(422, "重叠", seller.post, "/docs", offer | {"kits": [group, group]})
        for change in ({"price": "8.9"}, {"qty": "3"}, {"rate": "50"}, {"gift": True}, {"unit": "箱"}):
            changed = [quoted["lines"][0] | change, quoted["lines"][1]]
            self.refused(409, "套餐", seller.post, "/docs", offer | {"lines": changed})
        self.refused(422, "零售价", seller.post, "/retail/checkout", offer)
        doc = seller.post("/docs", offer)
        self.assertEqual(doc["id"], seller.post("/docs", offer)["id"])
        view = s.get(f"/docs/{doc['id']}")
        self.assertEqual(D(view["total"]), 36)
        self.assertEqual(view["kits"][0]["kit"], kit)
        self.assertEqual((s.stock(s.a)[0], s.stock(s.b)[0]), (98, 99))
        # 历史记忆及原草稿都不能向单独销售的子商品授予套餐分摊价。
        self.refused(403, "改价", s.doc, "sale", quoted["lines"][:1], party=s.buyer, who=seller)
        draft = seller.post("/docs", offer | {"approve": False, "key": uuid.uuid4().hex})
        path = f"/docs/{draft['id']}"
        self.refused(403, "改价", seller.put, path, offer | {"lines": quoted["lines"][:1], "kits": [], "key": uuid.uuid4().hex})
        seller.put(path, offer | {"approve": False, "key": uuid.uuid4().hex, "note": "保留原套餐"})
        self.assertEqual(s.get(path)["kits"][0]["last_line"], 2)

        retail = seller.post(f"/product-kits/{kit}/expand", {"price_type": "retail", "sets": "1"})
        req = offer | {"key": uuid.uuid4().hex, "kits": [group | {"price_type": "retail"}],
                       "lines": retail["lines"], "paid": "43.2", "paid_fund": s.funds["现金"]}
        receipt = seller.post("/retail/checkout", req)
        self.assertEqual(D(receipt["points"]), D("43.2"))
        self.assertEqual(seller.post("/retail/checkout", req)["id"], receipt["id"])
        ret = seller.post("/retail/return", dict(key=uuid.uuid4().hex, src=receipt["id"], lines=[dict(src_line=1, qty=1)]))
        self.assertEqual((D(ret["paid"]), D(ret["points"])), (D("10.8"), D("-10.8")))
        self.assertEqual((s.stock(s.a)[0], s.stock(s.b)[0]), (97, 98))
        s.post(f"/product-kits/{kit}/status", {"active": False})
        self.refused(409, "重新选择", seller.post, "/docs", offer | {"key": uuid.uuid4().hex})
        self.assertTrue(seller.post("/retail/checkout", req)["repeated"])
        check(self, s.id)

    def test_idempotency_concurrency_isolation_and_move(self):
        """重复提交幂等、并发冲突、版本乐观锁、跨企业 RLS 隔离、erp_app 最小权限、搬库与恢复。"""
        s1, s2 = self.setup_goods(), self.setup_goods()
        key = uuid.uuid4().hex
        body = self.kit_body([(s1.a, 2), (s1.b, 1)], key=key, code="KIT-SAME", barcode="690900000888")
        r1 = s1.post("/product-kits", body)
        r2 = s1.post("/product-kits", body)
        self.assertEqual(r1["id"], r2["id"])
        self.assertTrue(r2.get("repeated"))
        # 同 key 改内容被拒
        self.refused(409, "已经保存", s1.post, "/product-kits", body | {"name": "改了名字"})

        # 并发相同 key / 相同编号 / 相同条码提交，无 500 且只建出一条
        key_c = uuid.uuid4().hex
        body_c = self.kit_body([(s1.a, 1), (s1.c, 1)], key=key_c, code="KIT-RACE", barcode="690900000777")
        def submit_same(_):
            c = Client().login(s1.phone)
            return c.post("/product-kits", body_c)["id"]
        with ThreadPoolExecutor(6) as pool:
            ids = list(pool.map(submit_same, range(6)))
        self.assertEqual(len(set(ids)), 1)

        def submit_clash(i):
            c = Client().login(s1.phone)
            try:
                return ("ok", c.post("/product-kits", self.kit_body([(s1.a, 1)], code="KIT-CLASH", barcode="690900000666", name=f"并发{i}"))["id"])
            except Fail as e:
                return (e.status, e.body["error"])
        with ThreadPoolExecutor(6) as pool:
            res = list(pool.map(submit_clash, range(6)))
        self.assertEqual(sum(1 for x in res if x[0] == "ok"), 1)
        self.assertTrue(all(x[0] in ("ok", 409) for x in res), res)

        # 乐观锁版本冲突
        det = s1.get(f"/product-kits/{r1['id']}")
        s1.put(f"/product-kits/{r1['id']}", self.kit_body([(s1.a, 2), (s1.b, 1)], code="KIT-SAME", barcode="690900000888", name="先改版", version=det["version"]))
        e_stale = self.refused(409, "刚刚改过", s1.put, f"/product-kits/{r1['id']}", self.kit_body([(s1.a, 2)], code="KIT-SAME", barcode="690900000888", name="后改版", version=det["version"]))
        self.assertEqual(e_stale.body.get("code"), "changed")
        self.refused(409, "刚刚改过", s1.post, f"/product-kits/{r1['id']}/status", {"active": False, "version": det["version"]})

        # 跨企业隔离：s2 可用相同编号与条码，但看不到/改不了/展开不了 s1 的套餐，也不能把 s1 的商品或分类放进 s2 的套餐
        r_s2 = s2.post("/product-kits", self.kit_body([(s2.a, 1), (s2.b, 1)], code="KIT-SAME", barcode="690900000888"))
        self.assertNotEqual(r1["id"], r_s2["id"])
        self.refused(404, "找不到", s2.get, f"/product-kits/{r1['id']}")
        self.refused(404, "找不到", s2.put, f"/product-kits/{r1['id']}", self.kit_body([(s2.a, 1)]))
        self.refused(404, "找不到", s2.post, f"/product-kits/{r1['id']}/status", {"active": False})
        self.refused(404, "找不到", s2.post, f"/product-kits/{r1['id']}/expand", {"price_type": "trade", "sets": "1"})
        self.refused(422, "不存在", s2.post, "/product-kits", self.kit_body([(s1.a, 1)]))
        self.refused(422, "分类", s2.post, "/product-kits", self.kit_body([(s2.a, 1)], category=s1.cat))

        # 直连 erp_app 验证 RLS 隔离及最小权限（不能 DELETE product_kit）
        async def check_rls_and_grants():
            conn = await asyncpg.connect(DB.url("erp_app", "biz0"))
            try:
                async with conn.transaction():
                    await conn.execute("SELECT set_config('app.company', $1, true)", str(s2.id))
                    self.assertIsNone(await conn.fetchrow("SELECT id FROM product_kit WHERE id = $1", r1["id"]))
                    self.assertIsNone(await conn.fetchrow("SELECT kit FROM product_kit_item WHERE kit = $1", r1["id"]))
                async with conn.transaction():
                    await conn.execute("SELECT set_config('app.company', $1, true)", str(s1.id))
                    self.assertTrue(await conn.fetchval("SELECT EXISTS(SELECT FROM product_kit WHERE id=$1)", r1["id"]))
                    await conn.execute("SELECT set_config('app.edition', '99', true)")
                    self.assertFalse(await conn.fetchval("SELECT EXISTS(SELECT FROM product_kit)"))
                    self.assertFalse(await conn.fetchval("SELECT EXISTS(SELECT FROM product_kit_item)"))
                    await conn.execute("SELECT set_config('app.id_shift', '1000000000000', true)")
                    self.assertGreater(await conn.fetchval("SELECT extension_id()"), 10**12)
                with self.assertRaises(asyncpg.InsufficientPrivilegeError):
                    async with conn.transaction():
                        await conn.execute("SELECT set_config('app.company', $1, true)", str(s1.id))
                        await conn.execute("DELETE FROM product_kit WHERE id = $1", r1["id"])
            finally:
                await conn.close()
        asyncio.run(check_rls_and_grants())

        # 搬库与单企业恢复验证：product_kit 和 product_kit_item 随企业完整迁移与还原
        before = s1.get(f"/product-kits/{r1['id']}")
        offer = s1.post(f"/product-kits/{r1['id']}/expand", {"price_type": "trade", "sets": "1"})
        group = dict(kit=r1["id"], version=before["version"], sets="1", price_type="trade", first_line=1, last_line=2)
        sold = s1.doc("sale", offer["lines"], party=s1.buyer, kits=[group])
        before = s1.get(f"/product-kits/{r1['id']}")
        self.assertEqual([D(x["stock"]) for x in before["items"]], [98, 99])
        asyncio.run(move(s1.id, "biz1"))
        self.assertEqual(s1.get(f"/docs/{sold}")["kits"][0]["kit"], r1["id"])
        self.assertEqual(s1.get(f"/product-kits/{r1['id']}"), before)
        self.assertEqual(D(s1.post(f"/product-kits/{r1['id']}/expand", {"price_type": "trade", "sets": "1"})["total"]), D("36"))
        asyncio.run(move(s1.id, "biz0"))
        self.assertEqual(s1.get(f"/docs/{sold}")["kits"][0]["kit"], r1["id"])
        self.assertEqual(s1.get(f"/product-kits/{r1['id']}"), before)

        # 用 biz1 充当备份库做单企业恢复验证
        async def backup_and_restore():
            a, b = [await asyncpg.connect(DB.url("erp_owner", n)) for n in ("biz0", "biz1")]
            try:
                await copy(a, b, s1.id)
            finally:
                await a.close()
                await b.close()
        asyncio.run(backup_and_restore())
        s1.post(f"/product-kits/{r1['id']}/status", {"active": False})
        self.assertFalse(s1.get(f"/product-kits/{r1['id']}")["active"])
        asyncio.run(restore(s1.id, DB.url("erp_owner", "biz1"), lambda _: True))
        self.assertEqual(s1.get(f"/docs/{sold}")["kits"][0]["kit"], r1["id"])
        self.assertTrue(s1.get(f"/product-kits/{r1['id']}")["active"])
        self.assertEqual(s2.get(f"/product-kits/{r_s2['id']}")["code"], "KIT-SAME")
        check(self, s1.id)
        check(self, s2.id)

    def test_barcode_guard_takes_one_lock_per_company(self):
        """条码再多也只占一把锁：导入、搬家和恢复会一次写上万个，占满锁表时整个库都报错。存商品互不等待，存套餐要等存完再核对。"""
        s = self.setup_goods()
        item = "INSERT INTO product(company, code, name, unit, barcode) VALUES ($1, $2::text, $2::text, '个', $2::text)"
        kit = "INSERT INTO product_kit(company, code, name, barcode, trade_price, retail_price) VALUES ($1, $2::text, $2::text, $2::text, 1, 1)"

        async def go():
            a, b = [await asyncpg.connect(DB.url("postgres", "biz0")) for _ in range(2)]
            try:
                for c in (a, b):
                    await c.execute("SELECT set_config('app.company', $1, false)", str(s.id))
                async with a.transaction():
                    await a.executemany(item, [(s.id, f"6920{n:08d}") for n in range(300)])
                    self.assertEqual(await a.fetchval("SELECT count(*) FROM pg_locks WHERE pid = pg_backend_pid() AND locktype = 'advisory'"), 1)
                    await asyncio.wait_for(b.execute(item, s.id, "692100000000"), 5)      # 别人照样存商品
                    late = asyncio.create_task(b.execute(kit, s.id, "692000000007"))
                    self.assertFalse((await asyncio.wait({late}, timeout=0.3))[0], "套餐要等商品存完")
                with self.assertRaisesRegex(asyncpg.UniqueViolationError, "已经用在商品上"):
                    await asyncio.wait_for(late, 5)
                async with b.transaction():
                    await b.execute(kit, s.id, "692200000000")
                    late = asyncio.create_task(a.execute(item, s.id, "692200000000"))
                    self.assertFalse((await asyncio.wait({late}, timeout=0.3))[0], "商品要等套餐存完")
                with self.assertRaisesRegex(asyncpg.UniqueViolationError, "已经用在套餐上"):
                    await asyncio.wait_for(late, 5)
            finally:
                await a.close()
                await b.close()
        asyncio.run(go())

    def test_saving_a_kit_and_editing_its_goods_never_block_each_other(self):
        """改商品是先锁商品、再核对条码。存套餐也按这个先后，反过来就会互相等死，两边都存不上。"""
        s = self.setup_goods()
        kit = s.post("/product-kits", self.kit_body([(s.a, 1), (s.b, 1)], barcode="690900000001"))["id"]

        async def go():
            conn = await asyncpg.connect(DB.url("postgres", "biz0"))
            try:
                for save in (lambda: s.post("/product-kits", self.kit_body([(s.a, 1)], name="新套餐", barcode="690900000002")),
                             lambda: s.put(f"/product-kits/{kit}", self.kit_body([(s.b, 1), (s.a, 2)], barcode="690900000003"))):
                    async with conn.transaction():
                        await conn.execute("SELECT set_config('app.company', $1, true)", str(s.id))
                        await conn.execute("UPDATE product SET code = code WHERE company = $1 AND id = $2", s.id, s.a)
                        saving = asyncio.create_task(asyncio.to_thread(save))
                        self.assertFalse((await asyncio.wait({saving}, timeout=0.3))[0], "套餐要等手上的商品存完")
                        await asyncio.wait_for(conn.execute("UPDATE product_unit SET barcode = barcode WHERE company = $1 AND product = $2", s.id, s.a), 5)
                    await asyncio.wait_for(saving, 5)
            finally:
                await conn.close()
        asyncio.run(go())

    def test_editing_goods_never_waits_for_documents_that_use_them(self):
        """单据和套餐存的时候会轻轻锁住里面的商品。改名称、价格不用等它们，只有改编号才要。"""
        s = self.setup_goods()
        goods = {"name": "可乐", "unit": "瓶", "barcode": "690100000001", "retail_price": "13", "trade_price": "10", "min_price": "8"}

        async def go():
            conn = await asyncpg.connect(DB.url("postgres", "biz0"))
            try:
                async with conn.transaction():
                    await conn.execute("SELECT 1 FROM product WHERE company = $1 AND id = $2 FOR KEY SHARE", s.id, s.a)
                    await asyncio.wait_for(asyncio.to_thread(s.put, f"/products/{s.a}", goods), 5)
                    renamed = asyncio.create_task(asyncio.to_thread(s.put, f"/products/{s.a}", goods | {"code": "COLA"}))
                    self.assertFalse((await asyncio.wait({renamed}, timeout=0.3))[0])
                await asyncio.wait_for(renamed, 5)
            finally:
                await conn.close()
        asyncio.run(go())
        p = s.get(f"/products/{s.a}")
        self.assertEqual((p["code"], D(p["retail_price"])), ("COLA", 13))

    def test_barcode_lock_upgrade_waits_for_open_writes(self):
        """升级换触发器时先等手上的商品存完：新旧两版的锁互相看不见，交替那一刻会放进重复的条码。"""
        s = self.setup_goods()
        folder = Path(erp.__file__).parent / "migrations/biz"
        old = (folder / "0038_kit_image.sql").read_text()
        old = old[old.index("CREATE OR REPLACE FUNCTION check_product_kit_barcode"):]
        old, new = old[:old.index("END $$;") + 7], (folder / "0046_kit_barcode_lock.sql").read_text()

        async def upgrade(conn):
            async with conn.transaction():
                await conn.execute(new)

        async def go():
            a, b = [await asyncpg.connect(DB.url("postgres", "biz0")) for _ in range(2)]
            try:
                for c in (a, b):
                    await c.execute("SELECT set_config('app.company', $1, false)", str(s.id))
                await b.execute(old)
                async with a.transaction():
                    await a.execute("INSERT INTO product(company, code, name, unit, barcode) VALUES ($1, '升级', '升级', '个', '692300000000')", s.id)
                    task = asyncio.create_task(upgrade(b))
                    self.assertFalse((await asyncio.wait({task}, timeout=0.3))[0], "要等商品存完再换")
                await asyncio.wait_for(task, 5)
                with self.assertRaisesRegex(asyncpg.UniqueViolationError, "已经用在商品上"):
                    await b.execute("INSERT INTO product_kit(company, code, name, barcode, trade_price, retail_price) VALUES ($1, '升级', '升级', '692300000000', 1, 1)", s.id)
            finally:
                await upgrade(b)
                await a.close()
                await b.close()
        asyncio.run(go())

    def test_barcode_lock_upgrade_gives_way(self):
        """搬家、恢复和注销先删单位再删商品，和改商品的先后相反。升级等的时候不占着一张表，两边都不会被退回，别人照常存商品。"""
        s = self.setup_goods()
        new = (Path(erp.__file__).parent / "migrations/biz/0046_kit_barcode_lock.sql").read_text()

        async def upgrade(conn, sql=new):
            async with conn.transaction():
                await conn.execute(sql)

        async def go():
            a, b, c = [await asyncpg.connect(DB.url("postgres", "biz0")) for _ in range(3)]
            try:
                clearing = a.transaction()
                await clearing.start()
                await a.execute("DELETE FROM product_unit WHERE company = $1", s.id)
                with self.assertRaisesRegex(asyncpg.RaiseError, "再执行一次"):
                    await asyncio.wait_for(upgrade(b, new.replace("1..200", "1..2")), 5)
                task = asyncio.create_task(upgrade(b))
                await asyncio.sleep(0.2)
                for conn in (c, a):
                    await asyncio.wait_for(conn.execute("DELETE FROM product WHERE company = $1 AND false", s.id), 3)
                self.assertFalse(task.done(), "单位还没删完，不能换")
                await clearing.rollback()
                await asyncio.wait_for(task, 5)
            finally:
                for conn in (a, b, c):
                    await conn.close()
        asyncio.run(go())


if __name__ == "__main__":
    unittest.main()
