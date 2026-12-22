"""双边预收预付核销、便捷收付和其他收支。"""

import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal as D

from .support import Client, Fail, Shop, check, rows


def key():
    return uuid.uuid4().hex


class Vouchers(unittest.TestCase):
    def setUp(self):
        self.s = s = Shop()
        self.c, self.v, self.p = s.party(), s.party("supplier"), s.product()
        self.addCleanup(check, self, s.id)

    def test_deposit_default_legacy_and_restricted_accounts(self):
        s = self.s
        cash = s.funds["现金"]
        staff = s.staff("manager", see_cost=True, scopes={"funds": [s.funds["微信"]]},
                        perms=["sale.view", "sale.approve", "buy.view", "buy.approve"])
        for kind, party in (("sale_order", self.c), ("purchase_order", self.v)):
            ref = s.doc(kind, [(self.p, 1, 600)], paid=500, party=party)
            self.assertEqual(s.get(f"/docs/{ref}")["paid_fund"], cash)
            # 模拟旧版未写回默认账户的订单，关联收付仍需完整校验。
            rows("UPDATE doc SET paid_fund=NULL,accounts='{}' WHERE company=$1 AND id=$2", s.id, ref)
            before = s.fund(), s.balance(party)
            for action in ("unapprove", "void"):
                with self.assertRaises(Fail) as err:
                    s.act(ref, action, staff)
                self.assertIn(err.exception.status, (403, 404))
                self.assertEqual(s.get(f"/docs/{ref}")["status"], "done")
                self.assertEqual((s.fund(), s.balance(party)), before)
            s.act(ref, "unapprove")
            self.assertEqual((s.fund(), s.balance(party)), (0, 0))
            s.act(ref, "approve")
            self.assertEqual(s.get(f"/docs/{ref}")["paid_fund"], cash)
            s.act(ref, "void")
            self.assertEqual((s.fund(), s.balance(party)), (0, 0))

    def test_return_offsets_cannot_consume_match_reservations(self):
        s = self.s
        s.put("/settings", dict(auto_prepaid=False))
        p = s.product(opening=[dict(warehouse=s.wh, qty=20, price=10)])
        for typ, side, payment in (("sale", "customer", "receive"), ("purchase", "supplier", "pay")):
            for auto in (False, True):
                with self.subTest(payment=payment, auto=auto):
                    party = s.party(side)
                    a = s.doc(typ, [(p, 1, 100)], party=party)
                    if auto:
                        extra = s.doc(typ, [(p, 1, 40)], party=party)
                    b = s.doc(typ, [(p, 1, 40)], party=party)
                    ret = s.doc(typ + "_return", [(p, 1, 40)], party=party)
                    splits = [dict(doc=a, amount=100), dict(doc=ret, amount=40)]
                    receipt = s.cash(payment, 100, party, auto=auto, allocs=[] if auto else splits)
                    if auto:
                        s.act(extra, "unapprove")
                    used = lambda: D(s.get(f"/cash/{receipt}")["used"])
                    self.assertEqual(used(), 60)
                    v = s.post("/vouchers", dict(type="match", party=party, key=key(), approve=True,
                        credits=[dict(cash=receipt, amount=40)], bills=[dict(doc=b, amount=40)]))
                    self.assertEqual(used(), 100)
                    with self.assertRaises(Fail) as err:
                        s.act(a, "unapprove")
                    self.assertEqual(err.exception.status, 409)
                    self.assertIn("核销", str(err.exception))
                    self.assertEqual(used(), 100)
                    s.post(f"/vouchers/{v['id']}/act", {"do": "unapprove"})
                    s.act(a, "unapprove")
                    self.assertEqual(used(), 0)
                    for doc in (a, b, ret):
                        self.assertEqual(D(s.get(f"/docs/{doc}")["settled"]), 0)

    def test_pre_migration_account_opening_with_and_without_lock(self):
        s = self.s
        for lock in ("", "2025-01-01", "2025-02-02"):
            with self.subTest(lock=lock):
                s.put("/settings", dict(lock_date=""))
                name = "旧资金" + lock
                fund = s.post("/funds", dict(name=name, opening=1000, opening_date="2025-02-01"))["id"]
                rows("UPDATE fund SET opening_date=NULL WHERE company=$1 AND id=$2", s.id, fund)
                s.put("/settings", dict(lock_date=lock))
                path, change = f"/funds/{fund}", dict(name=name, opening=2000, opening_date="2025-02-03")
                if lock == "2025-02-02":
                    with self.assertRaises(Fail) as err:
                        s.put(path, change)
                    self.assertEqual(err.exception.status, 409)
                    self.assertEqual(D(s.get("/funds/moves", fund=fund)["closing"]), 1000)
                    continue
                s.put(path, change)
                s.put(path, change)
                original = s.get("/funds/moves", fund=fund, until="2025-02-01")
                self.assertEqual((original["count"], D(original["closing"])), (2, 0))
                self.assertEqual(D(s.get("/funds/moves", fund=fund)["closing"]), 2000)

    def test_direct_cash_approval_and_account_limits(self):
        s = self.s
        perms = ["cash.view", "cash.edit", "setting.edit"]
        writer = s.staff("manager", perms=perms, see_cost=True)
        cash, wx = s.funds["现金"], s.funds["微信"]
        limited = s.staff("manager", perms=perms + ["cash.approve"], scopes={"funds": [wx]})
        approve = s.staff("finance", see_cost=True, perms=perms + ["cash.approve"])
        for func, args in [(limited.post, ("/funds", dict(name="新账户"))),
                           (limited.put, (f"/funds/{wx}", dict(name="微信", is_default=True)))]:
            with self.subTest(args=args), self.assertRaises(Fail) as err:
                func(*args)
            self.assertEqual(err.exception.status, 403)
        self.assertEqual([f["id"] for f in s.get("/funds")["rows"] if f["is_default"]], [cash])
        limited.put(f"/funds/{wx}", dict(name="微信", note="可改备注"))
        kinds = {x["kind"]: x["id"] for x in s.get("/cash-items")["rows"]}
        receipts = [(kind, s.cash(kind, 10, party, item=kinds.get(kind))) for kind, party in (
            ("receive", self.c), ("pay", self.v), ("income", None), ("expense", None),
            ("refund", self.c), ("pay_back", self.v))]
        for auto in (False, True):
            s.put("/settings", {"auto_approve": auto})
            for kind, ref in receipts:
                with self.subTest(kind=kind, auto=auto), self.assertRaises(Fail) as err:
                    writer.post(f"/cash/{ref}/void")
                self.assertEqual(err.exception.status, 403)
                self.assertEqual(s.get(f"/cash/{ref}")["status"], "done")
        for _, ref in receipts:
            approve.post(f"/cash/{ref}/void")
        self.assertEqual(s.fund(), 0)

    def test_mixed_accounts_hidden_cash_and_match_selection(self):
        s = self.s
        money, bank = s.funds["现金"], s.funds["微信"]
        parts = [dict(fund=money, amount=30), dict(fund=bank, amount=20)]
        body = dict(type="receive", funds=parts, key=key(), party=self.c, approve=True)
        v = s.post("/vouchers", body)
        row = s.get("/vouchers", type="receive")["rows"][0]
        self.assertEqual(set(row["fund_name"].split("、")), {"现金", "微信"})
        paid = s.get(f"/vouchers/{v['id']}")["cash"]
        mine = s.staff("finance", scopes={"funds": [money]})
        single = dict(funds=parts[:1])
        issued = s.post("/cash", dict(type="receive", funds=parts, key=body["key"], party=self.c))
        for path in ("/cash", "/vouchers"):
            with self.subTest(path=path), self.assertRaises(Fail) as err:
                mine.post(path, body | single)
            self.assertIn(err.exception.status, (404, 409))
            self.assertNotIn(issued["no"], str(err.exception))
        # 确认调整差额不能把最后一张越界单截掉并保存。
        other = s.party()
        p = s.product(opening=[dict(warehouse=s.wh, qty=10, price=2)])
        s.put("/settings", dict(auto_prepaid=False))
        a, b = [s.doc("sale", [(p, 1, 200)], party=c) for c in (self.c, other)]
        with self.assertRaises(Fail) as err:
            s.post("/vouchers", dict(type="match", party=self.c, key=key(), adjust=True,
                credits=[dict(cash=paid, amount=25)], bills=[dict(doc=a,amount=25),dict(doc=b,amount=25)]))
        self.assertEqual(err.exception.status, 409)
        hidden = s.staff("finance", see_cost=False, perms=["cash.view"])
        s.cash("pay", 40, self.v)
        for field in ("party", "item", "account"):
            self.assertEqual(s.get("/funds/moves", **{field: 0})["count"], 0)
        self.assertEqual(hidden.get("/funds/moves", kind="pay", account=s.account)["count"], 0)
        self.assertEqual(s.get("/funds/moves", kind="pay", account=s.account)["count"], 1)

    def test_no_direct_reversal_and_manual_review(self):
        s = self.s
        staff = s.staff("manager", perms=["cash.view", "cash.edit", "setting.edit"])
        fund = s.funds["现金"]
        s.put("/settings", {"auto_approve": False})
        cash = s.cash("receive", 5, self.c)
        prepaid = s.party(opening=-30)
        initial = s.get("/cash", party=prepaid)["rows"][0]["id"]
        for path, body in (
            (f"/funds/{fund}/adjust", dict(balance=5)),
            ("/funds", dict(opening=5, name="不能入账")),
            (f"/cash/{cash}/settle", dict(auto=True)),
            (f"/cash/{cash}/release", {}),
            ("/cash", dict(type="refund", key=key(), party=self.c, funds=[dict(fund=fund,amount=5)])),
            ("/cash", dict(type="move", key=key(), funds=[dict(fund=f, amount=5) for f in [fund, s.funds["微信"]]])),
        ):
            with self.subTest(path=path), self.assertRaises(Fail) as err:
                staff.post(path, body)
            self.assertEqual(err.exception.status, 403)
        with self.assertRaises(Fail) as err:
            s.post(f"/cash/{initial}/void")
        self.assertEqual(err.exception.status, 409)
        self.assertEqual(s.balance(prepaid), -30)

    def test_payment_approval_and_reverse(self):
        s = self.s
        cash, wx = s.funds["现金"], s.funds["微信"]
        for pay in (True, False):
            kind, party, typ = ("pay", self.v, "purchase") if pay else ("receive", self.c, "sale")
            invoice = s.doc(typ, [(self.p, 1, 100)], party=party)
            before = s.balance(party), s.fund(), s.fund("微信")
            body = dict(
                type=kind,
                party=party,
                key=key(),
                funds=[dict(fund=cash, amount=15), dict(fund=wx, amount=35)],
                discount=5,
                allocs=[dict(doc=invoice, amount=55)],
                quick=True,
            )
            v = s.post("/vouchers", body)
            path = f"/vouchers/{v['id']}"
            self.assertEqual(v["status"], "draft")
            self.assertEqual(s.post("/vouchers", body)["id"], v["id"])
            self.assertEqual((s.balance(party), s.fund(), s.fund("微信")), before)
            draft = s.get(path)
            self.assertEqual(len(draft["entries"]["funds"]), 2)
            self.assertEqual(draft["entries"]["allocs"][0]["doc"], invoice)
            self.assertEqual(s.get("/vouchers", type=kind, employee=s.account, party=party)["count"], 1)
            with self.assertRaises(Fail):
                s.put(path, body | dict(version=v["version"], funds=[body["funds"][0]] * 2))
            with self.assertRaises(Fail):
                s.put(path, body | dict(version=v["version"], approve=True, discount=8))
            s.put(path, body | dict(version=v["version"], approve=True))
            s.post(path + "/act", dict(do="approve"))
            cash_id = s.get(path)["cash"]
            self.assertEqual(s.balance(party), 45)
            self.assertEqual((s.fund(), s.fund("微信")), (before[1] + (-15 if pay else 15), before[2] + (-35 if pay else 35)))
            for action in ("void", "release"):
                with self.assertRaises(Fail):
                    s.post(f"/cash/{cash_id}/{action}")
            s.post(path + "/act", dict(do="unapprove"))
            self.assertEqual((s.balance(party), s.fund(), s.fund("微信")), before)
            self.assertEqual(D(s.get(f"/docs/{invoice}")["settled"]), 0)
            s.post(path + "/act", dict(do="approve"))
            self.assertNotEqual(s.get(path)["cash"], cash_id)
            s.post(path + "/act", dict(do="void"))
            self.assertEqual((s.balance(party), s.fund(), s.fund("微信")), before)

    def test_payment_approval_and_scopes(self):
        s = self.s
        typ = dict(
            type="receive", party=self.c, key=key(), funds=[dict(fund=f, amount=20) for f in (s.funds["现金"], s.funds["微信"])]
        )
        s.put("/settings", dict(auto_approve=False))
        staff = s.staff("sales", perms=["cash.view", "cash.edit"], own_only=False)
        for path in ("/cash", "/vouchers"):
            with self.assertRaises(Fail) as ex:
                staff.post(path, typ | dict(approve=True))
            self.assertEqual(ex.exception.status, 403)
        ref = staff.post("/vouchers", typ)["id"]
        path = f"/vouchers/{ref}"
        self.assertEqual(s.balance(self.c), 0)
        limited = s.staff("finance", scopes={"funds": [s.funds["现金"]]})
        self.assertEqual(limited.get("/vouchers")["count"], 0)
        with self.assertRaises(Fail):
            limited.get(path)
        s.post(path + "/act", dict(do="approve"))
        self.assertEqual(s.balance(self.c), -40)
        with self.assertRaises(Fail):
            staff.post(path + "/act", dict(do="unapprove"))

    def test_balances_fixed_period_and_discount(self):
        s = self.s
        s.doc("stock_in", [(self.p, 50, 50)], reason="opening")
        for kind, party, typ in (("customer", self.c, "sale"), ("supplier", self.v, "purchase")):
            bill = s.doc(typ, [(self.p, 6, 100)], party=party)
            s.doc(typ + "_return", [(self.p, 1, 50)], party=party)
            receipt = s.cash("receive" if typ == "sale" else "pay", 460, party, discount=40, allocs=[dict(doc=bill, amount=420)])
            self.assertEqual(D(s.get(f"/cash/{receipt}")["spare"]), 80)
            query = dict(kind=kind, since=s.today, until=s.today)
            r = s.get("/balances", **query)
            self.assertEqual(r["count"], 1)
            for x in [r["summary"], r["rows"][0]]:
                self.assertEqual(
                    [D(x[k]) for k in ("opening", "increase", "returned", "paid", "discount", "balance")],
                    [0, 600, 50, 460, 40, 50],
                )
            self.assertEqual(s.get("/balances", page=5, **query)["summary"], r["summary"])
            statement = s.get(f"/parties/{party}/statement", since=s.today, until=s.today, returns=False)
            self.assertEqual([D(statement[k]) for k in ("end", "discount", "paid", "hidden_returns")], [50, 40, 460, -50])
            after = D(statement["start"])
            for row in statement["rows"]:
                after += D(row["amount"])
                self.assertEqual(after, D(row["after"]))
            self.assertEqual(after, D(statement["end"]))
            s.post(f"/cash/{receipt}/void")
            r = s.get("/balances", **query)["summary"]
            self.assertEqual([D(r[k]) for k in ("balance", "paid", "discount")], [550, 0, 0])
        with self.assertRaises(Fail):
            s.staff(see_cost=False, perms=["cash.view"]).get("/balances", **query)

    def test_match_ordered_and_reverse(self):
        s = self.s
        a, b = [s.doc("purchase", [(self.p, 1, amount)], party=self.v) for amount in [80, 50]]
        x, y = [s.cash("pay", amt, self.v) for amt in (35, 65)]
        payload = dict(
            type="match",
            party=self.v,
            credits=[dict(cash=x, amount=35), dict(cash=y, amount=65)],
            bills=[dict(doc=b, amount=50), dict(doc=a, amount=80)],
            key=key(),
        )
        with self.assertRaises(Fail):
            s.post("/vouchers", payload)
        payload.update(adjust=True)
        ref = s.post("/vouchers", payload)["id"]
        self.assertEqual(ref, s.post("/vouchers", payload)["id"])
        path = f"/vouchers/{ref}"
        self.assertEqual(s.get(path)["status"], "draft")
        self.assertEqual(D(s.get(f"/docs/{b}")["settled"]), 0)
        s.post(path + "/act", dict(do="approve"))
        self.assertEqual(D(s.get(path)["amount"]), 100)
        self.assertEqual([D(s.get(f"/docs/{i}")["settled"]) for i in (a, b)], [50, 50])
        self.assertEqual(s.balance(self.v), 30)
        with self.assertRaises(Fail):
            s.post(f"/cash/{x}/release")
        with self.assertRaises(Fail):
            s.act(b, "unapprove")
        s.cash("pay", 10, self.v, allocs=[dict(doc=a, amount=10)])
        s.post(path + "/act", dict(do="unapprove"))
        self.assertEqual([D(s.get(f"/docs/{i}")["settled"]) for i in (a, b)], [10, 0])
        self.assertEqual(D(s.get(f"/cash/{y}")["used"]), 0)
        self.assertEqual(s.balance(self.v), 20)
        with self.assertRaises(Fail):
            s.post("/vouchers", payload | dict(key=key(), party=self.c, approve=True))

    def test_match_race_and_replay(self):
        s = self.s
        d = s.doc("sale", [(self.p, 1, 30)], party=self.c, approve=False)
        s.doc("stock_in", [(self.p, 10, 8)], reason="opening")
        s.act(d, "approve")
        c = s.cash("receive", 30, self.c)
        v = dict(type="match", party=self.c, credits=[dict(cash=c, amount=30)], bills=[dict(doc=d, amount=30)], approve=True)

        def save(client):
            try:
                return client.post("/vouchers", v | dict(key=key()))["id"]
            except Fail as e:
                return e.status

        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(save, [s, Client().login(s.phone)]))
        self.assertEqual(results.count(409), 1)
        self.assertEqual(s.get("/vouchers", type="match")["count"], 1)
        self.assertEqual(D(s.get(f"/docs/{d}")["settled"]), 30)
        self.assertEqual(s.get(f"/cash/{c}")["allocation_version"], 2)
        with self.assertRaises(Fail):
            s.staff("sales").post("/vouchers", v | dict(key=key()))
        s.post(f"/vouchers/{next(x for x in results if x != 409)}/act", dict(do="unapprove"))
        self.assertEqual(s.get(f"/cash/{c}")["allocation_version"], 3)

    def test_misc_draft_approve_unapprove_void(self):
        s = self.s
        for typ, mult in [("expense", -1), ("income", 1)]:
            item = next(i["id"] for i in s.get("/cash-items")["rows"] if i["kind"] == typ)
            v = dict(type=typ, key=key(), amount=50, item=item, fund=s.funds["现金"], object="张先生", note="补贴")
            ref = s.post("/vouchers", v)["id"]
            path = f"/vouchers/{ref}"
            self.assertEqual(s.fund(), 0)
            s.put(path, v | dict(amount=70, version=1))
            s.post(path + "/act", dict(do="approve"))
            s.post(path + "/act", dict(do="approve"))
            self.assertEqual(s.fund(), 70 * mult)
            cash = s.get(path)["cash"]
            with self.assertRaises(Fail):
                s.post(f"/cash/{cash}/void")
            self.assertEqual(s.get("/funds/moves", item=item, account=s.account, kind=typ)["count"], 1)
            s.post(path + "/act", dict(do="unapprove"))
            self.assertEqual(s.fund(), 0)
            s.post(path + "/act", dict(do="approve"))
            s.post(path + "/act", dict(do="void"))
            self.assertEqual(s.get(path)["status"], "void")
            self.assertEqual(s.fund(), 0)

    def test_fast_and_latest(self):
        s = self.s
        a, b = [s.doc("purchase", [(self.p, 1, 40)], party=self.v) for i in range(2)]
        s.cash("pay", 20, self.v, auto=True, newest=True, quick=True)
        self.assertEqual(D(s.get(f"/docs/{b}")["settled"]), 20)
        with self.assertRaises(Fail):
            s.cash("pay", 61, self.v, quick=True)
        with self.assertRaises(Fail):
            s.cash("pay", 20, self.v, funds=[dict(fund=s.funds["现金"], amount=0), dict(fund=s.funds["微信"], amount=20)])
        s.cash("pay", 24, self.v, quick=True, discount=6)
        self.assertEqual(D(s.get(f"/docs/{a}")["settled"]), 30)
        s.doc("purchase_return", [(self.p, 1, 15)], party=self.v)
        st = s.get(f"/parties/{self.v}/statement", since=s.today, until=s.today, returns=False)
        self.assertFalse(any(r["kind"] == "purchase_return" for r in st["rows"]))
        self.assertEqual(D(st["end"]), 15)
        self.assertEqual(D(st["hidden_returns"]), -15)
        rid = s.post("/funds", dict(name="卡", opening="103", opening_date="2020-11-11"))["id"]
        self.assertEqual(s.get("/funds/moves", fund=rid)["rows"][0]["date"], "2020-11-11")

    def test_fund_lifecycle_and_period(self):
        s = self.s
        body = dict(name="运费专户", code="Y01", opening=30, opening_date="2025-10-01", note="备用")
        ref = s.post("/funds", body)["id"]
        path = f"/funds/{ref}"
        with self.assertRaises(Fail):
            s.post("/funds", body | dict(name="同编号"))
        s.put(path, body | dict(opening=40, opening_date="2025-10-03"))
        s.put(path, body | dict(opening=40, opening_date="2025-10-03"))
        old = s.get("/funds/moves", fund=ref, until="2025-10-02")
        self.assertEqual((old["count"], D(old["closing"])), (2, 0))
        pay = [dict(fund=ref, amount=16), dict(fund=s.funds["银行卡"], amount=16)]
        with self.assertRaises(Fail):
            s.cash("move", 16, funds=pay, date="2025-10-02")
        s.cash("move", 16, funds=pay)
        out = s.get("/funds/moves", fund=ref, since=s.today)
        self.assertEqual([D(out[k]) for k in ("opening", "income", "outgo", "closing")], [40, 0, 16, 24])
        self.assertEqual(out["rows"][0]["maker_name"], "老板")
        with self.assertRaises(Fail):
            s.put(path, body)
        with self.assertRaises(Fail):
            s.post(path + "/remove")
        s.post(path + "/adjust", dict(balance=0, note="已结清"))
        s.put(path, dict(name="运费专户", active=False))
        with self.assertRaises(Fail):
            s.post(path + "/remove")
        with self.assertRaises(Fail):
            s.post(path + "/adjust", dict(balance=10))
        s.put(path, dict(name="运费专户", active=True, is_default=True))
        self.assertEqual(s.get("/funds")["rows"][0]["code"], "Y01")
        bad = s.post("/funds", dict(name="错建"))["id"]
        with self.assertRaises(Fail):
            s.staff("finance").post(f"/funds/{bad}/remove")
        s.post(f"/funds/{bad}/remove")
        self.assertNotIn(bad, [r["id"] for r in s.get("/funds")["rows"]])

    def test_repeated_cash_checks_the_saved_payment_and_settle_mode(self):
        s = self.s
        colleague = s.staff("sales", own_only=True, perms=["cash.edit", "cash.view"])
        party = s.party(salesman=s.account)
        for typ, partner in (("receive", party), ("pay", self.v)):
            with self.subTest(typ):
                b = dict(key=key(), type=typ, party=partner, funds=[dict(fund=s.funds["现金"], amount=10)])
                first = s.post("/cash", b)
                self.assertEqual(s.post("/cash", b)["id"], first["id"])
                with self.assertRaises(Fail) as hidden:
                    colleague.post("/cash", dict(b, type="receive", party=self.c))
                self.assertIn(hidden.exception.status, (403, 404))
                self.assertNotIn(first["no"], str(hidden.exception))
                with self.assertRaisesRegex(Fail, "自动核销或手动"):
                    s.post(f"/cash/{first['id']}/settle", dict(auto=True, allocs=[dict(doc=1, amount=1)]))

    def test_reversed_date_range_and_parallel_default_funds(self):
        s = self.s
        for path in ("/vouchers", f"/wallet/{self.c}"):
            with self.assertRaisesRegex(Fail, "起止日期"):
                s.get(path, since="2026-04-02", until="2026-04-01")
        refs = [s.post("/funds", dict(name=n))["id"] for n in ("西店零用金", "东店零用金")]
        def choose(ref):
            try:
                Client().login(s.phone).put(f"/funds/{ref}", dict(name=f"账户{ref}", is_default=True))
                return 200
            except Fail as exc:
                return exc.status
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(choose, refs))
        self.assertIn(200, outcomes)
        self.assertLessEqual(set(outcomes), {200, 409})
        selected = [r["id"] for r in s.get("/funds")["rows"] if r["is_default"]]
        self.assertEqual(len(selected), 1)
        self.assertIn(selected[0], refs)

    def test_account_scope_and_party_of_misc(self):
        s = self.s
        item = s.post("/cash-items", dict(kind="expense", name="场地水费", note="月结"))["id"]
        s.put(f"/cash-items/{item}", dict(kind="expense", name="电费", note="季结"))
        body = dict(type="expense", party=self.v, fund=s.funds["微信"], item=item, amount=50, key=key(), approve=True)
        v = s.post("/vouchers", body)
        cash = s.get(f"/vouchers/{v['id']}")["cash"]
        self.assertEqual(s.balance(self.v), 0)
        self.assertEqual(s.get("/cash", party=self.v)["rows"][0]["id"], cash)
        params = dict(party=self.v, item=item, fund=body["fund"])
        q = s.get("/vouchers", **params, employee=s.account)
        self.assertEqual((q["count"], D(q["by"][0]["amount"]), q["rows"][0]["item_name"]), (1, 50, "电费"))
        moves = s.get("/funds/moves", **params, account=s.account, direction="out", kind="expense")
        self.assertEqual(
            (moves["count"], D(moves["outgo"]), moves["rows"][0]["party_name"]), (1, 50, s.get(f"/parties/{self.v}")["name"])
        )
        for member in (s.staff("finance", scopes={"suppliers": []}), s.staff("finance", see_cost=False)):
            for url in ("/cash", "/vouchers", "/funds/moves"):
                self.assertEqual(member.get(url, **params)["count"], 0)
            for url in (f"/cash/{cash}", f"/vouchers/{v['id']}"):
                with self.assertRaises(Fail):
                    member.get(url)
        s.post(f"/cash-items/{item}/remove")
        self.assertNotIn(item, [r["id"] for r in s.get("/cash-items", active=False)["rows"]])
        with self.assertRaises(Fail):
            s.post("/vouchers", body | dict(key=key()))
        self.assertEqual(s.get(f"/vouchers/{v['id']}")["item_name"], "电费")
        s.post(f"/vouchers/{v['id']}/act", dict(do="unapprove"))
        self.assertEqual(s.fund("微信"), 0)

    def test_charge_filter_and_double_approval(self):
        s = self.s
        body = dict(type="recharge", party=self.c, amount=75, bonus=35, key=key(), fund=s.funds["支付宝"])
        draft = s.post("/vouchers", body)
        path = f"/vouchers/{draft['id']}"
        s.put(path, body | dict(bonus=25, version=1))
        wallet = f"/wallet/{self.c}"
        self.assertEqual(D(s.get(wallet)["balance"]), 0)
        with self.assertRaises(Fail):
            s.staff("finance", perms=["cash.edit", "cash.view"], scopes={"customers": []}).post(path + "/act", dict(do="approve"))
        clients = [s, Client().login(s.phone)]
        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(
                list(pool.map(lambda x: x.post(path + "/act", dict(do="approve"))["status"], clients)), ["done", "done"]
            )
        v = s.get(path)
        self.assertEqual(D(s.get(wallet)["balance"]), 100)
        hit = s.get(
            wallet, q=v["no"], type="recharge", direction="in", kind="balance", employee=s.account, since=s.today, until=s.today
        )
        self.assertEqual((hit["count"], D(hit["rows"][0]["bonus"]), s.fund("支付宝")), (1, 25, 75))
        self.assertEqual(s.get(wallet, direction="out")["count"], 0)
        s.post(path + "/act", dict(do="unapprove"))
        self.assertEqual((D(s.get(wallet)["balance"]), s.fund("支付宝")), (0, 0))
        self.assertEqual(s.get(wallet, direction="out")["count"], 1)
        s.post(path + "/act", dict(do="approve"))
        s.post(f"/wallet/{v['cash']}/void")
        self.assertEqual(D(s.get(wallet)["balance"]), 100)
        s.post(path + "/act", dict(do="void"))
        self.assertEqual(s.balance(self.c), 0)
        self.assertEqual(D(s.get(wallet)["balance"]), 0)

    def test_legacy_partial_allocation_retries_do_not_charge_twice(self):
        s = self.s
        s.doc("stock_in", [(self.p, 10, 1)], reason="opening")
        for kind, payment, party in (("sale", "receive", self.c), ("purchase", "pay", self.v)):
            with self.subTest(kind=kind):
                bill = s.doc(kind, [(self.p, 1, 200)], party=party)
                ref = s.cash(payment, 100, party)
                path = f"/cash/{ref}"
                split = dict(allocs=[dict(doc=bill, amount=20)])
                s.post(path + "/settle", split)
                with self.assertRaises(Fail) as err:
                    s.post(path + "/settle", dict(allocs=[dict(doc=bill, amount="20.00")]))
                self.assertEqual(err.exception.status, 409)
                after = s.get(path)
                self.assertEqual(D(after["used"]), 20)
                self.assertNotIn("last_manual", after)
                s.post(path + "/settle", split | {"allocation_version": after["allocation_version"]})
                self.assertEqual(D(s.get(path)["used"]), 40)
                self.assertEqual(D(s.get(f"/docs/{bill}")["open"]), 160)

    def test_concurrent_cash_allocation_and_stale_release(self):
        s, c = self.s, self.c
        s.doc("stock_in", [(self.p, 10, 1)], reason="opening")
        docs = [s.doc("sale", [(self.p, 1, 100)], party=c) for _ in range(2)]
        ref = s.cash("receive", 80, c)
        path = f"/cash/{ref}"
        before = s.get(path)
        def save(pair):
            client, bill = pair
            try:
                client.post(path + "/settle", dict(allocs=[dict(doc=bill, amount=10)], allocation_version=before.get("allocation_version", 1)))
                return 200
            except Fail as ex:
                return ex.status
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(save, zip([s, Client().login(s.phone)], docs)))
        self.assertEqual(sorted(results), [200, 409])
        applied = s.get(path)
        self.assertEqual(D(applied["used"]), 10)
        self.assertEqual(applied["allocation_version"], before["allocation_version"] + 1)
        release = dict(allocation_version=applied["allocation_version"])
        s.post(path + "/release", release)
        with self.assertRaises(Fail):
            s.post(path + "/settle", dict(auto=True, allocation_version=before["allocation_version"]))
        current = s.get(path)
        self.assertEqual(D(current["used"]), 0)
        s.post(path + "/settle", dict(auto=True, allocation_version=current["allocation_version"]))
        with self.assertRaises(Fail) as ex:
            s.post(path + "/release", release)
        self.assertEqual(ex.exception.status, 409)
        self.assertEqual(D(s.get(path)["used"]), 80)
        with self.assertRaises(Fail) as ex:
            s.post(path + "/void", release)
        self.assertEqual(ex.exception.status, 409)
        for other in (Shop(), s.staff("finance", scopes={"funds": []}), s.staff("finance", warehouses=[])):
            with self.subTest(other=other.account):
                with self.assertRaises(Fail):
                    other.post(path + "/release", dict(allocation_version=s.get(path)["allocation_version"]))
        self.assertEqual(D(s.get(path)["used"]), 80)
        self.assertEqual(s.fund(), 80)
