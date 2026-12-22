"""Windows 客户端和服务器的约定：版本下限、会话渠道、切换企业的代次、断网后查单。

规划见 docs/content/decisions/windows.md，对应验收 W02、W04、W05、W08、W18 的服务端部分。
"""

import asyncio
import contextlib
import os
import subprocess
import sys
import threading
import unittest
import uuid
from pathlib import Path

import asyncpg
import httpx

from .support import DB, PORT, Client, Shop, config, make_ops_staff, rows

from erp import auth  # noqa: E402
from erp.move import copy, restore  # noqa: E402

URL = f"http://127.0.0.1:{PORT}"
H = {"X-ERP": "1", "X-ERP-App": "windows", "X-ERP-Version": "1.0.0", "X-ERP-Native": "1"}


class Win:
    """一台 Windows 客户端的主进程：凭证、代次、企业都自己带。"""

    def __init__(self, phone, password="test1234", version="1.0.0"):
        self.h = H | {"X-ERP-Version": version}
        r = httpx.post(f"{URL}/api/login", json={"phone": phone, "password": password}, headers=self.h)
        assert r.status_code == 200, r.text
        self.first = r
        self.token, self.epoch, self.company = r.json()["token"], r.json()["session_epoch"], r.json()["session_company"]
        self.account = self.book = None
        if self.company:
            self.me()

    def raw(self, method, path, body=None, drop=(), **over):
        h = self.h | {"Authorization": f"Bearer {self.token}", "X-ERP-Epoch": str(self.epoch)}
        if self.book is not None:
            h |= {"X-ERP-Context": f"{self.account}/{self.company}", "X-ERP-Book": str(self.book)}
        h |= {k.replace("_", "-"): str(v) for k, v in over.items()}
        return httpx.request(method, f"{URL}/api{path}", json=body, headers={k: v for k, v in h.items() if k not in drop}, timeout=30)

    def me(self):
        m = self.raw("GET", "/me").json()
        self.account, self.book = m["account"]["id"], m["company"]["generation"] if m["company"] else None
        return m

    def choose(self, company, **kw):
        r = self.raw("POST", "/choose", {"company": company, "expected_company": self.company} | kw)
        if r.status_code == 200:
            self.epoch, self.company = r.json()["session_epoch"], r.json()["session_company"]
        return r


def two_shops():
    """同一个人在甲、乙两家都有份。"""
    a, b = Shop("甲店"), Shop("乙店")
    code = b.post("/members", {"phone": a.phone, "name": "老板", "role": "admin"}).get("code")
    a.post("/join", {"company": b.id, "code": code})
    a.post("/choose", {"company": a.id})
    return a, b


