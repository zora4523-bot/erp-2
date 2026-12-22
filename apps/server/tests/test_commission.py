"""员工与业务员提成：版本化方案、净销/毛利口径、退货冲回、权限与禁成本、分页合计、跨企业与搬库恢复。"""
import asyncio
import datetime as dt
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor

import asyncpg

from .support import CHECKS, DB, D, Client, Fail, Shop, check, rows

from erp.move import copy, move, restore  # noqa: E402

SECRET = {"cost", "buy_price", "profit", "gross", "stock_value", "all_value", "last"}


def keys(x) -> set[str]:
    if isinstance(x, dict):
        return set(x) | {k for v in x.values() for k in keys(v)}
    return {k for v in x for k in keys(v)} if isinstance(x, list) else set()


def shift(day_iso: str, delta: int) -> str:
    return (dt.date.fromisoformat(day_iso) + dt.timedelta(days=delta)).isoformat()


class Commission(unittest.TestCase):
    def refused(self, status, words, fn, *a, **k):
        with self.assertRaises(Fail) as e:
            fn(*a, **k)
        self.assertEqual(e.exception.status, status, e.exception)
        if words:
            self.assertIn(words, e.exception.body["error"])
        return e.exception

    def test_unconfigured_plan_lifecycle_resave_and_concurrency(self):
        """未设方案不自动发钱；版本化新增、再次保存、停用、设止期、边界校验与并发提交。"""
        s = Shop("提成方案测试")
        p = s.product("矿泉水", buy_price="4", trade_price="10")
        c, v = s.party("customer", "客户甲"), s.party("supplier", "总代")
        alice = s.staff("sales", name="小王")
        s.doc("purchase", [(p, 100, 4)], party=v, date=shift(s.today, -30))

        d1 = shift(s.today, -20)
        d2 = shift(s.today, -10)
        d3 = s.today
        s.doc("sale", [(p, 10, 10)], party=c, salesman=alice.account, date=d1)
        s.doc("sale", [(p, 10, 10)], party=c, salesman=alice.account, date=d2)
        s.doc("sale", [(p, 10, 10)], party=c, salesman=alice.account, date=d3)

        # 未设方案：销售额正常统计，提成全为 0，不会自动发钱
        empty = s.get("/reports/commission", since=d1, until=d3)
        self.assertEqual(D(empty["net_sales"]), D("300"))
        self.assertEqual(D(empty["commission"]), D("0"))
        self.assertEqual(empty["unconfigured_docs"], 3)
        self.assertEqual(D(empty["rows"][0]["commission"]), D("0"))

        # 参数边界校验：比例 0..100，停用日期不能早于生效日期，不存在员工拒绝
        self.refused(422, "", s.post, "/commission/plans", {"basis": "sales", "rate": "-0.01", "effective_from": d1})
        self.refused(422, "", s.post, "/commission/plans", {"basis": "sales", "rate": "100.01", "effective_from": d1})
        self.refused(422, "", s.post, "/commission/plans", {"basis": "bad", "rate": "5", "effective_from": d1})
        self.refused(422, "不能早于", s.post, "/commission/plans", {"basis": "sales", "rate": "5", "effective_from": d2, "effective_to": d1})
        self.refused(422, "员工不存在", s.post, "/commission/plans", {"account": 99999999, "basis": "sales", "rate": "5", "effective_from": d1})

        # 结账日期限制
        s.put("/settings", {"lock_date": d1})
        self.refused(409, "结账", s.post, "/commission/plans", {"basis": "sales", "rate": "5", "effective_from": d1})
        s.put("/settings", {"lock_date": ""})

        # 1. 新增默认方案 v1（生效 d1，按净销 5%），带 key 再次保存应幂等
        k1 = uuid.uuid4().hex
        p1 = s.post("/commission/plans", {"key": k1, "basis": "sales", "rate": "5", "effective_from": d1, "note": "首版"})
        self.assertEqual(p1["version"], 1)
        self.assertNotIn("repeated", p1)
        p1_again = s.post("/commission/plans", {"key": k1, "basis": "sales", "rate": "5", "effective_from": d1, "note": "首版"})
        self.assertEqual((p1_again["id"], p1_again["repeated"]), (p1["id"], True))
        # 同 key 改内容必须报错
        self.refused(409, "保存过", s.post, "/commission/plans", {"key": k1, "basis": "sales", "rate": "8", "effective_from": d1})
        # 不同 key 同生效日或更早生效日，不能无声覆盖旧期间
        self.refused(409, "晚于", s.post, "/commission/plans", {"basis": "sales", "rate": "8", "effective_from": d1})
        self.refused(409, "晚于", s.post, "/commission/plans", {"basis": "sales", "rate": "8", "effective_from": shift(d1, -1)})

        # 2. 新增默认方案 v2（生效 d2，按净销 10%）：d1 仍按 5%，d2/d3 按 10%
        p2 = s.post("/commission/plans", {"basis": "sales", "rate": "10", "effective_from": d2})
        self.assertEqual(p2["version"], 2)
        rep = s.get("/reports/commission", since=d1, until=d3)
        self.assertEqual(D(rep["commission"]), D("25"))  # 100*5% + 100*10% + 100*10%

        # 不能在 v1 和 v2 之间偷偷插入日期篡改旧期间
        self.refused(409, "晚于", s.post, "/commission/plans", {"basis": "sales", "rate": "7", "effective_from": shift(d1, 5)})

        # 3. 给 v2 设置止期 effective_to = d2：d1 仍用 v1(5%)，d2 用 v2(10%)，d3 不再复活 v1 -> 0！
        stop_v2 = s.post(f"/commission/plans/{p2['id']}/disable", {"effective_to": d2, "rev": p2["rev"]})
        self.assertEqual(stop_v2["effective_to"], d2)
        # 重复设置同一止期幂等
        stop_v2_again = s.post(f"/commission/plans/{p2['id']}/disable", {"effective_to": d2})
        self.assertTrue(stop_v2_again["repeated"])
        rep_stopped = s.get("/reports/commission", since=d1, until=d3)
        self.assertEqual(D(rep_stopped["commission"]), D("15"))  # d1:5 + d2:10 + d3:0
        self.assertEqual(rep_stopped["unconfigured_docs"], 1)

        # 4. 立即停用 v2，则 v2 失效，d2 和 d3 回落到仍在生效的 v1(5%)
        dis_v2 = s.post(f"/commission/plans/{p2['id']}/disable", {})
        self.assertFalse(dis_v2["active"])
        dis_v2_again = s.post(f"/commission/plans/{p2['id']}/disable", {})
        self.assertTrue(dis_v2_again["repeated"])
        self.assertEqual(D(s.get("/reports/commission", since=d1, until=d3)["commission"]), D("15"))  # 3 * 5

        # 5. 立即停用 v1 -> 全部回到 0
        s.post(f"/commission/plans/{p1['id']}/disable", {})
        self.assertEqual(D(s.get("/reports/commission", since=d1, until=d3)["commission"]), D("0"))

        # 6. 边界比例 0% 和 100% + 并发提交测试（同 key 与不同 key 撞同一生效日）
        p_zero = s.post("/commission/plans", {"account": alice.account, "basis": "sales", "rate": "0", "effective_from": d1})
        self.assertEqual(D(s.get("/reports/commission", since=d1, until=d1)["commission"]), D("0"))
        self.assertEqual(s.get("/reports/commission", since=d1, until=d1)["unconfigured_docs"], 0)
        s.post(f"/commission/plans/{p_zero['id']}/disable", {})

        same_key = uuid.uuid4().hex
        with ThreadPoolExecutor(4) as pool:
            futs = [pool.submit(Client().login(s.phone).post, "/commission/plans", {"key": same_key, "account": alice.account, "basis": "sales", "rate": "100", "effective_from": d1}) for _ in range(4)]
            got = [f.result() for f in futs]
        self.assertEqual(len({x["id"] for x in got}), 1)
        self.assertEqual(D(s.get("/reports/commission", since=d1, until=d1)["commission"]), D("100"))

        def race_create(_):
            try:
                Client().login(s.phone).post("/commission/plans", {"account": alice.account, "basis": "sales", "rate": "6", "effective_from": d2})
                return 200
            except Fail as e:
                return e.status

        with ThreadPoolExecutor(4) as pool:
            statuses = list(pool.map(race_create, range(4)))
        self.assertEqual(statuses.count(200), 1)
        self.assertEqual(statuses.count(409), 3)
        check(self, s.id)

    def test_sales_profit_returns_rounding_and_maker_vs_salesman(self):
        """审核销售与退货口径、草稿作废排除、按制单人/业务员切换、原单退货按原业绩人与原方案冲回、毛利实际成本、舍入及不动资金。"""
        s = Shop("提成口径测试")
        p = s.product("红茶", buy_price="5", trade_price="12")
        p_gift = s.product("赠品杯", buy_price="3", trade_price="5")
        c, v = s.party("customer", "王记"), s.party("supplier", "总代")
        wh2 = s.warehouse("二仓")
        alice = s.staff("sales", name="小王", perms=["sale.view", "sale.edit", "sale.approve", "price.edit", "stock.view", "customer.edit"], own_only=False)
        bob = s.staff("sales", name="小李", perms=["sale.view", "sale.edit", "sale.approve", "price.edit", "stock.view", "customer.edit"], own_only=False)

        d0 = shift(s.today, -20)
        d1 = shift(s.today, -15)
        d2 = shift(s.today, -5)
        d3 = s.today

        # 经典移动平均成本：10@5 + 10@9 => 均价 7；赠品杯 10@3 => 均价 3
        s.doc("purchase", [(p, 10, 5), (p_gift, 10, 3)], party=v, date=d0)
        s.doc("purchase", [(p, 10, 9)], party=v, warehouse=wh2, date=d0)

        # 方案：
        # 默认方案 v1 (d1起): 按净销售额 5%
        # 默认方案 v2 (d2起): 按毛利 20%
        # 小王个人方案 v1 (d1起): 按毛利 10%
        # 小王个人方案 v2 (d2起): 按净销售额 8%
        s.post("/commission/plans", {"basis": "sales", "rate": "5", "effective_from": d1})
        s.post("/commission/plans", {"basis": "profit", "rate": "20", "effective_from": d2})
        s.post("/commission/plans", {"account": alice.account, "basis": "profit", "rate": "10", "effective_from": d1})
        s.post("/commission/plans", {"account": alice.account, "basis": "sales", "rate": "8", "effective_from": d2})

        # 单1 (d1): 制单人=小李(bob), 业务员=小王(alice), 3@12 + 赠品1 + 优惠2 + 运费5 -> goods=36, total=39, cost=3*7+3=24, profit=15
        # 按业务员(小王, d1方案=毛利10%): 15 * 10% = 1.50
        # 按制单人(小李, d1默认=净销5%): 39 * 5% = 1.95
        sale1 = s.doc(
            "sale",
            [{"product": p, "qty": "3", "price": "12"}, {"product": p_gift, "qty": "1", "gift": True}],
            who=bob,
            party=c,
            salesman=alice.account,
            discount="2",
            fee="5",
            date=d1,
        )

        # 之后大幅涨价进货 3@27，均价变化，但不应改变单1及其原单退货的实际流水成本！
        s.doc("purchase", [(p, 3, 27)], party=v, date=d1)

        # 单2 (d2): 原单退货(src=sale1)，由老板制单、业务员故意填小李(bob)，退红茶 1@12（按原单优惠分摊0.67 -> total=11.33, cost=7）
        # 原单退货必须按原业绩人 & 原单日期 d1 的方案冲回：
        #   net_sales = -11.33, cost = -7.00, profit = -4.33
        #   按业务员: 归属小王(原业务员), 用小王 d1 方案(毛利10%): round(-4.33 * 10%, 2) = -0.43
        #   按制单人: 归属小李(原制单人), 用小李 d1 默认方案(净销5%): round(-11.33 * 5%, 2) = -0.57
        ret1 = s.doc(
            "sale_return",
            [{"product": p, "qty": "1", "price": "12", "src_line": 1}],
            who=s,
            party=c,
            salesman=bob.account,
            src=sale1,
            discount="0.67",
            date=d2,
        )

        # 单3 (d2, 二仓): 业务员=小李, 制单人=小王, 1@10.01 (cost=均价 -> 查单据实际 cost), 验证按 d2 默认毛利20% 和小王 d2 净销8%
        sale3 = s.doc("sale", [(p, 1, "10.01")], who=alice, party=c, warehouse=wh2, salesman=bob.account, date=d2)
        d3_info = s.get(f"/docs/{sale3}")
        s3_cost = D(d3_info["cost"])
        s3_profit = D("10.01") - s3_cost

        # 单4 (d3): 小王业务员无原单退货 1@10.01 -> 按 d3 小王方案(净销8%): round(-10.01 * 8%, 2) = -0.80
        # 同时有一笔 d3 小王销售 1@10.01 -> round(+10.01 * 8%, 2) = +0.80，全退精确抵零！
        sale4 = s.doc("sale", [(p, 1, "10.01")], who=alice, party=c, salesman=alice.account, date=d3)
        ret4 = s.doc("sale_return", [{"product": p, "qty": "1", "price": "10.01", "src_line": 1}], who=alice, party=c, salesman=alice.account, src=sale4, date=d3)

        # 草稿、作废、销售订单都不参与！
        s.doc("sale", [(p, 2, 99)], party=c, salesman=alice.account, date=d2, approve=False)
        void_sale = s.doc("sale", [(p, 1, 99)], party=c, salesman=alice.account, date=d2)
        s.act(void_sale, "void")
        s.doc("sale_order", [(p, 5, 99)], party=c, salesman=alice.account, date=d2)

        # 确认没有生成任何工资或资金流水
        cash_before = s.get("/cash")["count"]

        # 1) 按业务员汇总（全期间 d1..d3）
        by_sales = s.get("/reports/commission", since=d1, until=d3, by="salesman")
        self.assertEqual(by_sales["rounding"], "per_doc_half_up")
        rows_s = {r["account"]: r for r in by_sales["rows"]}
        self.assertEqual(set(rows_s), {alice.account, bob.account})
        # 小王: sale1(+39, cost 24, profit 15, comm +1.50) + ret1(-11.33, cost -7, profit -4.33, comm -0.43) + sale4(+10.01, comm +0.80) + ret4(-10.01, comm -0.80)
        self.assertEqual(D(rows_s[alice.account]["net_sales"]), D("27.67"))
        self.assertEqual(D(rows_s[alice.account]["cost"]), D("17"))
        self.assertEqual(D(rows_s[alice.account]["profit"]), D("10.67"))
        self.assertEqual(D(rows_s[alice.account]["commission"]), D("1.07"))
        self.assertEqual((rows_s[alice.account]["sale_docs"], rows_s[alice.account]["return_docs"]), (2, 2))
        # 小李: sale3(+10.01, cost s3_cost, profit s3_profit, d2默认毛利20%)
        bob_comm = (s3_profit * D("20") / D("100")).quantize(D("0.01"), rounding="ROUND_HALF_UP")
        self.assertEqual(D(rows_s[bob.account]["net_sales"]), D("10.01"))
        self.assertEqual(D(rows_s[bob.account]["commission"]), bob_comm)
        self.assertEqual(D(by_sales["commission"]), D("1.07") + bob_comm)

        # 仅查退货当日 d2（业务员口径）：ret1 归属小王且用 d1 方案(毛利10%)，不是小李也不是 d2 方案！
        only_d2 = s.get("/reports/commission", since=d2, until=d2, by="salesman", view="detail")
        d2_map = {r["id"]: r for r in only_d2["rows"]}
        self.assertEqual(set(d2_map), {ret1, sale3})
        self.assertEqual(d2_map[ret1]["account"], alice.account)
        self.assertEqual(d2_map[ret1]["plan_date"], d1)
        self.assertEqual((d2_map[ret1]["plan_basis"], D(d2_map[ret1]["plan_rate"])), ("profit", D("10")))
        self.assertEqual(D(d2_map[ret1]["commission"]), D("-0.43"))
        self.assertEqual(d2_map[ret1]["src"], sale1)
        self.assertEqual(d2_map[ret1]["src_date"], d1)

        # 2) 按制单人汇总（全期间 d1..d3）
        by_maker = s.get("/reports/commission", since=d1, until=d3, by="maker")
        rows_m = {r["account"]: r for r in by_maker["rows"]}
        self.assertEqual(set(rows_m), {alice.account, bob.account})
        # 小李制单: sale1(+39, comm +1.95) + ret1(-11.33, 按原制单人小李 & d1默认净销5%, comm -0.57) -> net comm = 1.38
        self.assertEqual(D(rows_m[bob.account]["net_sales"]), D("27.67"))
        self.assertEqual(D(rows_m[bob.account]["commission"]), D("1.38"))
        # 小王制单: sale3(+10.01, 小王d2净销8% -> 0.80) + sale4(+0.80) + ret4(-0.80) -> net comm = 0.80
        self.assertEqual(D(rows_m[alice.account]["commission"]), D("0.80"))

        # 3) 按仓库过滤（二仓只有 sale3）
        only_wh2 = s.get("/reports/commission", since=d1, until=d3, by="salesman", warehouse=wh2)
        self.assertEqual(only_wh2["docs"], 1)
        self.assertEqual(D(only_wh2["net_sales"]), D("10.01"))
        self.assertEqual(D(only_wh2["commission"]), bob_comm)

        # 4) 仅计算展示，未生成资金单据且所有账目一致
        self.assertEqual(s.get("/cash")["count"], cash_before)
        check(self, s.id)

    def test_permissions_scope_warehouses_and_cost_masking(self):
        """权限校验、本人范围、仓库范围（含空列表无授权）及禁看成本不泄露毛利或可反推毛利的提成。"""
        s = Shop("权限与禁成本测试")
        wh2 = s.warehouse("分仓")
        p = s.product("可乐", buy_price="4", trade_price="10")
        c, v = s.party("customer", "甲客户"), s.party("supplier", "总代")
        s.doc("purchase", [(p, 50, 4)], party=v)
        s.doc("transfer", [(p, 20)], to_warehouse=wh2)

        alice = s.staff("sales", name="业务甲", perms=["report.view", "sale.view", "sale.edit", "stock.view", "customer.edit"], see_cost=False, own_only=True)
        bob = s.staff("sales", name="业务乙", perms=["report.view", "sale.view", "sale.edit", "stock.view", "customer.edit"], see_cost=False, own_only=False)
        day = {"since": shift(s.today, -5), "until": s.today}

        d1 = shift(s.today, -2)
        d2 = s.today
        # 默认方案: d1 起按净销 5%；业务乙个人方案: d1 起按毛利 20%
        s.post("/commission/plans", {"basis": "sales", "rate": "5", "effective_from": d1})
        s.post("/commission/plans", {"account": bob.account, "basis": "profit", "rate": "20", "effective_from": d1})

        # 主仓: 业务甲卖 10@10 (净销100, 毛利60, 方案=默认净销5% -> 提成 5.00)
        # 主仓: 业务乙卖 10@10 (净销100, 毛利60, 方案=个人毛利20% -> 提成 12.00)
        # 分仓: 业务甲卖 5@10 (净销50, 毛利30, 方案=默认净销5% -> 提成 2.50)
        s.doc("sale", [(p, 10, 10)], party=c, warehouse=s.wh, salesman=alice.account, date=d1)
        s.doc("sale", [(p, 10, 10)], party=c, warehouse=s.wh, salesman=bob.account, date=d1)
        s.doc("sale", [(p, 5, 10)], party=c, warehouse=wh2, salesman=alice.account, date=d2)

        # 未登录拒绝
        self.refused(401, "请先登录", Client().get, "/reports/commission", **day)
        self.refused(401, "请先登录", Client().get, "/commission/plans")

        # 缺少 report.view 或 sale.view 拒绝
        no_report = s.staff("sales", perms=["sale.view"], see_cost=True, own_only=False)
        no_sale = s.staff("sales", perms=["report.view"], see_cost=True, own_only=False)
        self.refused(403, "查看报表", no_report.get, "/reports/commission", **day)
        self.refused(403, "查看销售单", no_sale.get, "/reports/commission", **day)
        self.refused(403, "查看报表", no_report.get, "/commission/plans")
        s.put(f"/members/{no_report.account}", {"name": "x", "role": "sales", "active": False})
        s.put(f"/members/{no_sale.account}", {"name": "y", "role": "sales", "active": False})

        # 设置提成方案必须完整授权的 setting.edit（不能 own_only、不能限仓、不能空仓、不能禁成本）
        for kw in (
            {"perms": ["report.view", "sale.view"], "see_cost": True, "own_only": False},
            {"perms": ["setting.edit"], "see_cost": True, "own_only": True},
            {"perms": ["setting.edit"], "see_cost": True, "own_only": False, "warehouses": [s.wh]},
            {"perms": ["setting.edit"], "see_cost": False, "own_only": False},
        ):
            u = s.staff("sales", **kw)
            self.refused(403, "", u.post, "/commission/plans", {"basis": "sales", "rate": "3", "effective_from": d2})
            s.put(f"/members/{u.account}", {"name": "u", "role": "sales", "active": False})

        # 空仓库列表（warehouses = '{}'）：查报表和方案均无授权（0条），改方案 403！
        empty_wh = s.staff("sales", perms=["report.view", "sale.view", "setting.edit"], see_cost=True, own_only=False)
        rows("UPDATE member SET warehouses = '{}' WHERE company = $1 AND account = $2", s.id, empty_wh.account)
        self.refused(403, "", empty_wh.post, "/commission/plans", {"basis": "sales", "rate": "3", "effective_from": d2})
        self.assertEqual(empty_wh.get("/reports/commission", **day)["docs"], 0)
        self.assertEqual(empty_wh.get("/reports/commission", **day, view="detail")["rows"], [])
        self.assertEqual(empty_wh.get("/commission/plans")["rows"], [])
        s.put(f"/members/{empty_wh.account}", {"name": "e", "role": "sales", "active": False})

        # 仓库范围生效：仅授权分仓的财务只看到分仓 1 单（50元）
        fin_wh2 = s.staff("finance", warehouses=[wh2])
        r_wh2 = fin_wh2.get("/reports/commission", **day)
        self.assertEqual((r_wh2["docs"], D(r_wh2["net_sales"]), D(r_wh2["commission"])), (1, D("50"), D("2.5")))
        self.assertEqual(fin_wh2.get("/reports/commission", **day, warehouse=s.wh)["docs"], 0)
        s.put(f"/members/{fin_wh2.account}", {"name": "f", "role": "finance", "active": False})

        # 本人岗位只显示自己（alice: own_only=True, see_cost=False, 仅使用净销方案 -> 可见自己的净销提成 7.50，无任何成本毛利字段，看不到 bob 的方案和单据）
        a_sum = alice.get("/reports/commission", **day)
        self.assertFalse(keys(a_sum) & SECRET)
        self.assertEqual([r["account"] for r in a_sum["rows"]], [alice.account])
        self.assertEqual((D(a_sum["net_sales"]), D(a_sum["commission"]), a_sum["commission_masked"]), (D("150"), D("7.5"), False))
        self.assertEqual(alice.get("/reports/commission", **day, account=bob.account)["docs"], 0)
        a_plans = alice.get("/commission/plans")["rows"]
        self.assertTrue(all(r["account"] in (None, alice.account) for r in a_plans))

        # 禁看成本但看全员（bob: see_cost=False, own_only=False）：
        # - 响应中绝不出现 cost/profit/gross 等字段
        # - 业务甲仅用净销方案 -> 业务甲行可见提成 7.50
        # - 业务乙使用毛利方案 -> 业务乙行不返回 commission，且全表总计因含毛利方案不返回 commission！
        b_sum = bob.get("/reports/commission", **day)
        self.assertFalse(keys(b_sum) & SECRET)
        self.assertNotIn("commission", b_sum)
        self.assertTrue(b_sum["commission_masked"])
        b_rows = {r["account"]: r for r in b_sum["rows"]}
        self.assertEqual((D(b_rows[alice.account]["commission"]), b_rows[alice.account]["commission_masked"]), (D("7.5"), False))
        self.assertNotIn("commission", b_rows[bob.account])
        self.assertTrue(b_rows[bob.account]["commission_masked"])

        # 明细视图同样严格隐藏毛利方案单据的 commission
        b_det = bob.get("/reports/commission", **day, view="detail")
        self.assertFalse(keys(b_det) & SECRET)
        self.assertNotIn("commission", b_det)
        for r in b_det["rows"]:
            if r["plan_basis"] == "profit":
                self.assertNotIn("commission", r)
                self.assertTrue(r["commission_masked"])
            else:
                self.assertIn("commission", r)
                self.assertFalse(r["commission_masked"])

        # 禁看成本不可按毛利排序（403），且按提成排序不泄露隐藏毛利顺序
        self.refused(403, "成本和利润", bob.get, "/reports/commission", **day, sort="profit")
        bob.get("/reports/commission", **day, sort="commission")

        # 老板（看成本）可以看到全部毛利和提成 7.50 + 12.00 = 19.50
        boss_sum = s.get("/reports/commission", **day)
        self.assertEqual((D(boss_sum["profit"]), D(boss_sum["commission"]), boss_sum["commission_masked"]), (D("150"), D("19.5"), False))

        # 仅查看完整授权的 setting.edit 员工可以新增和停用方案
        full_mgr = s.staff("sales", perms=["setting.edit", "report.view", "sale.view"], see_cost=True, own_only=False)
        p_new = full_mgr.post("/commission/plans", {"basis": "sales", "rate": "6", "effective_from": d2})
        full_mgr.post(f"/commission/plans/{p_new['id']}/disable", {})
        check(self, s.id)

    def test_pagination_full_totals_cross_company_rls_and_move_restore(self):
        """分页与数据库全期间合计一致性、跨企业隔离、RLS 与最小权限约束、搬库和单企业恢复兼容。"""
        a, b = Shop("甲提成公司"), Shop("乙提成公司")
        pa, ca, va = a.product("甲商品", buy_price="3", trade_price="10"), a.party(), a.party("supplier")
        pb, cb, vb = b.product("乙商品", buy_price="4", trade_price="20"), b.party(), b.party("supplier")
        a.doc("purchase", [(pa, 100, 3)], party=va)
        b.doc("purchase", [(pb, 100, 4)], party=vb)

        # 甲公司建 4 名员工（含老板共 5 人，恰好占满 5 席位），开 7 张单测试分页和全期间合计
        staff_a = [a.staff("sales", name=f"员工{i}") for i in range(1, 5)]
        accounts = [a.account, *(u.account for u in staff_a)]
        a.post("/commission/plans", {"basis": "sales", "rate": "5", "effective_from": shift(a.today, -5)})
        for idx, acc in enumerate(accounts, 1):
            a.doc("sale", [(pa, idx, 10)], party=ca, salesman=acc, date=a.today)
        # 再给第 1、2 号各补 1 单（总计 7 单，销售额 = 10+20+30+40+50+10+20 = 180，提成 = 9.00）
        a.doc("sale", [(pa, 1, 10)], party=ca, salesman=accounts[0], date=a.today)
        a.doc("sale", [(pa, 2, 10)], party=ca, salesman=accounts[1], date=a.today)

        # 汇总分页：size=2，翻 3 页，每页顶层全期间合计都完全一致且等于各页行累加
        all_sum_rows = []
        for page in (1, 2, 3):
            r = a.get("/reports/commission", since=a.today, until=a.today, page=page, size=2)
            self.assertEqual(r["count"], 5)
            self.assertEqual(r["docs"], 7)
            self.assertEqual(D(r["net_sales"]), D("180"))
            self.assertEqual(D(r["cost"]), D("54"))
            self.assertEqual(D(r["profit"]), D("126"))
            self.assertEqual(D(r["commission"]), D("9"))
            all_sum_rows.extend(r["rows"])
        self.assertEqual(len(all_sum_rows), 5)
        self.assertEqual(sum((D(x["net_sales"]) for x in all_sum_rows), D("0")), D("180"))
        self.assertEqual(sum((D(x["commission"]) for x in all_sum_rows), D("0")), D("9"))

        # 明细分页：size=3，翻 3 页，顶层全期间合计一致且等于所有单据之和
        all_det_rows = []
        for page in (1, 2, 3):
            r = a.get("/reports/commission", since=a.today, until=a.today, view="detail", page=page, size=3)
            self.assertEqual(r["count"], 7)
            self.assertEqual(D(r["net_sales"]), D("180"))
            self.assertEqual(D(r["commission"]), D("9"))
            all_det_rows.extend(r["rows"])
        self.assertEqual(len(all_det_rows), 7)
        self.assertEqual(sum((D(x["commission"]) for x in all_det_rows), D("0")), D("9"))

        # 乙公司业务与跨企业隔离
        b_plan = b.post("/commission/plans", {"basis": "profit", "rate": "10", "effective_from": shift(b.today, -5)})
        b.doc("sale", [(pb, 3, 20)], party=cb, date=b.today)
        # 甲不能引用乙的员工，不能停用乙的方案，查方案与报表看不到乙的任何数据
        self.refused(422, "员工不存在", a.post, "/commission/plans", {"account": b.account, "basis": "sales", "rate": "5", "effective_from": a.today})
        self.refused(404, "找不到", a.post, f"/commission/plans/{b_plan['id']}/disable", {})
        self.assertNotIn(b_plan["id"], {x["id"] for x in a.get("/commission/plans")["rows"]})
        self.assertEqual(D(b.get("/reports/commission", since=b.today, until=b.today)["commission"]), D("4.8"))

        # 数据库 RLS 与最小权限验证：erp_app 跨企业隔离，且无法 DELETE 或 UPDATE 核心字段
        async def check_rls_and_grants():
            conn = await asyncpg.connect(DB.url("erp_app", "biz0"))
            try:
                async with conn.transaction():
                    await conn.execute("SELECT set_config('app.company', $1, true)", str(a.id))
                    got = await conn.fetch("SELECT company FROM commission_plan")
                    self.assertEqual({r["company"] for r in got}, {a.id})
                for bad_sql in (
                    "DELETE FROM commission_plan",
                    "UPDATE commission_plan SET rate = 99",
                    "UPDATE commission_plan SET basis = 'profit'",
                    "UPDATE commission_plan SET effective_from = '2020-01-01'",
                    f"INSERT INTO commission_plan(company, version, basis, rate, effective_from, key, maker) VALUES ({b.id}, 99, 'sales', 5, '2026-01-01', 'bad-cross-key', {b.account})",
                ):
                    with self.assertRaises(asyncpg.InsufficientPrivilegeError, msg=bad_sql):
                        async with conn.transaction():
                            await conn.execute("SELECT set_config('app.company', $1, true)", str(a.id))
                            await conn.execute(bad_sql)
            finally:
                await conn.close()

        asyncio.run(check_rls_and_grants())

        # 搬库（biz0 -> biz1 -> biz0）及单企业恢复兼容验证
        before_plans = a.get("/commission/plans")["rows"]
        before_rep = a.get("/reports/commission", since=a.today, until=a.today)
        asyncio.run(move(a.id, "biz1"))
        self.assertEqual(a.get("/commission/plans")["rows"], before_plans)
        self.assertEqual(a.get("/reports/commission", since=a.today, until=a.today), before_rep)
        for name, sql in CHECKS.items():
            self.assertFalse(rows(sql, a.id, db_name="biz1"), name)
        asyncio.run(move(a.id, "biz0"))

        # 备份到 biz1，再改动方案后从 biz1 恢复，方案版本和提成报表应回到备份时刻
        async def backup():
            src, dst = [await asyncpg.connect(DB.url("erp_owner", n)) for n in ("biz0", "biz1")]
            try:
                await copy(src, dst, a.id)
            finally:
                await src.close()
                await dst.close()

        asyncio.run(backup())
        a.post("/commission/plans", {"basis": "sales", "rate": "20", "effective_from": a.today})
        self.assertEqual(D(a.get("/reports/commission", since=a.today, until=a.today)["commission"]), D("36"))
        asyncio.run(restore(a.id, DB.url("erp_owner", "biz1"), lambda _: True))
        self.assertEqual(a.get("/commission/plans")["rows"], before_plans)
        self.assertEqual(D(a.get("/reports/commission", since=a.today, until=a.today)["commission"]), D("9"))
        check(self, a.id)
        check(self, b.id)

    def test_edge_cases_standalone_return_half_cent_fallback_and_sort_privacy(self):
        """无原单退货、半分四舍五入对称性、个人方案到期回落默认方案、禁成本按提成排序不泄露毛利顺序、非法日期范围。"""
        s = Shop("边界与隐私测试")
        p_hi = s.product("高毛利货", buy_price="1", trade_price="100")
        p_lo = s.product("低毛利货", buy_price="99", trade_price="100")
        c, v = s.party("customer", "客户"), s.party("supplier", "供货商")
        s.doc("purchase", [(p_hi, 50, 1), (p_lo, 50, 99)], party=v, date=shift(s.today, -15))
        alice = s.staff("sales", name="甲", perms=["report.view", "sale.view"], see_cost=False, own_only=False)
        bob = s.staff("sales", name="乙", perms=["report.view", "sale.view"], see_cost=False, own_only=False)

        d1 = shift(s.today, -10)
        d2 = shift(s.today, -5)
        d3 = s.today

        # 日期倒置拒绝
        self.refused(422, "晚于", s.get, "/reports/commission", since=d3, until=d1)

        # 默认方案 d1 起按净销 5%；甲个人方案 d1..d1 按毛利 50%（d2 起自动回落默认净销 5%）
        s.post("/commission/plans", {"basis": "sales", "rate": "5", "effective_from": d1})
        s.post("/commission/plans", {"account": alice.account, "basis": "profit", "rate": "50", "effective_from": d1, "effective_to": d1})
        # 乙个人方案 d1 起按毛利 50%
        s.post("/commission/plans", {"account": bob.account, "basis": "profit", "rate": "50", "effective_from": d1})

        # d1: 甲卖高毛利货 1@100（净销100，毛利99，提成49.50）；乙卖低毛利货 2@100（净销200，毛利2，提成1.00）
        s.doc("sale", [(p_hi, 1, 100)], party=c, salesman=alice.account, date=d1)
        s.doc("sale", [(p_lo, 2, 100)], party=c, salesman=bob.account, date=d1)

        # 老板按提成排序：甲(49.50) 在 乙(1.00) 前面
        boss_d1 = s.get("/reports/commission", since=d1, until=d1, sort="commission")
        self.assertEqual([r["account"] for r in boss_d1["rows"]], [alice.account, bob.account])
        # 禁看成本者按提成排序：两人都用毛利方案，不能按隐藏毛利提成排，必须按净销售额排（乙 200 在 甲 100 前面）！
        blind_d1 = alice.get("/reports/commission", since=d1, until=d1, sort="commission")
        self.assertEqual([r["account"] for r in blind_d1["rows"]], [bob.account, alice.account])
        self.assertFalse(keys(blind_d1) & SECRET)

        # d2: 甲个人方案已过 d1 止期，自动回落到公司默认净销 5%！
        # 卖 1@10.10 -> 10.10 * 5% = 0.505 -> 半入为 0.51
        s.doc("sale", [(p_hi, 1, "10.10")], party=c, salesman=alice.account, date=d2)
        d2_rep = s.get("/reports/commission", since=d2, until=d2, account=alice.account, view="detail")
        self.assertEqual(d2_rep["rows"][0]["plan_scope"], "default")
        self.assertEqual(D(d2_rep["rows"][0]["commission"]), D("0.51"))

        # d3: 无原单退货 1@10.10（归属退货单自己的业务员甲和退货单日期 d3，按默认净销 5%）：-0.505 -> -0.51
        s.doc("sale_return", [(p_hi, 1, "10.10")], party=c, salesman=alice.account, date=d3)
        d3_rep = s.get("/reports/commission", since=d3, until=d3, account=alice.account, view="detail")
        self.assertIsNone(d3_rep["rows"][0]["src"])
        self.assertEqual(d3_rep["rows"][0]["plan_date"], d3)
        self.assertEqual(D(d3_rep["rows"][0]["commission"]), D("-0.51"))
        # d2..d3 半分正负完全抵消为 0.00
        self.assertEqual(D(s.get("/reports/commission", since=d2, until=d3, account=alice.account)["commission"]), D("0"))
        check(self, s.id)


if __name__ == "__main__":
    unittest.main()
