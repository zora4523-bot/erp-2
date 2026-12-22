"""Windows 客户端和服务器的约定：版本下限、会话渠道、切换企业的代次、断网后查单。

规划见 docs/content/decisions/windows.md，对应验收 W02、W04、W05、W08、W18 的服务端部分。
"""

import threading
import unittest
import uuid

import httpx

from .support import PORT, Client, Shop, config, make_ops_staff, rows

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
        self.assertEqual(got, {"state": "found", "id": made.json()["id"], "no": made.json()["no"], "status": "draft"})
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
        for bad in ({"kind": "session", "key": key}, {"kind": "doc", "key": "a' OR 1=1"}, {"kind": "doc", "key": "short"}, {"kind": "doc"}):
            self.assertEqual(w.raw("POST", "/desktop/lookup", bad).status_code, 422, bad)

    def test_legacy_clients_keep_their_protocol(self):
        a, b = two_shops()
        c = Client().login(a.phone)
        self.assertEqual(c.post("/choose", {"company": b.id}), {"ok": True})
        self.assertEqual(c.get("/me")["company"]["id"], b.id)
        self.assertEqual(c.post("/choose", {"company": a.id}), {"ok": True})
        self.assertTrue(c.get("/home"))


if __name__ == "__main__":
    unittest.main()
