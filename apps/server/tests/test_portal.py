"""扫码确认、企业通知和试用服务互相隔离。"""

import datetime as dt
import unittest
import uuid

from .support import Client, Fail, Shop, rows


class Portal(unittest.TestCase):
    def test_browser_confirmation(self):
        s = Shop()
        pc = Client()
        challenge = pc.post("/qr/start")
        self.assertNotIn("token", challenge)
        data = {"ticket": challenge["ticket"]}
        self.assertEqual(pc.post("/qr/poll", data)["state"], "waiting")
        self.assertEqual(s.post("/qr/info", data)["code"], challenge["code"])
        with self.assertRaises(Fail):
            Client().post("/qr/poll", data)
        s.post("/qr/decide", data | dict(approve=True, code=challenge["code"]))
        reply = pc.post("/qr/poll", data)
        self.assertTrue(reply["ok"])
        self.assertFalse(reply.get("token"))
        self.assertEqual(pc.get("/me")["company"]["id"], s.id)
        with self.assertRaises(Fail):
            pc.post("/qr/poll", data)
        with self.assertRaises(Fail):
            s.post("/qr/decide", data | dict(approve=True, code=challenge["code"]))

    def test_denied_expired_and_session_ended(self):
        s = Shop()
        pc = Client()
        for state in ("denied", "expired", "logout"):
            issued = pc.post("/qr/start")
            data = {"ticket": issued["ticket"]}
            if state == "expired":
                rows("UPDATE qr_login SET expires_at=now()-interval '1 second'", db_name="platform")
                with self.assertRaises(Fail):
                    s.post("/qr/info", data)
                self.assertEqual(pc.post("/qr/poll", data)["state"], "expired")
                continue
            s.post("/qr/decide", data | dict(approve=state != "denied", code=issued["code"]))
            if state == "logout":
                s.post("/logout")
            self.assertIn(pc.post("/qr/poll", data)["state"], ("denied", "expired"))
            with self.assertRaises(Fail):
                pc.get("/me")

    def test_stale_tab_can_log_out(self):
        s = Shop()
        s.http.headers["X-ERP-Context"] = f"{s.account}/{s.id+1}"
        with self.assertRaises(Fail) as stale:
            s.post("/content/read")
        self.assertEqual(stale.exception.status, 409)
        self.assertEqual(s.http.post("/logout", headers={"X-ERP":"0"}).status_code, 403)
        response = s.http.post("/logout")
        self.assertEqual(response.status_code, 200)
        self.assertIn("Max-Age=0", response.headers["set-cookie"])
        self.assertFalse(rows("SELECT 1 FROM session WHERE account=$1", s.account, db_name="platform"))
        self.assertEqual(s.http.post("/logout").status_code, 200)
        with self.assertRaises(Fail) as logged_out:
            s.get("/me")
        self.assertEqual(logged_out.exception.status, 401)

    def test_change_temporary_password(self):
        user = Shop().staff()
        path = "/password"
        with self.assertRaises(Fail) as bad:
            user.post(path, dict(old="test1234", new="test1234"))
        self.assertEqual(bad.exception.status, 422)
        for i in range(5):
            with self.assertRaisesRegex(Fail, "原密码不对"):
                user.post(path, dict(old="testbad1", new="other123"))
        with self.assertRaises(Fail) as busy:
            user.post(path, dict(old="test1234", new="other123"))
        self.assertEqual(busy.exception.status, 429)

    def test_messages_and_content(self):
        s, other = Shop(), Shop()
        sales = s.staff()
        content = dict(kind="notice", title="今日通知", body="今天盘点")
        s.post("/content", content)
        self.assertEqual(sales.get("/content", kind="notice")["unread"], 1)
        sales.post("/content/read")
        self.assertEqual(sales.get("/content", kind="notice")["unread"], 0)
        self.assertEqual(s.get("/content", kind="notice")["unread"], 1)
        self.assertEqual(other.get("/content", kind="notice")["count"], 0)
        with self.assertRaises(Fail):
            sales.post("/content", content)
        with self.assertRaises(Fail):
            s.post("/content", content | dict(kind="video", url="file:///tmp/test"))
        for bad in ("https://", "https://bad host/page", "https://a\tb.org/", "https://example.org:99999/doc", "https://example.org:example/", "http://example.org/"):
            with self.assertRaisesRegex(Fail, "HTTPS"):
                s.post("/content", content | dict(kind="web", url=bad))
        with self.assertRaisesRegex(Fail, "标题"):
            s.post("/content", content | dict(title="  "))
        for kind in ("article", "guide", "video", "web"):
            ref = s.post("/content", content | dict(kind=kind, url="https://example.org/demo"))["id"]
            self.assertTrue(any(x["id"] == ref for x in sales.get("/content", kind=kind)["rows"]))
            s.post(f"/content/{ref}/withdraw")
            self.assertFalse(any(x["id"] == ref for x in sales.get("/content", kind=kind)["rows"]))

    def test_trial_owner_only(self):
        from .support import make_ops_staff
        vendor = make_ops_staff(role="admin")
        today = dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).date()
        phone = f"139{uuid.uuid4().int % 100000000:08d}"
        data = dict(
            phone=phone,
            password="trial1234",
            owner="店主",
            name="新试用店",
            trial=True,
            plan="进销存试用",
            seats=3,
            expires=str(today + dt.timedelta(days=10)),
        )
        for field in ("plan", "owner", "name"):
            with self.subTest(field=field), self.assertRaisesRegex(Fail, "请填写"):
                vendor.post("/vendor/companies", data | {field: "　 "})
        self.assertEqual(vendor.get("/vendor/companies", q=phone)["count"], 0)
        result = vendor.post("/vendor/companies", data)
        trial = Client().login(phone, "trial1234")
        service = trial.get("/service")
        self.assertTrue(service["trial"])
        self.assertEqual(service["plan"], "进销存试用")
        self.assertEqual(trial.get("/me")["company"]["id"], result["id"])
        self.assertEqual(trial.get("/products")["count"], 0)
        v = vendor.get("/vendor/companies", q=phone)["rows"][0]
        self.assertTrue(v["trial"])
        with self.assertRaises(Fail):
            trial.get("/vendor/companies")
        with self.assertRaises(Fail):
            vendor.post("/vendor/companies", data)
        with self.assertRaises(Fail):
            Shop().staff("admin").get("/service")
        ver = v["version"]
        with self.assertRaisesRegex(Fail, "套餐"):
            vendor.post(f"/vendor/companies/{v['id']}/action", dict(action="plan", version=ver, plan="  "))
        self.assertEqual(trial.get("/service"), service)
        ver = vendor.post(f"/vendor/companies/{v['id']}/action", dict(action="plan", version=ver, plan="标准版"))["version"]
        ver = vendor.post(f"/vendor/companies/{v['id']}/action", dict(action="seats", version=ver, seats=6))["version"]
        vendor.post(f"/vendor/companies/{v['id']}/action", dict(action="sub_kind", version=ver, sub_kind="paid"))
        self.assertEqual((trial.get("/service")["seats"], trial.get("/service")["trial"]), (6, False))