class Desktop(unittest.TestCase):
    def test_negotiate_and_minimum_version(self):
        s = Shop()
        w = Win(s.phone)
        r = httpx.get(f"{URL}/api/desktop/capabilities")
        self.assertEqual((r.status_code, r.json()["contract"], r.json()["minimum"]), (200, 1, "1.0.0"))
        old, config.MIN_WIN_VERSION = config.MIN_WIN_VERSION, "1.2.0"
        try:
            for bad in ("1.1.9", "1.2", "1.2.0.0", "1.2.0-beta", "v1.2.0", "01.2.0", "0.9.0", "1.2.65536", ""):
                r = w.raw("GET", "/me", X_ERP_Version=bad)
                self.assertEqual((r.status_code, r.json()["code"], r.json()["need"]), (426, "upgrade", "1.2.0"), bad)
            self.assertEqual(w.raw("GET", "/me", drop=("X-ERP-Version",)).status_code, 426)
            for good in ("1.2.0", "1.10.0", "2.0.0"):
                self.assertEqual(w.raw("GET", "/me", X_ERP_Version=good).status_code, 200, good)
            self.assertEqual(httpx.post(f"{URL}/api/login", json={"phone": s.phone, "password": "test1234"}, headers=H).status_code, 426)
            # 太旧的客户端也问得到要升到哪一版，也退得出去，服务器上的登录真的删掉
            self.assertEqual(w.raw("GET", "/desktop/capabilities").json()["minimum"], "1.2.0")
            self.assertEqual(w.raw("POST", "/logout").status_code, 200)
            self.assertEqual(w.raw("GET", "/me", X_ERP_Version="1.2.0").status_code, 401)
            # 网页和手机不受 Windows 下限影响
            self.assertEqual(s.http.get("/me", headers={"X-ERP-Version": "0.2.0"}).status_code, 200)
        finally:
            config.MIN_WIN_VERSION = old

    def test_mobile_minimum_does_not_block_windows(self):
        w = Win(Shop().phone)
        old, config.MIN_APP_VERSION = config.MIN_APP_VERSION, "9.0.0"
        try:
            r = w.raw("GET", "/me")
            self.assertEqual(r.status_code, 200)
            self.assertNotIn("x-erp-bundle", r.headers)          # 页面随安装包走，不给远程页面
        finally:
            config.MIN_APP_VERSION = old

    def test_login_has_no_cookie_and_channel_is_fixed(self):
        s = Shop()
        w = Win(s.phone)
        self.assertNotIn("set-cookie", w.first.headers)
        self.assertEqual((w.epoch, w.company), (1, s.id))
        # Windows 的凭证换个平台名就不认，手机的凭证也不能冒充 Windows
        for other in ("ios", "android"):
            r = w.raw("GET", "/products", X_ERP_App=other)
            self.assertEqual((r.status_code, r.json()["code"]), (403, "channel"))
        self.assertEqual(w.raw("GET", "/products", drop=("X-ERP-App",)).status_code, 403)
        mobile = httpx.post(f"{URL}/api/login", json={"phone": s.phone, "password": "test1234"}, headers={"X-ERP-App": "ios"}).json()
        self.assertNotIn("session_epoch", mobile)
        r = httpx.get(f"{URL}/api/me", headers=H | {"Authorization": f"Bearer {mobile['token']}", "X-ERP-Epoch": "1"})
        self.assertEqual((r.status_code, r.json()["code"]), (403, "channel"))
        self.assertNotIn("session_epoch", s.get("/me"))

    def test_business_calls_need_full_context(self):
        s = Shop()
        w = Win(s.phone)
        self.assertEqual(w.raw("GET", "/products").status_code, 200)
        for name in ("X-ERP-Epoch", "X-ERP-Context", "X-ERP-Book"):
            r = w.raw("GET", "/products", drop=(name,))
            self.assertEqual((r.status_code, r.json()["code"]), (409, "scope_changed"), name)
        self.assertEqual(w.raw("GET", "/products", X_ERP_Epoch=2).json()["code"], "scope_changed")
        self.assertEqual(w.raw("GET", "/products", X_ERP_Context=f"{w.account}/1").json()["code"], "context_changed")
        self.assertEqual(w.raw("GET", "/products", X_ERP_Book=7).json()["code"], "book_changed")
        # 图片和导出也一样
        self.assertEqual(w.raw("GET", "/files/1", drop=("X-ERP-Context",)).status_code, 409)
        self.assertEqual(w.raw("GET", "/export/products", X_ERP_Epoch=9).status_code, 409)

    def test_switch_back_and_forth_leaves_old_requests_behind(self):
        a, b = two_shops()
        w = Win(a.phone)
        self.assertEqual((w.epoch, w.company), (1, None))
        self.assertIsNone(w.me()["company"])
        self.assertEqual(w.raw("POST", "/choose", {"company": a.id}).status_code, 422)             # 没写从哪家切
        self.assertEqual(w.choose(a.id, expected_company=b.id).json()["code"], "scope_changed")     # 写错了
        self.assertEqual(w.choose(a.id).status_code, 200)
        first = w.me()
        self.assertEqual((first["session_epoch"], first["session_company"], first["company"]["id"]), (2, a.id, a.id))
        late = {"X_ERP_Epoch": w.epoch, "X_ERP_Context": f"{w.account}/{a.id}", "X_ERP_Book": w.book}
        w.choose(b.id)
        w.choose(a.id)
        w.me()
        self.assertEqual(w.epoch, 4)
        # 第一次在甲店时发出、现在才到的请求：企业对得上，代次对不上，照样不收
        body = {"key": uuid.uuid4().hex, "type": "sale", "party": a.walkin, "warehouse": a.wh, "lines": [{"product": 1, "qty": "1", "price": "1"}]}
        self.assertEqual(w.raw("POST", "/docs", body, **late).json()["code"], "scope_changed")
        self.assertEqual(w.raw("GET", "/products", **late).json()["code"], "scope_changed")
        self.assertEqual(w.raw("GET", "/products").status_code, 200)

    def test_two_switches_at_once_only_one_wins(self):
        a, b = two_shops()
        w = Win(a.phone)
        for _ in range(5):
            out, gate = [], threading.Barrier(2)

            def go(company, epoch=w.epoch, was=w.company):
                gate.wait()
                out.append(w.raw("POST", "/choose", {"company": company, "expected_company": was}, X_ERP_Epoch=epoch))
            ts = [threading.Thread(target=go, args=(c,)) for c in (a.id, b.id)]
            [t.start() for t in ts], [t.join() for t in ts]
            self.assertEqual(sorted(r.status_code for r in out), [200, 409])
            won = next(r for r in out if r.status_code == 200).json()
            w.epoch, w.company = won["session_epoch"], won["session_company"]
            self.assertEqual(w.me()["company"]["id"], w.company)

    def test_blocked_company_still_switches_away(self):
        a, b = two_shops()
        boss = make_ops_staff()
        for how, undo in (("expired", None), ("frozen", None)):
            w = Win(a.phone)
            w.choose(a.id)
            if how == "expired":
                rows("UPDATE company SET expires = current_date - 2 WHERE id = $1", a.id, db_name="platform")
            else:
                rows("UPDATE company SET frozen = true WHERE id = $1", a.id, db_name="platform")
            try:
                m = w.raw("GET", "/me").json()
                self.assertTrue(m["blocked"], how)
                self.assertEqual((m["company"], m["session_company"]), (None, a.id))         # 进不去，但还绑着甲店
                self.assertEqual(w.choose(b.id).status_code, 200)
                self.assertEqual(w.me()["company"]["id"], b.id)
            finally:
                rows("UPDATE company SET expires = current_date + 30, frozen = false WHERE id = $1", a.id, db_name="platform")
        del boss

    def test_join_moves_epoch(self):
        a, b = Shop("甲"), Shop("乙")
        code = b.post("/members", {"phone": a.phone, "name": "老板", "role": "admin"})["code"]
        w = Win(a.phone)
        self.assertEqual((w.epoch, w.company), (1, None))       # 有邀请没处理，先让他选
        r = w.raw("POST", "/join", {"company": b.id, "code": code, "expected_company": a.id})
        self.assertEqual(r.json()["code"], "scope_changed")
        self.assertEqual(rows("SELECT code IS NOT NULL AS waiting FROM membership WHERE account=$1 AND company=$2", a.account, b.id, db_name="platform")[0]["waiting"], True)
        r = w.raw("POST", "/join", {"company": b.id, "code": code, "expected_company": None})
        self.assertEqual((r.json()["session_epoch"], r.json()["session_company"]), (2, b.id))
        w.epoch, w.company = 2, b.id
        self.assertEqual(w.me()["company"]["id"], b.id)
        self.assertIn(w.raw("GET", "/members").status_code, (200,))

    def test_revoked_session_and_disabled_member(self):
        s = Shop()
        who = s.staff("sales")
        w = Win(who.phone)
        s.http.put(f"/members/{who.account}", json={"role": "sales", "active": False, "name": "sales"})
        m = w.raw("GET", "/me").json()
        self.assertTrue(m.get("blocked"))
        self.assertIn(w.raw("GET", "/products").status_code, (403,))
        self.assertEqual(w.raw("POST", "/logout").status_code, 200)
        self.assertEqual(w.raw("GET", "/products").status_code, 401)

    # ---------- 切换和在途的写入 ----------

    @contextlib.contextmanager
    def paused(self, company):
        """让这家的下一个业务请求停在“身份核对过、还没进业务事务”的地方。"""
        arrived, resume, real = threading.Event(), threading.Event(), auth.work

        @contextlib.asynccontextmanager
        async def gated(at, *args, **kw):
            if at == company and not arrived.is_set():
                arrived.set()
                await asyncio.to_thread(resume.wait, 10)
            async with real(at, *args, **kw) as w:
                yield w

        auth.work = gated
        try:
            yield arrived, resume
        finally:
            resume.set()
            auth.work = real

    def test_write_cannot_land_after_switch_or_logout(self):
        """切走、退出已经答复成功以后，旧登录还在路上的写入必须整笔回滚。"""
        a, b = two_shops()
        p = a.product("水")
        a.doc("purchase", [(p, 10, 1)], party=a.party("supplier"))
        body = {"type": "sale", "party": a.walkin, "warehouse": a.wh, "approve": True, "lines": [{"product": p, "qty": "1", "price": "2"}]}
        for leave, status, code in (
            (lambda w: w.choose(b.id), 409, "scope_changed"),
            (lambda w: w.raw("POST", "/logout"), 401, None),
            (lambda w: w.raw("POST", "/password", {"old": "test1234", "new": "test12345"}), None, None),
        ):
            w = Win(a.phone)
            w.choose(a.id)
            w.me()
            key, got = uuid.uuid4().hex, []
            with self.paused(a.id) as (arrived, resume):
                t = threading.Thread(target=lambda: got.append(w.raw("POST", "/docs", body | {"key": key})))
                t.start()
                self.assertTrue(arrived.wait(5))
                left = leave(w)
                self.assertEqual(left.status_code, 200, left.text)
                resume.set()
                t.join(10)
            saved = rows("SELECT id FROM doc WHERE company=$1 AND key=$2", a.id, key)
            if status is None:          # 改密码保留当前登录，不影响在途的写入
                self.assertEqual((got[0].status_code, len(saved)), (200, 1), got[0].text)
            else:
                self.assertEqual((got[0].status_code, got[0].json().get("code"), len(saved)), (status, code, 0), got[0].text)
        self.assertEqual(rows("SELECT qty FROM stock WHERE company=$1 AND product=$2", a.id, p)[0]["qty"], 9)

    def test_switch_waits_for_a_write_that_is_committing(self):
        """反过来：写入已经到了提交这一步，切换就等它落定，两边都算数。"""
        a, b = two_shops()
        w = Win(a.phone)
        w.choose(a.id)
        w.me()
        inside, resume, real = threading.Event(), threading.Event(), auth.windows.held

        @contextlib.asynccontextmanager
        async def slow(who):
            async with real(who):
                yield
                inside.set()                          # 业务库已经提交，平台库的锁还没放
                await asyncio.to_thread(resume.wait, 10)

        auth.windows.held = slow
        try:
            made, moved = [], []
            t = threading.Thread(target=lambda: made.append(w.raw("POST", "/parties", {"kind": "customer", "name": "老张"})))
            t.start()
            self.assertTrue(inside.wait(5))
            s = threading.Thread(target=lambda: moved.append(w.choose(b.id)))
            s.start()
            s.join(0.4)
            self.assertTrue(s.is_alive())
            resume.set()
            t.join(10), s.join(10)
        finally:
            resume.set()
            auth.windows.held = real
        self.assertEqual((made[0].status_code, moved[0].status_code), (200, 200), made[0].text)
        self.assertEqual(len(rows("SELECT 1 FROM party WHERE company=$1 AND name='老张'", a.id)), 1)

    def test_many_writes_at_once_do_not_starve_the_pool(self):
        """每笔写入提交时都要借一条平台连接。同时来的写入比连接多，也只能排队，不能互相等死。"""
        s = Shop()
        w, got = Win(s.phone), []
        ts = [threading.Thread(target=lambda n=n: got.append(w.raw("POST", "/parties", {"kind": "customer", "name": f"客户{n}"}).status_code)) for n in range(60)]
        [t.start() for t in ts]
        [t.join(30) for t in ts]
        self.assertEqual(got, [200] * 60)

    async def backup(self, company):
        src, dst = [await asyncpg.connect(config.DB_OWNER_URLS[name]) for name in ("biz0", "biz1")]
        try:
            await copy(src, dst, company)
        finally:
            await src.close()
            await dst.close()

    def test_restore_signs_out_windows_only(self):
        a, _ = two_shops()
        w, web = Win(a.phone), Client().login(a.phone)
        w.choose(a.id)
        web.post("/choose", {"company": a.id})
        asyncio.run(self.backup(a.id))
        asyncio.run(restore(a.id, DB.url("erp_owner", "biz1"), lambda _: True))
        self.assertEqual(w.raw("GET", "/me").status_code, 401)
        self.assertEqual(web.get("/me")["company"]["id"], a.id)

    # ---------- 查单 ----------

    def test_lookup_finds_only_my_own(self):
        s = Shop()
        p = s.product("水")
        s.doc("purchase", [(p, 10, 1)], party=s.party("supplier"))
        seller = s.staff("sales")
        w, boss = Win(seller.phone), Win(s.phone)
        key = uuid.uuid4().hex
        self.assertEqual(w.raw("POST", "/desktop/lookup", {"kind": "doc", "key": key}).json(), {"state": "not_found"})
        body = {"key": key, "type": "sale", "party": s.walkin, "warehouse": s.wh, "lines": [{"product": p, "qty": "1", "price": "2"}]}
        made = w.raw("POST", "/docs", body)
        self.assertEqual(made.status_code, 200, made.text)
        got = w.raw("POST", "/desktop/lookup", {"kind": "doc", "key": key}).json()
        mine = {"id": made.json()["id"], "no": made.json()["no"], "status": "draft"}
        self.assertEqual(got, {"state": "found", **mine, "reply": mine})
        # 老板看得到那张单，但编号不是他提交的，只答没有
        self.assertEqual(boss.raw("POST", "/desktop/lookup", {"kind": "doc", "key": key}).json(), {"state": "not_found"})
        other = Win(Shop().phone)
        self.assertEqual(other.raw("POST", "/desktop/lookup", {"kind": "doc", "key": key}).json(), {"state": "not_found"})
        # 查过不改账，重发仍是同一张
        again = w.raw("POST", "/docs", body).json()
        self.assertEqual((again["id"], again["repeated"]), (made.json()["id"], True))
        # 收回查看权限以后不再给单号
        s.http.put(f"/members/{seller.account}", json={"role": "sales", "name": "sales", "perms": ["product.view"], "active": True}).raise_for_status()
        self.assertEqual(w.raw("POST", "/desktop/lookup", {"kind": "doc", "key": key}).json(), {"state": "forbidden"})

    def test_lookup_cash_voucher_and_bad_input(self):
        s = Shop()
        w = Win(s.phone)
        key = uuid.uuid4().hex
        party = s.party()
        r = w.raw("POST", "/cash", {"key": key, "type": "receive", "party": party, "funds": [{"fund": s.funds["现金"], "amount": "5"}]})
        self.assertEqual(r.status_code, 200, r.text)
        got = w.raw("POST", "/desktop/lookup", {"kind": "cash", "key": key}).json()
        self.assertEqual((got["state"], got["id"], got["status"]), ("found", r.json()["id"], "done"))
        self.assertEqual(w.raw("POST", "/desktop/lookup", {"kind": "doc", "key": key}).json(), {"state": "not_found"})
        key = uuid.uuid4().hex
        r = w.raw("POST", "/wallet", {"key": key, "party": party, "amount": "10", "bonus": "1", "fund": s.funds["现金"]})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(w.raw("POST", "/desktop/lookup", {"kind": "voucher", "key": key}).json()["id"], r.json()["voucher"])
        self.assertEqual(w.raw("POST", "/desktop/lookup", {"kind": "invoice", "key": key}).json(), {"state": "not_found"})
        # 查到以后给的就是“同一个编号再交一次”的答复，页面不用分两种
        self.assertEqual(w.raw("POST", "/desktop/lookup", {"kind": "voucher", "key": key}).json()["reply"], r.json())
        for bad in ({"kind": "session", "key": key}, {"kind": "doc", "key": "a' OR 1=1"}, {"kind": "doc", "key": "short"}, {"kind": "doc"}):
            self.assertEqual(w.raw("POST", "/desktop/lookup", bad).status_code, 422, bad)

    def test_lookup_replies_like_a_resubmit(self):
        """收银和零售退货：查到的内容和重交一次得到的完全一样，页面才显示得出实收和积分。"""
        s = Shop()
        s.http.put("/settings", json={"wallet_enabled": True}).raise_for_status()
        p, w = s.product("水", retail_price="2"), Win(s.phone)
        s.doc("purchase", [(p, 10, 1)], party=s.party("supplier"))
        sale = {"key": uuid.uuid4().hex, "type": "sale", "party": s.party(), "warehouse": s.wh, "paid": "4", "paid_fund": s.funds["现金"], "lines": [{"product": p, "qty": "2", "price": "2"}]}
        first = w.raw("POST", "/retail/checkout", sale)
        self.assertEqual(first.status_code, 200, first.text)
        got = w.raw("POST", "/desktop/lookup", {"kind": "doc", "key": sale["key"]}).json()
        self.assertEqual(got["reply"] | {"repeated": True}, w.raw("POST", "/retail/checkout", sale).json())
        self.assertEqual(got["reply"]["paid"], "4")
        self.assertIn("points", got["reply"])

    def test_lookup_needs_the_same_rights_as_the_document(self):
        """看得到单据详情才答 found。盘点要有那个仓库的库存权限，供应商期初欠款要看得到成本。"""
        s = Shop()
        p, second = s.product("水"), s.post("/warehouses", {"name": "二仓"})["id"]
        keeper = s.staff("keeper")
        w, key = Win(keeper.phone), uuid.uuid4().hex
        made = w.raw("POST", "/docs", {"key": key, "type": "count", "warehouse": s.wh, "lines": [{"product": p, "qty": "1"}]})
        self.assertEqual(made.status_code, 200, made.text)
        ask = lambda: (w.raw("GET", f"/docs/{made.json()['id']}").status_code, w.raw("POST", "/desktop/lookup", {"kind": "doc", "key": key}).json()["state"])
        self.assertEqual(ask(), (200, "found"))
        s.http.put(f"/members/{keeper.account}", json={"role": "keeper", "name": "仓管", "scopes": {"stock": [second]}, "active": True}).raise_for_status()
        self.assertEqual(ask(), (403, "forbidden"))

    def test_malformed_minimum_stops_the_server_from_starting(self):
        """写成 v1.2.0、1.2 或安装包的四段式：启动时就说清楚，不能等到每个请求都出错。"""
        run = lambda v: subprocess.run([sys.executable, "-c", "import erp.windows"], cwd=Path(__file__).resolve().parents[1], env=os.environ | {"ERP_MIN_WIN_VERSION": v}, capture_output=True, text=True)
        for bad in ("v1.2.0", "1.2", "1.2.0.0", "1.2.65536"):
            r = run(bad)
            self.assertNotEqual(r.returncode, 0, bad)
            self.assertIn("ERP_MIN_WIN_VERSION", r.stderr)
        for good in ("", "1.2.0"):
            self.assertEqual(run(good).returncode, 0, good)

    def test_legacy_clients_keep_their_protocol(self):
        a, b = two_shops()
        c = Client().login(a.phone)
        self.assertEqual(c.post("/choose", {"company": b.id}), {"ok": True})
        self.assertEqual(c.get("/me")["company"]["id"], b.id)
        self.assertEqual(c.post("/choose", {"company": a.id}), {"ok": True})
        self.assertTrue(c.get("/home"))


if __name__ == "__main__":
    unittest.main()
