"""很多人同时用：不超卖、不重复开单、不卡死，随便怎么操作账都对得上。"""
import logging
import os
import random
import unittest
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from .support import D, Client, Fail, Shop, check

SEEDS = [int(x) for x in os.environ.get("SEEDS", "1,2,3,4").split(",")]


def crowd(n, fn):
    """n 个人同时做一件事，返回每个人的结果：成功的返回值，或者被拒绝的状态码。"""
    def one(i):
        for _ in range(20):
            try:
                return fn(i)
            except Fail as e:
                if e.status != 503:              # 503 是让前端带着同一个编号重试
                    return e.status
        return "一直忙"
    with ThreadPoolExecutor(n) as pool:
        return list(pool.map(one, range(n)))


class Jams(logging.Handler):
    """两个操作互相等对方时，数据库会取消其中一个，程序再自动重试，用户看不到。但加锁顺序对的话，一次都不该有。"""
    seen = 0

    def emit(self, record):
        Jams.seen += "Deadlock" in record.getMessage()


logging.getLogger("erp").addHandler(Jams())


class Load(unittest.TestCase):
    def setUp(self):
        self.s = Shop()

    def tearDown(self):
        check(self, self.s.id)
        self.assertEqual(Jams.seen, 0, "有操作在互相等待")

    def people(self, n):
        out = []
        for _ in range(n):
            c = Client()
            c.http.cookies = self.s.http.cookies
            out.append(c)
        return out

    def test_last_ten_bottles(self):
        """只剩 10 瓶，30 个人同时各卖 1 瓶：正好 10 个人成功。"""
        s, team = self.s, self.people(30)
        p = s.product(opening=[{"warehouse": s.wh, "qty": "10", "price": "2"}])
        got = crowd(30, lambda i: "ok" if s.doc("sale", [(p, 1, 3)], party=s.walkin, who=team[i]) else None)
        self.assertEqual(Counter(got), {"ok": 10, 409: 20})
        self.assertEqual(s.stock(p)[:2], (0, 0))
        numbers = [r["no"] for r in s.get("/docs", type="sale", size=100)["rows"]]
        self.assertEqual(sorted(int(n[-3:]) for n in numbers), list(range(1, 11)))      # 单号连续，不重也不跳

    def test_same_click_twenty_times(self):
        """网络不好连点 20 次保存：只有一张单、一笔收款。"""
        s, team = self.s, self.people(20)
        p = s.product(opening=[{"warehouse": s.wh, "qty": "10", "price": "2"}])
        body = {"key": uuid.uuid4().hex, "type": "sale", "warehouse": s.wh, "party": s.walkin, "approve": True, "paid": "3", "lines": [{"product": p, "qty": "1", "price": "3"}]}
        got = crowd(20, lambda i: team[i].post("/docs", body)["id"])
        self.assertEqual(len(set(got)), 1)
        c = s.party()
        cash = {"key": uuid.uuid4().hex, "type": "receive", "party": c, "funds": [{"fund": s.funds["现金"], "amount": "8"}], "auto": True}
        self.assertEqual(len(set(crowd(20, lambda i: team[i].post("/cash", cash)["id"]))), 1)
        self.assertEqual((s.stock(p)[0], s.fund(), s.balance(c)), (9, 11, -8))

    def test_approve_and_void_together(self):
        """一张草稿，有人在审核、有人在作废、有人在改：结果只会是其中一种，不会乱。"""
        s, team = self.s, self.people(12)
        p = s.product(opening=[{"warehouse": s.wh, "qty": "100", "price": "2"}])
        for _ in range(5):
            d = s.doc("sale", [(p, 1, 3)], party=s.walkin, approve=False, paid="3")
            crowd(12, lambda i: s.act(d, ("approve", "void", "unapprove")[i % 3], who=team[i])["status"])
        check(self, s.id)

    def test_settle_release_void_together(self):
        """同一笔收款，有人在核销、有人在取消核销、有人在作废，还有人在改它结清的单：已结和余款始终对得上。"""
        s, team = self.s, self.people(12)
        p, c = s.product(opening=[{"warehouse": s.wh, "qty": "1000", "price": "1"}]), s.party()
        for n in range(8):
            docs = [s.doc("sale", [(p, 3, 10)], party=c) for _ in range(4)]
            k = s.cash("receive", 100, c, auto=n % 2 == 0)

            def job(i):
                if i % 4 == 0:
                    s.post(f"/cash/{k}/settle", {"auto": True}) if i % 8 else s.post(f"/cash/{k}/settle", {"allocs": [{"doc": docs[i % 3], "amount": "7"}]})
                elif i % 4 == 1:
                    s.post(f"/cash/{k}/release")
                elif i % 4 == 2:
                    s.act(docs[i % 4], "unapprove", who=team[i])
                elif i > 8 or n % 2:
                    team[i].post(f"/cash/{k}/void")
                return "ok"
            crowd(12, job)
            check(self, s.id)

    def test_same_phone_signs_up_twice(self):
        """两个人同时用同一个手机号注册：只有一个成功，另一个不会登进别人的账号。"""
        phone = f"188{uuid.uuid4().int % 10**8:08d}"      # 每次换个号，同一个库里多跑几遍也行
        got = crowd(6, lambda i: Client().post("/signup", {"phone": phone, "password": f"password-{i}", "name": f"人{i}", "company": f"公司{i}"})["ok"])
        self.assertEqual(Counter(got), {True: 1, 409: 5})

    def test_opposite_orders(self):
        """甲仓调乙仓、乙仓调甲仓，商品先后顺序也相反，同时收款、开单、退货：不会互相卡死。"""
        s, team = self.s, self.people(16)
        b, c = s.warehouse("二仓"), s.party()
        goods = [s.product(f"商品{i}", opening=[{"warehouse": s.wh, "qty": "500", "price": "2"}, {"warehouse": b, "qty": "500", "price": "3"}]) for i in range(6)]

        def job(i):
            rnd, key = random.Random(i), uuid.uuid4().hex
            lines = [(p, rnd.randint(1, 3), 5) for p in rnd.sample(goods, 4)]
            kind = i % 5
            if kind == 0:
                s.doc("transfer", lines, to_warehouse=b, who=team[i % 16], key=key)
            elif kind == 1:
                s.doc("transfer", lines, warehouse=b, to_warehouse=s.wh, who=team[i % 16], key=key)
            elif kind == 2:
                s.cash("receive", rnd.randint(5, 60), c, auto=True, who=team[i % 16], key=key)
            elif kind == 3:
                s.doc("sale_return", lines, party=c, who=team[i % 16], key=key)
            else:
                s.doc("sale", lines, party=c, warehouse=rnd.choice([s.wh, b]), who=team[i % 16], key=key, paid=str(rnd.choice([0, 10])))
            return "ok"

        with ThreadPoolExecutor(16) as pool:
            got = list(pool.map(lambda i: crowd(1, lambda _: job(i))[0], range(160)))
        self.assertEqual(set(got), {"ok"})

    def test_anything_goes(self):
        """4 家企业同时乱序做 300 步各种操作，账始终对得上。"""
        with ThreadPoolExecutor(4) as pool:
            list(pool.map(lambda seed: self.walk(random.Random(seed)), SEEDS))

    def walk(self, r):
        s = Shop()
        if r.random() < 0.5:
            s.put("/settings", {"allow_negative": True})
        b = s.warehouse("二仓")
        goods = [s.product(f"货{i}", buy_price=str(r.randint(1, 30)), units=[{"name": "箱", "factor": "12"}]) for i in range(5)]
        customers, suppliers = [s.party() for _ in range(3)], [s.party("supplier") for _ in range(2)]
        items = {i["kind"]: i["id"] for i in s.get("/cash-items")["rows"]}
        docs, cash, ok = [], [], Counter()
        price = lambda: str(D(r.randint(1, 4000)) / 100)

        def lines(n=3):
            return [{"product": p, "unit": r.choice(["瓶", "瓶", "箱"]), "qty": str(r.choice([1, 2, 5, D("0.5"), D("1.333")])), "price": price(), "rate": str(r.choice([100, 100, 95, 88])), "gift": r.random() < 0.1} for p in r.sample(goods, r.randint(1, n))]

        def trade(type, party):
            ls = lines()
            pays = {"paid": str(r.choice([0, 0, 5, 50]))} if party else {}
            extra = {"discount": str(r.choice([0, 0, D("0.5")])), "fee": str(r.choice([0, 0, 3]))} if party else {}
            docs.append(s.doc(type, ls, party=party, warehouse=r.choice([s.wh, b]), approve=r.random() < 0.9, **pays, **extra))

        def turn():
            d = s.get(f"/docs/{r.choice(docs)}")
            t = s.get(f"/docs/{d['id']}/turn", to=d["can"]["turn"][0]) if d["can"]["turn"] else None
            if t:
                ls = [{k: x[k] for k in ("product", "unit", "qty", "price", "rate", "gift", "src_line")} for x in t["lines"]]
                docs.append(s.doc(t["type"], ls[:r.randint(1, len(ls))], party=t["party"], src=d["id"], paid=str(r.choice([0, 3]))))

        def count():
            docs.append(s.doc("count", [{"product": p, "qty": str(r.randint(0, 30))} for p in r.sample(goods, 2)], warehouse=r.choice([s.wh, b])))

        steps = [
            (6, lambda: trade("purchase", r.choice(suppliers))), (8, lambda: trade("sale", r.choice(customers))), (2, lambda: trade("sale_return", r.choice(customers))), (2, lambda: trade("purchase_return", r.choice(suppliers))),
            (2, lambda: trade("sale_order", r.choice(customers))), (1, lambda: trade("purchase_order", r.choice(suppliers))), (6, turn), (2, count),
            (2, lambda: docs.append(s.doc("stock_in", lines(), reason="other"))), (2, lambda: docs.append(s.doc("stock_out", lines(), reason="loss"))),
            (2, lambda: docs.append(s.doc("transfer", lines(), to_warehouse=b))),
            (6, lambda: s.act(r.choice(docs), r.choice(["approve", "unapprove", "unapprove", "void"]))),
            (5, lambda: cash.append(s.cash("receive", r.randint(1, 300), r.choice(customers), auto=r.random() < 0.7, discount=str(r.choice([0, 1]))))), (3, lambda: cash.append(s.cash("pay", r.randint(1, 300), r.choice(suppliers), auto=True))),
            (2, lambda: cash.append(s.cash("refund", r.randint(1, 50), r.choice(customers), auto=r.random() < 0.7))), (1, lambda: cash.append(s.cash("pay_back", r.randint(1, 50), r.choice(suppliers), auto=True))),
            (1, lambda: s.cash("expense", r.randint(1, 50), item=items["expense"])), (2, lambda: s.post(f"/cash/{r.choice(cash)}/void")), (2, lambda: s.post(f"/cash/{r.choice(cash)}/release")), (2, lambda: s.post(f"/cash/{r.choice(cash)}/settle", {"auto": True})),
        ]
        for n in range(300):
            i = r.choices(range(len(steps)), [w for w, _ in steps])[0]
            try:
                steps[i][1]()
                ok[i] += 1
            except IndexError:
                pass
            except Fail as e:
                self.assertIn(e.status, (403, 404, 409, 422), e)          # 可以被拒绝，但不能出错
                self.assertNotIn("数据对不上", e.body["error"])
            if n % 50 == 49:
                check(self, s.id)
        self.assertGreater(sum(ok.values()), 120)
        self.assertGreater(len(ok), 15)
        check(self, s.id)
        # 利润表和按商品的销售统计是同一个数
        day = {"since": "2000-01-01", "until": s.today}
        total, sales = s.get("/reports/profit", **day), s.get("/reports/sales", **day)
        self.assertEqual((D(total["revenue"]), D(total["cost"])), (D(sales["amount"]), D(sales["cost"])))
        # 全部反审核和作废以后，什么都回到零
        for c in s.get("/cash", size=500)["rows"]:
            if c["doc"] is None:
                s.post(f"/cash/{c['id']}/void")
        s.put("/settings", {"allow_negative": True})
        left = [r["id"] for t in ("sale_return,purchase_return", "sale,purchase", "sale_order,purchase_order", "stock_in,stock_out,transfer,count") for page in (1, 2) for r in s.get("/docs", type=t, status="done", size=200, page=page)["rows"]]
        for d in dict.fromkeys(left):
            s.act(d, "void")
        check(self, s.id)
        for p in goods:
            self.assertEqual(s.stock(p)[:2], (0, 0))
        for x in customers + suppliers:
            self.assertEqual(s.balance(x), 0)


if __name__ == "__main__":
    unittest.main()
