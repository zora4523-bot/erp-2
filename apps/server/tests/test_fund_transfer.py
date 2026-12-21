"""账户互转只移动两边余额，不计经营收入与支出。"""
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor

from .support import Client, D, Fail, Shop, check


class FundTransfer(unittest.TestCase):
    def test_transfer_race_and_reversal(self):
        s = Shop()
        money, bank = s.funds["现金"], s.funds["银行卡"]
        parts = [{"fund": money, "amount": "5.25"}, {"fund": bank, "amount": "5.25"}]
        body = {"type": "move", "key": uuid.uuid4().hex, "funds": parts}
        clients = [Client() for _ in range(6)]
        for c in clients:
            c.http.cookies = s.http.cookies
        initial = s.get("/funds/moves")
        with ThreadPoolExecutor(len(clients)) as pool:
            saved = list(pool.map(lambda c: c.post("/cash", body)["id"], clients))
        self.assertEqual(len(set(saved)), 1)
        self.assertEqual((s.fund(), s.fund("银行卡")), (D("-5.25"), D("5.25")))
        moves = s.get("/funds/moves")
        self.assertEqual(moves["count"], initial["count"] + 2)
        self.assertEqual([(x["kind"], D(x["amount"])) for x in moves["rows"][:2]], [("move", D("5.25")), ("move", D("-5.25"))])
        for field in ("income", "outgo"):
            self.assertEqual(moves[field], initial[field])
        with self.assertRaises(Fail) as duplicate:
            s.post("/cash", body | {"funds": parts[::-1]})
        self.assertEqual(duplicate.exception.status, 409)
        for _ in range(2):
            s.post(f"/cash/{saved[0]}/void")
        self.assertEqual((s.fund(), s.fund("银行卡")), (0, 0))
        self.assertEqual(s.get("/funds/moves")["count"], initial["count"] + 4)
        check(self, s.id)

    def test_refuse_invalid_and_unauthorized_transfer(self):
        s, other = Shop(), Shop()
        a, b = s.funds["现金"], s.funds["微信"]
        key = uuid.uuid4().hex
        for who, to, amount, expected in (
            (s, a, "1", 422), (s, b, "2", 422), (s, other.funds["现金"], "1", 422),
            (s.staff("keeper"), b, "1", 403),
        ):
            with self.assertRaises(Fail) as denied:
                who.post("/cash", {"key": key, "type": "move", "funds": [
                    {"fund": a, "amount": "1"}, {"fund": to, "amount": amount},
                ]})
            self.assertEqual(denied.exception.status, expected, denied.exception)
        self.assertEqual((s.fund(), s.fund("微信"), other.fund()), (0, 0, 0))
        check(self, s.id)
        check(self, other.id)
