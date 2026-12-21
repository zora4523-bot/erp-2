"""零售收银、零售退货及小票只读查询的回归测试。"""
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor

from .support import D, Fail, Shop, check, rows

SECRET = {"cost", "buy_price", "profit", "gross", "stock_value", "all_value", "last"}


def keys(x) -> set[str]:
    if isinstance(x, dict):
        return set(x) | {k for v in x.values() for k in keys(v)}
    return {k for v in x for k in keys(v)} if isinstance(x, list) else set()


class RetailTickets(unittest.TestCase):
    def setUp(self):
        self.s = s = Shop("零售测试")
        self.wh2 = s.warehouse("分店仓")
        self.c1 = s.party("customer", "张三", phone="13800001111")
        self.c2 = s.party("customer", "李四", phone="13800002222")
        self.p1 = s.product(
            "农夫山泉", code="NF001", barcode="6901111111111", spec="550ml",
            buy_price="1.00", trade_price="1.80", retail_price="2.50", min_price="2.00",
            units=[{"name": "箱", "factor": "12", "barcode": "6901111111124", "retail_price": "28.00"}],
            opening=[{"warehouse": s.wh, "qty": "100", "price": "1"}, {"warehouse": self.wh2, "qty": "50", "price": "1"}],
        )
        self.p2 = s.product(
            "康师傅绿茶", code="LC002", barcode="6902222222222", spec="500ml",
            buy_price="1.50", trade_price="2.40", retail_price="3.33", min_price="2.50",
            opening=[{"warehouse": s.wh, "qty": "80", "price": "1.5"}, {"warehouse": self.wh2, "qty": "40", "price": "1.5"}],
        )
        s.put("/settings", {"points_rate": "0.5"})

    def checkout(self, who=None, **kw):
        s = self.s
        body = dict(
            key=uuid.uuid4().hex, type="sale", party=self.c1, warehouse=s.wh,
            lines=[dict(product=self.p1, qty="2", price="2.50")],
            discount="0", paid="5.00", paid_fund=s.funds["现金"],
        ) | kw
        return (who or s).post("/retail/checkout", body)

    def preview_and_return(self, src, lines, who=None, fund="现金", note=""):
        c = who or self.s
        body = dict(key=uuid.uuid4().hex, src=src, lines=lines, paid_fund=self.s.funds[fund], note=note)
        q = c.post("/retail/return/preview", body)
        self.assertLessEqual(D(q["points"]), 0)
        body["paid"] = q["paid"]
        r = c.post("/retail/return", body)
        self.assertEqual(r["id"], c.post("/retail/return", body)["id"])
        return q, r

    def test_tickets_list_detail_and_exclude_wholesale_exchange(self):
        """只返回本企业 retail_ticket 关联的小票，不混入普通批发和积分兑换；校验列表与明细口径。"""
        s = self.s
        # 普通批发销售与普通批发退货（绝不能混入零售小票）
        ws = s.doc("sale", [(self.p1, 2, "1.80")], party=self.c1)
        s.doc("sale_return", [dict(product=self.p1, qty="1", price="1.80", src_line=1)], party=self.c1, src=ws)
        # 已有会员钱包的账套会为普通销售累计积分。完整退零售小票后要恢复到该余额。
        before_retail = D(s.get(f"/retail/points/{self.c1}")["points"])
        # 积分兑换单（stock_out + retail_ticket kind='exchange'，绝不能混入 sale 或 sale_return）
        ex_doc = s.doc("stock_out", [(self.p1, 1)], reason="gift")
        rows(
            "INSERT INTO retail_ticket(company, doc, party, kind, points, line_points, native, hash) "
            "VALUES ($1, $2, $3, 'exchange', -1, '{}', false, 'ex-hash')",
            s.id, ex_doc, self.c2,
        )

        # 零售小票 1：多行 + 整单优惠（2*2.50 + 3*3.33 = 14.99，优惠 0.99 -> 实收 14.00，积分 7.00）
        t1 = self.checkout(
            party=self.c1,
            lines=[dict(product=self.p1, qty="2", price="2.50"), dict(product=self.p2, qty="3", price="3.33")],
            discount="0.99", paid="14.00", note="午间收银",
        )
        # 零售小票 2：散客 + 大单位（1箱=12瓶，28.00，无积分）
        t2 = self.checkout(
            party=s.walkin, warehouse=self.wh2,
            lines=[dict(product=self.p1, unit="箱", qty="1", price="28.00")],
            paid="28.00", paid_fund=s.funds["微信"],
        )
        # 作废的零售小票 3：默认不计入，status=void 才可见
        t3 = self.checkout(party=self.c2, lines=[dict(product=self.p2, qty="1", price="3.33")], paid="3.33")
        s.act(t3["id"], "void")

        # 列表模式：kind=sale, detail=false
        got = s.get("/retail/tickets", kind="sale", detail="false")
        self.assertEqual([r["id"] for r in got["rows"]], [t2["id"], t1["id"]])
        self.assertEqual((got["count"], got["tickets"]), (2, 2))
        self.assertEqual((D(got["amount"]), D(got["paid"]), D(got["qty"]), D(got["points"])), (D("42.00"), D("42.00"), D("17"), D("7.00")))
        r1 = next(r for r in got["rows"] if r["id"] == t1["id"])
        self.assertTrue(r1["refundable"])
        self.assertEqual((D(r1["left_qty"]), r1["paid_fund_name"], r1["lines"]), (D("5"), "现金", 2))

        # 明细模式：kind=sale, detail=true
        det = s.get("/retail/tickets", kind="sale", detail="true")
        self.assertEqual((det["count"], det["tickets"]), (3, 2))
        self.assertEqual((D(det["amount"]), D(det["qty"]), D(det["points"])), (D("42.00"), D("17"), D("7.00")))
        self.assertEqual(len({r["key"] for r in det["rows"]}), 3)

        # status=void 只看作废单
        voids = s.get("/retail/tickets", kind="sale", status="void")
        self.assertEqual([r["id"] for r in voids["rows"]], [t3["id"]])
        self.assertFalse(voids["rows"][0]["refundable"])

        # 非法 kind=exchange 拒绝
        with self.assertRaises(Fail) as e:
            s.get("/retail/tickets", kind="exchange")
        self.assertEqual(e.exception.status, 422)

        # 原单部分退货 & 校验退货列表/明细与剩余可退数
        q1, ret1 = self.preview_and_return(t1["id"], [dict(src_line=2, qty="1")], fund="微信", note="退1瓶绿茶")
        self.assertLess(D(ret1["points"]), 0)
        rets = s.get("/retail/tickets", kind="sale_return", detail="false")
        self.assertEqual([r["id"] for r in rets["rows"]], [ret1["id"]])
        self.assertEqual((rets["rows"][0]["src"], rets["rows"][0]["src_no"], rets["rows"][0]["paid_fund_name"]), (t1["id"], t1["no"], "微信"))
        self.assertEqual((D(rets["amount"]), D(rets["points"])), (D(q1["paid"]), D(q1["points"])))
        ret_det = s.get("/retail/tickets", kind="sale_return", detail="true")
        self.assertEqual((ret_det["count"], ret_det["tickets"], D(ret_det["amount"]), D(ret_det["points"])), (1, 1, D(q1["paid"]), D(q1["points"])))
        self.assertEqual(ret_det["rows"][0]["src_line"], 2)

        # 原单剩余可退数量减少 1，仍可继续退；退完后 refundable=False
        sale_after = next(r for r in s.get("/retail/tickets", kind="sale")["rows"] if r["id"] == t1["id"])
        self.assertEqual((D(sale_after["left_qty"]), sale_after["refundable"]), (D("4"), True))
        _, ret2 = self.preview_and_return(t1["id"], [dict(src_line=1, qty="2"), dict(src_line=2, qty="2")])
        sale_done = next(r for r in s.get("/retail/tickets", kind="sale")["rows"] if r["id"] == t1["id"])
        self.assertEqual((D(sale_done["left_qty"]), sale_done["refundable"]), (D("0"), False))
        self.assertEqual(D(s.get(f"/retail/points/{self.c1}")["points"]), before_retail)

        # 作废第二张退货后，剩余可退数量恢复
        s.act(ret2["id"], "void")
        sale_reopen = next(r for r in s.get("/retail/tickets", kind="sale")["rows"] if r["id"] == t1["id"])
        self.assertEqual((D(sale_reopen["left_qty"]), sale_reopen["refundable"]), (D("4"), True))
        check(self, s.id)

    def test_doc_links_and_dates(self):
        s = self.s
        ticket = self.checkout()["id"]
        path = f"/docs/{ticket}"
        def permits():
            d = s.get(path)
            self.assertEqual(d["ticket_kind"], "sale")
            self.assertEqual(d["can"]["turn"], [])
            self.assertFalse(d["can"]["unapprove"])
            return d["can"]["retail_return"]

        self.assertTrue(permits())
        viewer = s.staff("sales", perms=["sale.view"], own_only=False)
        self.assertFalse(viewer.get(path)["can"]["retail_return"])
        with self.assertRaises(Fail):
            s.get(path + "/turn", to="sale_return")
        _, ret = self.preview_and_return(ticket, [dict(src_line=1, qty=2)])
        self.assertFalse(permits())
        self.assertEqual(s.get(f"/docs/{ret['id']}")["ticket_kind"], "sale_return")
        s.act(ret["id"], "void")
        self.assertTrue(permits())
        with self.assertRaisesRegex(Fail, "开始日期"):
            s.get("/retail/tickets", since="2026-02-01", until="2026-01-01")
        check(self, s.id)

    def test_search_filters_and_pagination(self):
        """单号、客户、商品（含条码/大单位条码）、日期、仓库搜索与分页；明细搜索只汇总命中商品行。"""
        s = self.s
        t1 = self.checkout(party=self.c1, warehouse=s.wh, lines=[dict(product=self.p1, qty="2", price="2.50"), dict(product=self.p2, qty="1", price="3.33")], paid="8.33")
        t2 = self.checkout(party=self.c2, warehouse=self.wh2, lines=[dict(product=self.p1, unit="箱", qty="1", price="28.00")], paid="28.00")
        t3 = self.checkout(party=s.walkin, warehouse=s.wh, lines=[dict(product=self.p2, qty="2", price="3.33")], paid="6.66")

        # 按单号
        self.assertEqual([r["id"] for r in s.get("/retail/tickets", kind="sale", q=t2["no"])["rows"]], [t2["id"]])
        # 按客户名称与拼音
        self.assertEqual([r["id"] for r in s.get("/retail/tickets", kind="sale", q="张三")["rows"]], [t1["id"]])
        self.assertEqual([r["id"] for r in s.get("/retail/tickets", kind="sale", q="LS")["rows"]], [t2["id"]])
        # 按商品主条码与大单位条码
        self.assertEqual({r["id"] for r in s.get("/retail/tickets", kind="sale", q="6901111111124")["rows"]}, {t1["id"], t2["id"]})
        self.assertEqual({r["id"] for r in s.get("/retail/tickets", kind="sale", q="6902222222222")["rows"]}, {t1["id"], t3["id"]})
        # 明细模式搜单一商品：只返回该商品行并按命中的行汇总
        det_p2 = s.get("/retail/tickets", kind="sale", detail="true", q="绿茶")
        self.assertEqual((det_p2["count"], det_p2["tickets"], D(det_p2["qty"]), D(det_p2["amount"])), (2, 2, D("3"), D("9.99")))
        # 特殊字符安全
        self.assertEqual(s.get("/retail/tickets", kind="sale", q="%_'\\")["count"], 0)
        # 仓库筛选与日期筛选
        self.assertEqual([r["id"] for r in s.get("/retail/tickets", kind="sale", warehouse=self.wh2)["rows"]], [t2["id"]])
        self.assertEqual(s.get("/retail/tickets", kind="sale", since=s.today, until=s.today)["count"], 3)
        self.assertEqual(s.get("/retail/tickets", kind="sale", since="2020-01-01", until="2020-01-02")["count"], 0)
        # 分页不重不漏
        p1 = s.get("/retail/tickets", kind="sale", page=1, size=2)
        p2 = s.get("/retail/tickets", kind="sale", page=2, size=2)
        self.assertEqual((len(p1["rows"]), len(p2["rows"]), p1["count"], p2["count"]), (2, 1, 3, 3))
        self.assertEqual([r["id"] for r in p1["rows"] + p2["rows"]], [t3["id"], t2["id"], t1["id"]])
        check(self, s.id)

    def test_permissions_may_approve_and_price_edit(self):
        """权限、may_approve、price.edit 与成本保密。"""
        s = self.s
        self.checkout(party=self.c1, warehouse=s.wh, lines=[dict(product=self.p1, qty="2", price="2.50")], paid="5.00")
        self.checkout(party=self.c1, warehouse=self.wh2, lines=[dict(product=self.p1, qty="1", price="2.50")], paid="2.50")

        # 1) 无 sale.view 拒绝
        buyer = s.staff("buyer")
        with self.assertRaises(Fail) as e:
            buyer.get("/retail/tickets", kind="sale")
        self.assertEqual(e.exception.status, 403)

        # 2) 仅 sale.view（如仓管员）可读列表且不泄成本，但不能结账
        keeper = s.staff("keeper")
        seen = keeper.get("/retail/tickets", kind="sale")
        self.assertEqual(seen["count"], 2)
        self.assertFalse(keys(seen) & SECRET)
        self.assertFalse(keys(keeper.get("/retail/tickets", kind="sale", detail="true")) & SECRET)
        with self.assertRaises(Fail) as e:
            self.checkout(who=keeper)
        self.assertEqual(e.exception.status, 403)

        # 3) 关闭保存即生效时，仅有 sale.edit 无 sale.approve 可查但不能结账或退货；补上 sale.approve 后可行
        s.put("/settings", {"auto_approve": False})
        cashier = s.staff("sales", perms=["sale.view", "sale.edit"], own_only=True)
        self.assertEqual(cashier.get("/retail/tickets", kind="sale")["count"], 0)
        with self.assertRaises(Fail) as e:
            self.checkout(who=cashier)
        self.assertEqual(e.exception.status, 403)
        s.put(f"/members/{cashier.account}", {"name": "cashier", "role": "sales", "perms": ["sale.view", "sale.edit", "sale.approve"], "own_only": True})
        # 无 price.edit 不能给 >=1 元优惠，但可抹零（2*3.33=6.66 抹零 0.66 -> 6.00）
        with self.assertRaises(Fail) as e:
            self.checkout(who=cashier, lines=[dict(product=self.p2, qty="2", price="3.33")], discount="1.66", paid="5.00")
        self.assertEqual(e.exception.status, 403)
        c_sale = self.checkout(who=cashier, lines=[dict(product=self.p2, qty="2", price="3.33")], discount="0.66", paid="6.00")
        # 撤销 sale.approve 后不可退货
        s.put(f"/members/{cashier.account}", {"name": "cashier", "role": "sales", "perms": ["sale.view", "sale.edit"], "own_only": True})
        with self.assertRaises(Fail) as e:
            cashier.post("/retail/return", dict(key=uuid.uuid4().hex, src=c_sale["id"], lines=[dict(src_line=1, qty="1")], paid_fund=s.funds["现金"]))
        self.assertEqual(e.exception.status, 403)
        # 恢复 sale.approve 后可正常退货
        s.put(f"/members/{cashier.account}", {"name": "cashier", "role": "sales", "perms": ["sale.view", "sale.edit", "sale.approve"], "own_only": True})
        self.preview_and_return(c_sale["id"], [dict(src_line=1, qty="1")], who=cashier)
        check(self, s.id)

    def test_scope_own_warehouse_and_empty_warehouses(self):
        """own_only、单仓授权与空仓库列表无授权。"""
        s = self.s
        boss_t = self.checkout(party=self.c1, warehouse=s.wh, lines=[dict(product=self.p1, qty="2", price="2.50")], paid="5.00")
        wh2_t = self.checkout(party=self.c1, warehouse=self.wh2, lines=[dict(product=self.p1, qty="1", price="2.50")], paid="2.50")

        # 1) own_only 隔离：cashier 看不到老板和其他收银员的单，也不能退别人的单
        cashier = s.staff("sales", perms=["sale.view", "sale.edit"], own_only=True)
        cashier2 = s.staff("sales", perms=["sale.view", "sale.edit"], own_only=True)
        c_sale = self.checkout(who=cashier, lines=[dict(product=self.p2, qty="2", price="3.33")], discount="0.66", paid="6.00")
        _, c_ret = self.preview_and_return(c_sale["id"], [dict(src_line=1, qty="1")], who=cashier)
        self.assertEqual([r["id"] for r in cashier.get("/retail/tickets", kind="sale")["rows"]], [c_sale["id"]])
        self.assertEqual([r["id"] for r in cashier.get("/retail/tickets", kind="sale_return")["rows"]], [c_ret["id"]])
        self.assertEqual(cashier2.get("/retail/tickets", kind="sale")["count"], 0)
        self.assertEqual(cashier2.get("/retail/tickets", kind="sale", detail="true")["count"], 0)
        with self.assertRaises(Fail) as e:
            cashier2.post("/retail/return/preview", dict(key=uuid.uuid4().hex, src=c_sale["id"], lines=[dict(src_line=1, qty="1")]))
        self.assertEqual(e.exception.status, 403)

        # 2) 单仓授权：只看得到授权仓，传别仓参数也返回 0，不能在未授权仓结账
        branch = s.staff("manager", warehouses=[self.wh2])
        self.assertEqual([r["id"] for r in branch.get("/retail/tickets", kind="sale")["rows"]], [wh2_t["id"]])
        self.assertEqual(branch.get("/retail/tickets", kind="sale", warehouse=s.wh)["count"], 0)
        self.assertEqual(branch.get("/retail/tickets", kind="sale", detail="true", warehouse=s.wh)["count"], 0)
        with self.assertRaises(Fail) as e:
            self.checkout(who=branch, warehouse=s.wh)
        self.assertEqual(e.exception.status, 403)

        # 3) 空仓库列表 warehouses=[] 视为无任何仓库授权
        empty_wh = s.staff("manager", warehouses=[])
        self.assertEqual(empty_wh.get("/retail/tickets", kind="sale")["count"], 0)
        self.assertEqual(empty_wh.get("/retail/tickets", kind="sale", warehouse=s.wh)["count"], 0)
        self.assertEqual(empty_wh.get("/retail/tickets", kind="sale", detail="true")["count"], 0)
        with self.assertRaises(Fail) as e:
            self.checkout(who=empty_wh, warehouse=s.wh)
        self.assertEqual(e.exception.status, 403)
        with self.assertRaises(Fail) as e:
            empty_wh.get(f"/retail/points/{self.c1}")
        self.assertEqual(e.exception.status, 403)
        with self.assertRaises(Fail) as e:
            empty_wh.post("/retail/return/preview", dict(key=uuid.uuid4().hex, src=boss_t["id"], lines=[dict(src_line=1, qty="1")]))
        self.assertEqual(e.exception.status, 403)
        check(self, s.id)

    def test_cross_company_isolation_and_concurrency(self):
        """跨企业严格隔离；同 key 并发结账不重复，并发退货不超退。"""
        s1, s2 = self.s, Shop("另一家店")
        t1 = self.checkout(party=self.c1, lines=[dict(product=self.p1, qty="2", price="2.50")], paid="5.00")
        self.assertEqual(s2.get("/retail/tickets", kind="sale")["count"], 0)
        self.assertEqual(s2.get("/retail/tickets", kind="sale", q=t1["no"])["count"], 0)
        self.assertEqual(s2.get("/retail/tickets", kind="sale", warehouse=s1.wh, party=self.c1)["count"], 0)
        with self.assertRaises(Fail) as e:
            s2.post("/retail/return/preview", dict(key=uuid.uuid4().hex, src=t1["id"], lines=[dict(src_line=1, qty="1")]))
        self.assertEqual(e.exception.status, 404)

        # 同 key 并发结账
        same_sale = dict(
            key=uuid.uuid4().hex, type="sale", party=self.c2, warehouse=s1.wh,
            lines=[dict(product=self.p1, qty="3", price="2.50")], paid="7.50", paid_fund=s1.funds["现金"],
        )
        with ThreadPoolExecutor(2) as ex:
            a, b = list(ex.map(lambda _: s1.post("/retail/checkout", same_sale), range(2)))
        self.assertEqual(a["id"], b["id"])

        # 不同 key 并发退光原单：仅一次成功
        def race(_):
            try:
                return s1.post("/retail/return", dict(key=uuid.uuid4().hex, src=a["id"], lines=[dict(src_line=1, qty="3")], paid_fund=s1.funds["现金"]))["id"]
            except Fail as err:
                self.assertEqual(err.status, 409)
                return None

        with ThreadPoolExecutor(2) as ex:
            done = [x for x in ex.map(race, range(2)) if x]
        self.assertEqual(len(done), 1)
        check(self, s1.id)
        check(self, s2.id)


if __name__ == "__main__":
    unittest.main()
