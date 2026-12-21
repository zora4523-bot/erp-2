"""收银、原单退款和兑换共用的积分口径。"""
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor

from .support import D, Fail, Shop, check, rows


class RetailCore(unittest.TestCase):
    def setUp(self):
        self.s = s = Shop()
        self.customer = s.party()
        self.p = s.product(retail_price="3.33", opening=[{"warehouse": s.wh, "qty": "10", "price": "1"}])
        s.put("/settings", {"points_rate": "0.25"})
        self.sale = dict(key=uuid.uuid4().hex, type="sale", party=self.customer, warehouse=s.wh,
                         lines=[dict(product=self.p, qty=3, price="3.33")], discount=".01", paid="9.98", paid_fund=s.funds["现金"])

    def points(self):
        return D(self.s.get(f"/retail/points/{self.customer}")["points"])

    def back(self, ref, qty=1):
        return dict(key=uuid.uuid4().hex, src=ref, lines=[dict(src_line=1, qty=qty)], paid_fund=self.s.funds["现金"])

    def test_repeat_and_split_returns(self):
        s = self.s
        with ThreadPoolExecutor(2) as ex:
            a, b = ex.map(lambda _: s.post("/retail/checkout", self.sale), range(2))
        self.assertEqual(a["id"], b["id"])
        self.assertEqual(self.points(), D("2.50"))
        self.assertEqual((s.stock(self.p)[0], s.fund()), (7, D("9.98")))
        with self.assertRaises(Fail):
            s.post("/retail/checkout", self.sale | {"note": "内容已变"})
        s.put("/settings", {"points_rate": "2"})
        for _ in range(3):
            body = self.back(a["id"])
            quote = s.post("/retail/return/preview", body)
            self.assertLess(D(quote["points"]), 0)
            body["paid"] = quote["paid"]
            ret = s.post("/retail/return", body)
            self.assertEqual(ret["id"], s.post("/retail/return", body)["id"])
        self.assertEqual((self.points(), s.stock(self.p)[0], s.fund(), s.balance(self.customer)), (0, 10, 0, 0))
        with self.assertRaises(Fail):
            s.post("/retail/return", self.back(a["id"]))
        s.act(ret["id"], "void")
        self.assertGreater(self.points(), 0)
        s.post("/retail/return", self.back(a["id"]))
        self.assertEqual((self.points(), s.fund()), (0, 0))
        check(self, s.id)

    def test_guards_and_atomicity(self):
        s = self.s
        with self.assertRaises(Fail):
            s.post("/retail/checkout", self.sale | {"paid": "10"})
        self.assertEqual(s.stock(self.p)[0], 10)
        self.assertEqual(self.points(), 0)
        with self.assertRaises(Fail):
            s.staff("keeper").post("/retail/checkout", self.sale)
        shop2 = Shop()
        with self.assertRaises(Fail):
            shop2.get(f"/retail/points/{self.customer}")
        normal = s.doc("sale", [(self.p, 1, 3)], party=self.customer)
        with self.assertRaises(Fail):
            s.post("/retail/return", self.back(normal))
        ref = s.post("/retail/checkout", self.sale)["id"]
        with self.assertRaises(Fail):
            s.doc("sale_return", [dict(product=self.p, src_line=1, price=4, qty=1)], party=self.customer, src=ref)
        with self.assertRaises(Fail):
            s.post("/retail/return", self.back(ref) | {"paid": "4"})
        with self.assertRaises(Fail):
            s.act(ref, "unapprove")
        s.act(ref, "void")
        self.assertEqual(self.points(), 0)
        self.assertEqual(s.fund(), 0)
        check(self, s.id)

    def test_walkin_payment_and_return_race(self):
        s = self.s
        ref = s.post("/retail/checkout", self.sale | {"party": s.walkin})["id"]
        self.assertEqual(D(s.get(f"/retail/points/{s.walkin}")["points"]), 0)
        def refund(_):
            try:
                return s.post("/retail/return", self.back(ref, 3))["id"]
            except Fail as error:
                self.assertEqual(error.status, 409)
        with ThreadPoolExecutor(2) as ex:
            self.assertEqual(sum(bool(x) for x in ex.map(refund, range(2))), 1)
        self.assertEqual((s.stock(self.p)[0], s.fund()), (10, 0))
        self.assertEqual(rows("SELECT sum(points) FROM retail_ticket WHERE company=$1", s.id)[0][0], 0)
        check(self, s.id)
