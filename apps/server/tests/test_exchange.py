"""积分兑换：收银积分后兑换、三种积分、重复与并发、回滚、权限与跨企业、列表统计。"""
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


class ExchangeTest(unittest.TestCase):
    def setUp(self):
        self.s = s = Shop()
        self.c = s.party("customer", "张三")
        self.p1 = s.product("赠品甲", buy_price="2", retail_price="10", units=[{"name": "箱", "factor": "12"}],
                            opening=[{"warehouse": s.wh, "qty": "20", "price": "2"}])
        self.p2 = s.product("赠品乙", buy_price="3", retail_price="20",
                            opening=[{"warehouse": s.wh, "qty": "20", "price": "3"}])
        s.put("/settings", {"points_rate": "1"})

    def earn(self, party=None, qty=10, price="10"):
        s = self.s
        tot = str(D(qty) * D(price))
        return s.post("/retail/checkout", dict(
            key=uuid.uuid4().hex, type="sale", party=party or self.c, warehouse=s.wh,
            lines=[dict(product=self.p1, qty=str(qty), price=str(price))], paid=tot, paid_fund=s.funds["现金"]))

    def points(self, party=None):
        return D(self.s.get(f"/retail/points/{party or self.c}")["points"])

    def body(self, lines=None, **kw):
        return {"key": uuid.uuid4().hex, "party": self.c, "warehouse": self.s.wh, "approve": True,
                "lines": lines or [dict(product=self.p1, qty="2", unit_points="15")]} | kw

    def test_redeem_tiers_and_rollback(self):
        s = self.s
        self.earn(qty=10, price="10")
        self.assertEqual(self.points(), D("100"))
        # 单据积分 2*15 + 1*20 = 50，实际 45，实收 40（一次性优惠无应收）
        req = self.body([dict(product=self.p1, qty="2", unit_points="15"), dict(product=self.p2, qty="1", unit_points="20")],
                        actual_points="45", paid_points="40", note="老客回馈")
        r = s.post("/exchanges", req)
        self.assertEqual((r["status"], D(r["doc_points"]), D(r["actual_points"]), D(r["paid_points"])), ("done", 50, 45, 40))
        self.assertEqual((D(r["discount_points"]), D(r["waive_points"])), (5, 5))
        self.assertEqual(self.points(), D("60"))
        self.assertEqual((s.stock(self.p1)[0], s.stock(self.p2)[0]), (8, 19))
        # 相同 key 重试返回已有且不重复插附表；改内容报错
        again = s.post("/exchanges", req)
        self.assertTrue(again["repeated"])
        self.assertEqual(again["id"], r["id"])
        self.assertEqual(rows("SELECT count(*) FROM exchange WHERE company=$1", s.id)[0][0], 1)
        self.assertEqual(rows("SELECT count(*) FROM exchange_line WHERE company=$1", s.id)[0][0], 2)
        with self.assertRaises(Fail) as e:
            s.post("/exchanges", req | {"note": "改了"})
        self.assertEqual(e.exception.status, 409)
        # 反审核、再审核、作废均正确回滚库存与积分
        u = s.post(f"/exchanges/{r['id']}/act", {"do": "unapprove"})
        self.assertEqual((u["status"], self.points(), s.stock(self.p1)[0]), ("draft", D("100"), 10))
        a = s.post(f"/exchanges/{r['id']}/act", {"do": "approve"})
        self.assertEqual((a["status"], self.points(), s.stock(self.p1)[0]), ("done", D("60"), 8))
        v = s.post(f"/exchanges/{r['id']}/act", {"do": "void"})
        self.assertEqual((v["status"], self.points(), s.stock(self.p1)[0], s.stock(self.p2)[0]), ("void", D("100"), 10, 20))
        with self.assertRaises(Fail):
            s.post(f"/exchanges/{r['id']}/act", {"do": "approve"})
        check(self, s.id)

    def test_concurrency_and_validation(self):
        s = self.s
        self.earn(qty=5, price="10")
        self.assertEqual(self.points(), D("50"))
        # 并发两笔各扣 35 分，只能成功一笔
        def go(_):
            try:
                return s.post("/exchanges", self.body([dict(product=self.p2, qty="1", unit_points="35")]))["id"]
            except Fail as err:
                self.assertEqual(err.status, 409)
        with ThreadPoolExecutor(2) as ex:
            self.assertEqual(sum(bool(x) for x in ex.map(go, range(2))), 1)
        self.assertEqual((self.points(), s.stock(self.p2)[0]), (D("15"), 19))
        # 校验：散客、非基本单位、积分上下界、普通 stock_out 不能混入或绕过
        for bad in (
            self.body(party=s.walkin),
            self.body([dict(product=self.p1, unit="箱", qty="1", unit_points="10")]),
            self.body([dict(product=self.p2, qty="1", unit_points="10")], actual_points="12"),
            self.body([dict(product=self.p2, qty="1", unit_points="10")], actual_points="8", paid_points="9"),
            self.body([dict(product=self.p2, qty="1", unit_points="10")], paid_points="0"),
        ):
            with self.assertRaises(Fail) as err:
                s.post("/exchanges", bad)
            self.assertEqual(err.exception.status, 422)
        plain_out = s.doc("stock_out", [(self.p2, 1)], reason="gift")
        for fn in (lambda: s.get(f"/exchanges/{plain_out}"), lambda: s.post(f"/exchanges/{plain_out}/act", {"do": "void"})):
            with self.assertRaises(Fail) as err:
                fn()
            self.assertEqual(err.exception.status, 404)
        self.assertNotIn(plain_out, [r["id"] for r in s.get("/exchanges")["rows"]])
        check(self, s.id)

    def test_permissions_scope_and_isolation(self):
        s = self.s
        self.earn(qty=10, price="10")
        wh2 = s.warehouse("二仓")
        s.doc("stock_in", [(self.p2, 10, 3)], warehouse=wh2, reason="other")
        c2 = s.party("customer", "李四")
        self.earn(party=c2, qty=5, price="10")
        # 缺权限的员工（sales 缺 stock.edit, keeper 缺 sale.edit, finance 缺两者）均被拒绝
        for role in ("sales", "keeper", "finance"):
            staff = s.staff(role)
            with self.assertRaises(Fail) as e:
                staff.get("/exchanges")
            self.assertEqual(e.exception.status, 403)
            with self.assertRaises(Fail) as e:
                staff.post("/exchanges", self.body([dict(product=self.p2, qty="1", unit_points="10")]))
            self.assertEqual(e.exception.status, 403)
            s.put(f"/members/{staff.account}", {"name": role, "role": role, "active": False})
        # 具备四项基础权限但无 price.edit、无 stock.approve、无成本、限主仓、仅本人
        clerk = s.staff("sales", perms=["sale.view", "sale.edit", "stock.view", "stock.edit"],
                        see_cost=False, own_only=True, warehouses=[s.wh])
        with self.assertRaises(Fail) as e:
            clerk.post("/exchanges", self.body([dict(product=self.p2, qty="1", unit_points="20")], actual_points="15"))
        self.assertEqual(e.exception.status, 403)
        # 关闭保存即生效：无 stock.approve 时不能直接审核，只能存草稿再由老板审核
        s.put("/settings", {"auto_approve": False})
        with self.assertRaises(Fail) as e:
            clerk.post("/exchanges", self.body([dict(product=self.p2, qty="1", unit_points="20")], approve=True))
        self.assertEqual(e.exception.status, 403)
        draft = clerk.post("/exchanges", self.body([dict(product=self.p2, qty="1", unit_points="20")], approve=False))
        self.assertEqual(draft["status"], "draft")
        self.assertEqual(self.points(), D("100"))
        with self.assertRaises(Fail) as e:
            clerk.post(f"/exchanges/{draft['id']}/act", {"do": "approve"})
        self.assertEqual(e.exception.status, 403)
        s.post(f"/exchanges/{draft['id']}/act", {"do": "approve"})
        with self.assertRaises(Fail) as e:
            clerk.post(f"/exchanges/{draft['id']}/act", {"do": "unapprove"})
        self.assertEqual(e.exception.status, 403)
        # 老板在二仓开的单：clerk 看不到（仓库+本人隔离），空仓库员工无权
        boss_doc = s.post("/exchanges", self.body([dict(product=self.p2, qty="1", unit_points="30")],
                                                  party=c2, warehouse=wh2, actual_points="25", paid_points="20", approve=True))
        self.assertEqual([r["id"] for r in clerk.get("/exchanges")["rows"]], [draft["id"]])
        self.assertFalse(keys(clerk.get("/exchanges")) & SECRET)
        self.assertFalse(keys(clerk.get(f"/exchanges/{draft['id']}")) & SECRET)
        with self.assertRaises(Fail) as e:
            clerk.get(f"/exchanges/{boss_doc['id']}")
        self.assertEqual(e.exception.status, 403)
        empty_wh = s.staff("manager", warehouses=[])
        self.assertEqual(empty_wh.get("/exchanges")["count"], 0)
        with self.assertRaises(Fail) as e:
            empty_wh.post("/exchanges", self.body([dict(product=self.p2, qty="1", unit_points="10")]))
        self.assertEqual(e.exception.status, 403)
        # 跨公司隔离 + 列表全筛选已审核汇总与分页 + 搬库兼容
        other = Shop("别家")
        for fn in (lambda: other.get(f"/exchanges/{draft['id']}"), lambda: other.post(f"/exchanges/{draft['id']}/act", {"do": "void"})):
            with self.assertRaises(Fail) as e:
                fn()
            self.assertEqual(e.exception.status, 404)
        s.post("/exchanges", self.body([dict(product=self.p2, qty="1", unit_points="10")], approve=False))
        lst = s.get("/exchanges", page=1, size=1)
        self.assertEqual((len(lst["rows"]), lst["count"], lst["approved_count"]), (1, 3, 2))
        self.assertEqual((D(lst["doc_points"]), D(lst["actual_points"]), D(lst["paid_points"])), (50, 45, 40))
        by_no = s.get("/exchanges", q=boss_doc["no"], since=s.today, until=s.today)
        self.assertEqual((by_no["count"], by_no["rows"][0]["id"]), (1, boss_doc["id"]))
        by_wh = s.get("/exchanges", warehouse=wh2)
        self.assertEqual((by_wh["count"], D(by_wh["doc_points"]), D(by_wh["actual_points"]), D(by_wh["paid_points"])), (1, 30, 25, 20))
        by_party = s.get("/exchanges", party=c2)
        self.assertEqual((by_party["count"], D(by_party["party_points"])), (1, D("30")))
        asyncio.run(move(s.id, "biz1"))
        self.assertEqual(s.get(f"/exchanges/{boss_doc['id']}")["no"], boss_doc["no"])
        asyncio.run(move(s.id, "biz0"))
        check(self, s.id)

    def test_exchange_restore_and_date_order(self):
        s = self.s
        self.earn()
        before = self.points()
        bill = s.post("/exchanges", self.body([dict(product=self.p2, qty="1", unit_points="20")]))
        path = f"/exchanges/{bill['id']}"
        self.assertEqual((self.points(), s.stock(self.p2)[0]), (before - 20, 19))
        with self.assertRaises(Fail) as error:
            s.get("/exchanges", since="2026-04-05", until="2026-04-01")
        self.assertEqual(error.exception.status, 422)

        async def backup():
            src, dst = [await asyncpg.connect(DB.url("erp_owner", db)) for db in ("biz0", "biz1")]
            try:
                await copy(src, dst, s.id)
            finally:
                await src.close()
                await dst.close()

        asyncio.run(backup())
        s.post(path + "/act", {"do": "void"})
        self.assertEqual((self.points(), s.stock(self.p2)[0]), (before, 20))
        asyncio.run(restore(s.id, DB.url("erp_owner", "biz1"), lambda _: True))
        company = s.get("/me")["company"]
        if "generation" in company:
            s.http.headers["X-ERP-Book"] = str(company["generation"])
        view = s.get(path)
        self.assertEqual(view["status"], "done")
        self.assertEqual(D(view["lines"][0]["points"]), 20)
        self.assertEqual((self.points(), s.stock(self.p2)[0]), (before - 20, 19))
        check(self, s.id)
