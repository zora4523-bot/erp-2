"""模拟云盒、蓝牙接收端的发送内容和状态。"""

import asyncio
import base64
import hashlib
import runpy
import secrets
import socket
import subprocess
import sys
import tempfile
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock, call, patch
from urllib.error import HTTPError

import asyncpg

from .support import DB, PORT, Client, Fail, Shop, rows


class Printing(unittest.TestCase):
    def setUp(self):
        self.s = s = Shop()
        self.p = s.product(
            "白色 T 恤",
            barcode="6901234567890",
            attributes={"尺码": "S"},
            retail_price=30,
            opening=[dict(warehouse=s.wh, qty=5, price=8)],
        )
        self.sale = s.doc("sale", [(self.p, 2, 20)], party=s.walkin)
        self.key = secrets.token_urlsafe(32)
        self.device = Client()
        self.device.http.headers["Authorization"] = "Box " + self.key
        self.qr = "erp2:print:" + str(s.id) + ":" + hashlib.sha256(self.key.encode()).hexdigest()
        self.box = s.post("/print/boxes", {"name": "仓库", "pair": self.qr})["id"]

    def take(self, client=None):
        return (client or self.device).post("/print/claim", dict(company=self.s.id))

    def send(self, **kw):
        return self.s.post("/print/jobs", dict(box=self.box, key=uuid.uuid4().hex, doc=self.sale) | kw)

    def test_box_manager_and_user_are_separate(self):
        s = self.s
        manager = s.staff("keeper", perms=["setting.edit"])
        user = s.staff("keeper", perms=["print.cloud", "sale.view"])
        for actor in (manager, user):
            self.assertEqual(actor.get("/print/boxes")["rows"][0]["id"], self.box)
        for which in ("boxes", "jobs"):
            with self.assertRaises(Fail) as bad:
                s.staff("keeper").get(f"/print/{which}")
            self.assertEqual(bad.exception.status, 403)
        self.take()
        payload = dict(box=self.box, key=uuid.uuid4().hex, doc=self.sale)
        with self.assertRaises(Fail):
            manager.post("/print/jobs", payload)
        with self.assertRaises(Fail):
            manager.get("/print/jobs")
        job = user.post("/print/jobs", payload)
        self.assertEqual(self.take()["job"]["id"], job["id"])
        path = f"/print/boxes/{self.box}/disable"
        with self.assertRaises(Fail):
            user.post(path)
        with self.assertRaisesRegex(Fail, "等待回执"):
            manager.post(path)
        self.device.post("/print/ack", dict(company=s.id, job=job["id"], success=True, note="写入"))
        manager.post(path)
        self.assertFalse(manager.get("/print/boxes")["rows"])
        self.assertTrue(manager.post("/print/boxes", {"name": "换名", "pair": self.qr})["id"])

    def test_label_boundaries_and_stale_templates(self):
        s = self.s
        template = dict(name="吊牌", width=40, height=35)
        headers = {"X-ERP-App": "1"}
        body = dict(protocol="tspl", labels=[dict(product=self.p)])
        with self.assertRaises(Fail) as mobile:
            s.call("PUT", "/print/labels", headers=headers, json=[template])
        self.assertEqual(mobile.exception.status, 403)
        with self.assertRaisesRegex(Fail, "高度"):
            s.put("/print/labels", [dict(template, height=25, fields=["name", "brand", "code", "spec"])])
        s.put("/print/labels", [template])
        self.assertEqual(s.post("/print/render", dict(body, layout="吊牌"))["copies"], 1)
        s.put("/print/labels", [])
        with self.assertRaisesRegex(Fail, "模板已变更"):
            s.post("/print/render", dict(body, layout="吊牌"))
        with self.assertRaises(Fail) as invalid:
            s.post("/print/render", dict(body, doc=0))
        self.assertEqual(invalid.exception.status, 422)
        self.assertEqual(s.post("/print/render", body)["copies"], 1)
        for barcode in ("中文123", "X" * 32):
            p = s.product("品种" + barcode, barcode=barcode)
            with self.assertRaisesRegex(Fail, "条码"):
                s.post("/print/render", dict(body, labels=[dict(product=p)]))
        with self.assertRaisesRegex(Fail, "1000"):
            s.post("/print/render", dict(body, labels=[dict(product=self.p, copies=1000), dict(product=p)]))
        other = s.warehouse("外仓")
        user = s.staff("keeper", scopes={"stock": [s.wh]})
        with self.assertRaises(Fail) as bad:
            user.post("/print/render", dict(body, warehouse=other))
        self.assertEqual(bad.exception.status, 403)
        s.put("/settings", dict(headings=[dict(title="  城北  ")]))
        self.assertEqual(s.get("/me")["company"]["settings"]["headings"][0]["title"], "城北")

    def test_uncertain_ack_and_repeat_checks(self):
        s = self.s
        self.take()
        jid = self.send()["id"]
        path = f"/print/jobs/{jid}/repeat"
        repeat = dict(key=uuid.uuid4().hex)
        user = s.staff("keeper", perms=["print.cloud", "sale.view"])
        with self.assertRaises(Fail) as missing:
            user.post(path, repeat)
        self.assertEqual(missing.exception.status, 404)
        with self.assertRaisesRegex(Fail, "尚未结束"):
            s.post(path, repeat)
        self.take()
        secret = secrets.token_urlsafe(32)
        s.post("/print/boxes", dict(pair=f"erp2:print:{s.id}:" + hashlib.sha256(secret.encode()).hexdigest(), name="独立设备"))
        other = Client()
        other.http.headers["Authorization"] = "Box " + secret
        ack = dict(company=s.id, job=jid, success=True, note="写入")
        with self.assertRaises(Fail) as refused:
            other.post("/print/ack", ack)
        self.assertEqual(refused.exception.status, 409)
        rows("UPDATE print_job SET expires_at=now()-interval '1 second' WHERE company=$1", s.id)
        with self.assertRaises(Fail) as late:
            self.device.post("/print/ack", ack)
        self.assertEqual(late.exception.status, 409)
        self.assertIsNone(self.take()["job"])
        self.assertEqual(s.get("/print/jobs")["rows"][0]["state"], "unknown")
        self.assertEqual(s.get(f"/docs/{self.sale}")["printed"], 0)
        s.put("/settings", dict(print_title="现已换用的新抬头"))
        with self.assertRaisesRegex(Fail, "重新预览"):
            s.post(path, repeat)

    def test_claim_ack_repeat(self):
        s = self.s
        with self.assertRaises(Fail):
            self.send()
        self.assertIsNone(self.take()["job"])
        key = uuid.uuid4().hex
        job = self.send(key=key)
        self.assertEqual(job["id"], self.send(key=key)["id"])
        with ThreadPoolExecutor(2) as pool:
            jobs = [x["job"] for x in pool.map(self.take, [self.device, self.device]) if x["job"]]
        self.assertEqual(len(jobs), 1)
        self.assertIn("白色".encode("gbk"), base64.b64decode(jobs[0]["data"]))
        self.assertIsNone(self.take()["job"])
        ack = dict(company=s.id, job=job["id"], success=True, note="已写到测试文件")
        self.device.post("/print/ack", ack)
        self.device.post("/print/ack", ack)
        self.assertEqual(s.get(f"/docs/{self.sale}")["printed"], 1)
        self.assertEqual(s.get("/print/jobs", doc=self.sale)["rows"][0]["state"], "sent")
        again = s.post(f"/print/jobs/{job['id']}/repeat", {"key": uuid.uuid4().hex})
        self.assertNotEqual(again["id"], job["id"])
        self.assertEqual(self.take()["job"]["id"], again["id"])
        self.device.post("/print/ack", ack | dict(job=again["id"], success=False, note="缺纸"))
        self.assertEqual(s.get("/print/jobs", doc=self.sale)["rows"][0]["state"], "failed")
        self.assertEqual(s.get(f"/docs/{self.sale}")["printed"], 1)

    def test_label_protocols_and_isolation(self):
        s = self.s
        for protocol, header, expected in [("tspl", b"SIZE", b"PRINT 3,1"), ("zpl", b"^XA", b"^PQ3")]:
            args = dict(protocol=protocol, labels=[dict(product=self.p, copies=7)], by_stock=True)
            label = s.post("/print/render", args)
            raw = base64.b64decode(label["data"])
            self.assertTrue(raw.startswith(header))
            self.assertIn(expected, raw)
            self.assertIn(b"6901234567890", raw)
            self.assertEqual(label["copies"], 3)
            self.assertEqual(s.post("/print/render", args | dict(by_stock=False))["copies"], 7)
        with self.assertRaises(Fail):
            Shop().post("/print/boxes", dict(pair=self.qr, name="别家"))
        with self.assertRaises(Fail):
            self.take(Client())
        with self.assertRaises(Fail):
            s.staff("sales").post("/print/boxes", dict(pair=self.qr, name="无权"))
        self.take()
        job = self.send()
        rows("UPDATE print_job SET expires_at=now()-interval '1 second' WHERE company=$1", s.id)
        self.assertIsNone(self.take()["job"])
        expired = s.get("/print/jobs")["rows"][0]
        self.assertEqual((expired["id"], expired["state"]), (job["id"], "expired"))
        s.post(f"/print/boxes/{self.box}/disable")
        with self.assertRaises(Fail):
            self.take()

    def test_backup_does_not_reauthorize_or_reprint(self):
        from erp.move import copy, restore

        s = self.s
        self.take()
        claimed = self.send()["id"]
        self.assertEqual(self.take()["job"]["id"], claimed)
        queued = self.send()["id"]
        s.post("/books/preview", {"mode": "keep"})

        async def backup():
            a = await asyncpg.connect(DB.url("erp_owner", "biz0"))
            b = await asyncpg.connect(DB.url("erp_owner", "biz1"))
            try:
                await copy(a, b, s.id)
            finally:
                await a.close()
                await b.close()

        asyncio.run(backup())
        self.device.post("/print/ack", dict(company=s.id, job=claimed, success=True))
        s.post(f"/print/boxes/{self.box}/disable")
        pair = "erp2:print:" + str(s.id) + ":" + hashlib.sha256(secrets.token_bytes(24)).hexdigest()
        new = s.post("/print/boxes", dict(pair=pair, name="新仓库"))["id"]
        asyncio.run(restore(s.id, DB.url("erp_owner", "biz1"), lambda _: True))
        s.http.headers["X-ERP-Book"] = str(s.get("/me")["company"]["generation"])
        with self.assertRaises(Fail):
            self.take()
        active = s.get("/print/boxes")["rows"]
        self.assertEqual([(x["id"], x["online"]) for x in active], [(new, False)])
        self.assertEqual({x["id"]: x["state"] for x in s.get("/print/jobs")["rows"]}, {queued: "expired", claimed: "unknown"})
        self.assertEqual(rows("SELECT pending FROM tenant WHERE id=$1", s.id)[0][0], None)
        s.post("/print/boxes", dict(pair=self.qr, name="重新绑定"))
        self.assertIsNone(self.take()["job"])

    def test_receiver(self):
        root = Path(__file__).resolve().parents[3]
        s = self.s
        self.take()
        job = self.send()
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            (folder / "box.key").write_text(self.key)
            cmd = [
                sys.executable,
                str(root / "tools/print_box.py"),
                "--server",
                f"http://127.0.0.1:{PORT}",
                "--company",
                str(s.id),
                "--key-file",
                str(folder / "box.key"),
                "--output",
                temp,
                "--once",
            ]
            done = subprocess.run(cmd, timeout=10, capture_output=True, check=False)
            self.assertEqual(done.returncode, 0, done.stderr.decode())
            self.assertNotIn(self.key, done.stdout.decode())
            self.assertEqual(len(list(folder.glob("*.bin"))), 1)
            self.assertIn("销售单".encode("gbk"), next(folder.glob("*.bin")).read_bytes())
            sent = s.get("/print/jobs")["rows"][0]
            self.assertEqual((sent["id"], sent["state"]), (job["id"], "sent"))

    def test_invalid_server_rejected_before_pairing(self):
        tool = Path(__file__).resolve().parents[3] / "tools/print_box.py"
        with tempfile.TemporaryDirectory() as temp:
            key = Path(temp) / "device.key"
            for addr in ("https://bad host", "https://@localhost", "https://localhost:", "https://local\\host"):
                bad = subprocess.run([sys.executable, str(tool), "--company", str(self.s.id), "--server", addr,
                                      "--key-file", str(key), "--pair"], capture_output=True, timeout=5)
                self.assertEqual(bad.returncode, 2)
                self.assertFalse(key.exists())

    def test_receiver_retries_only_acknowledgements(self):
        box = runpy.run_path(str(Path(__file__).resolve().parents[3] / "tools/print_box.py"))
        self.assertEqual(box["printer_address"]("[::1]:9100"), ("::1", 9100))
        ack = call("ack", job=42, success=True, note="送达")
        with patch("time.sleep") as delay:
            transport = Mock(side_effect=[TimeoutError(), ValueError(), {"ok": True}])
            self.assertEqual(box["confirm"](transport, 42, True, "送达"), {"ok": True})
            self.assertEqual(transport.call_args_list, [ack] * 3)
            self.assertEqual(delay.call_args_list, [call(1), call(2)])
            rejected = Mock(side_effect=HTTPError("", 409, "过期", {}, None))
            with self.assertRaises(HTTPError):
                box["confirm"](rejected, 42, False, "缺纸")
            rejected.assert_called_once_with("ack", job=42, success=False, note="缺纸")

    def test_receiver_tcp_and_bad_configuration(self):
        root = Path(__file__).resolve().parents[3]
        s = self.s
        self.take()
        job = self.send()["id"]
        expected = base64.b64decode(s.post("/print/render", dict(doc=self.sale))["data"])
        with tempfile.TemporaryDirectory() as temp:
            key = Path(temp) / "box.key"
            key.write_text(self.key)
            def receiver(address):
                return subprocess.run([sys.executable, str(root / "tools/print_box.py"), "--company", str(s.id),
                      "--server", f"http://127.0.0.1:{PORT}", "--key-file", str(key), "--once", "--printer", address],
                      capture_output=True, timeout=15)
            for bad in ("127.0.0.1", "127.0.0.1:0", "[::1]:99999", "127.0.0.1:9100/path"):
                self.assertEqual(receiver(bad).returncode, 2)
            self.assertEqual(s.get("/print/jobs")["rows"][0]["state"], "queued")
            with socket.create_server(("127.0.0.1", 0)) as printer:
                printer.settimeout(4)
                dest = f"127.0.0.1:{printer.getsockname()[1]}"
                self.assertEqual(receiver(dest).returncode, 0)
                conn, _ = printer.accept()
                with conn, conn.makefile("rb") as stream:
                    self.assertEqual(stream.read(), expected)
            self.send()
            self.assertEqual(receiver(dest).returncode, 1)
            recent, first = s.get("/print/jobs")["rows"][:2]
            self.assertEqual((recent["state"],first["state"],first["id"]), ("failed", "sent", job))
            self.assertEqual(s.get(f"/docs/{self.sale}")["printed"], 1)

    def test_print_and_switch(self):
        s = self.s
        self.take()
        first = self.send()
        self.take()
        args = dict(mode="keep")
        preview = s.post("/books/preview", args)
        apply = {k: preview[k] for k in ("name", "challenge")}
        with self.assertRaises(Fail):
            s.post("/books/apply", apply)
        with self.assertRaises(Fail):
            s.post(f"/print/boxes/{self.box}/disable")
        self.device.post("/print/ack", dict(company=s.id, job=first["id"], success=True))
        self.send()

        def switch(**plan):
            v = s.post("/books/preview", plan)
            result = s.post("/books/apply", {k: v[k] for k in ("name", "challenge")})
            s.http.headers["X-ERP-Book"] = str(result["generation"])

        switch(mode="all")
        self.assertIsNone(self.take()["job"])
        switch(mode="restore", target=0)
        self.assertIsNone(self.take()["job"])
        self.assertEqual([x["state"] for x in s.get("/print/jobs")["rows"]], ["expired", "sent"])

    def test_preview_content_and_rights(self):
        s = self.s
        arg = dict(doc=self.sale, template="standard", title="烟雨", sizes=True, footer="请清点", width=32)
        self.take()
        old = s.post("/print/render", arg)
        self.assertIn("S×2", old["text"])
        self.assertIn("请清点", old["text"])
        self.assertNotIn("40.00", s.post("/print/render", arg | dict(prices=False))["text"])
        with self.assertRaises(Fail):
            self.send(**(arg | dict(title="其他抬头")), preview=old["fingerprint"])
        self.assertIsNone(self.take()["job"])
        self.sale = s.doc("purchase", [(self.p, 1, 89)], party=s.party("supplier"))
        user = s.staff("keeper", perms=["buy.view", "stock.view", "print.cloud"], see_cost=False)
        self.assertNotIn("89.00", user.post("/print/render", dict(doc=self.sale))["text"])
        self.assertNotIn("合计", user.post("/print/render", dict(doc=self.sale))["text"])
        with self.assertRaises(Fail):
            s.put("/print/labels", [dict(name="错", fields=["spec", "spec"])])
        with self.assertRaises(Fail):
            s.put("/settings", dict(headings=[dict(title=" 重复 "), dict(title="重复")]))

    def test_receipt_follows_field_settings(self):
        """字段设置里关掉的规格、送货地址不印，赠品用改过的名字；这类单据单独设过的优先；写在单上的备注照常印。"""
        s = self.s
        self.take()
        goods = s.product("酱油", spec="500 毫升")
        buyer = s.party(name="城东食堂", profile={"addresses": [{"address": "城东路 8 号", "default": True}]})
        lines = [(goods, 2, 10), dict(product=goods, qty=1, price=0, gift=True, note="附赠一瓶")]
        order = s.doc("sale_order", lines, party=buyer, note="下午送")

        def receipt(template="standard"):
            return s.post("/print/render", dict(doc=order, template=template))["text"]

        for template in ("standard", "simple"):
            for word in ("500 毫升", "城东路 8 号", "(赠品)", "附赠一瓶", "下午送"):
                self.assertIn(word, receipt(template), template)
            self.assertEqual(receipt(template).count("附赠一瓶"), 1, template)
        hidden = {k: dict(hidden=True) for k in ("spec", "address", "note")} | {"gift": dict(label="搭赠")}
        s.put("/settings", dict(fields=hidden))
        text = receipt()
        for word in ("500 毫升", "城东路 8 号", "赠品"):
            self.assertNotIn(word, text)
        for word in ("酱油  2瓶", "(搭赠)", "附赠一瓶", "下午送", "合计 20.00"):
            self.assertIn(word, text)
            self.assertIn(word, receipt("simple"))
        s.put("/settings", dict(fields=hidden | {"sale_order.spec": dict(label="包装"), "sale.address": {}}))
        text = receipt()
        self.assertIn("500 毫升", text)
        self.assertNotIn("城东路 8 号", text)
