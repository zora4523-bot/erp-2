"""远程下发页面：打包、上传时的检查、签名、试点和全部发布、该发哪一版、撤回以后退回去。"""
import asyncio
import hashlib
import http.client
import importlib.util
import io
import itertools
import json
import re
import shutil
import struct
import subprocess
import tempfile
import threading
import time
import tracemalloc
import unittest
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

import httpx

from .support import PORT, Client, Fail, OPS_PORT, OpsClient, Shop, app as test_app, make_ops_staff, rows
from erp import API, bundles, config, vendor  # noqa: E402  要等测试环境设好以后再读配置

ROOT = Path(__file__).resolve().parents[3]
_spec = importlib.util.spec_from_file_location("bundle_tool", ROOT / "tools/bundle.py")
tool = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tool)
_n = itertools.count(1)
URL = f"http://127.0.0.1:{PORT}"


def fresh() -> str:
    """每次一个更新的版本号，库在整个测试里共用。"""
    return f"5.{next(_n)}.0"


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def plat(sql, *args):
    return rows(sql, *args, db_name="platform")


def app(token: str, version: str = "1.0.0", native: str | None = "1", platform: str = "ios") -> httpx.Client:
    """一台带凭证的 App。"""
    h = {"Authorization": f"Bearer {token}", "X-ERP-App": platform, "X-ERP-Version": version}
    return httpx.Client(base_url=f"{URL}/api", headers=h | ({"X-ERP-Native": native} if native is not None else {}), timeout=30)


def token_of(shop: Shop) -> str:
    return httpx.post(f"{URL}/api/login", json={"phone": shop.phone, "password": "test1234"}, headers={"X-ERP-App": "ios"}).json()["token"]


def cookie(who: Client | None) -> dict:
    return {"Cookie": f"erp_session={who.http.cookies['erp_session']}"} if who else {}


class Bundles(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.box = tempfile.TemporaryDirectory(prefix="erp-bundles-")
        box = Path(cls.box.name)
        cls.saved = {k: getattr(config, k) for k in ("WEB_DIR", "BUNDLE_DIR", "BUNDLE_KEYS", "PUBLIC_URL", "HTTPS", "MIN_APP_VERSION")}
        web = box / "web"
        (web / "assets").mkdir(parents=True)
        (web / "index.html").write_text("dist page")
        (web / "version.json").write_text('{"version":"1.0.0"}')
        (web / "assets/dist-a.js").write_text("dist js")
        (web / "icon.svg").write_text("<svg/>")
        config.WEB_DIR, config.BUNDLE_DIR = web, box / "bundles"
        bundles._dist = None
        # 在同进程内以独立前缀临时挂载 vendor.router，避免触动 app 的 /api/vendor/* 404 隔离，
        # 同时让 test_bundles 能动态修改 config.* / patch bundles.* 验证进程内缓存和签名校验。
        cls._orig_routes = list(test_app.router.routes)
        test_app.include_router(vendor.router, prefix="/_test_ops")
        added = test_app.router.routes[len(cls._orig_routes):]
        test_app.router.routes[:] = added + cls._orig_routes
        cls.boss = make_ops_staff(role="admin", name="老板")
        saved_cookies = dict(cls.boss.http.cookies)
        cls.boss.http.close()
        cls.boss.http = httpx.Client(base_url=f"{URL}/_test_ops/api", headers={"X-ERP": "1"}, timeout=30)
        cls.boss.http.cookies.update(saved_cookies)

    @classmethod
    def tearDownClass(cls):
        plat("UPDATE bundle SET state = 'draft'")         # 别的测试和这里共用一个库，不留下在发的版本
        test_app.router.routes[:] = cls._orig_routes
        for k, v in cls.saved.items():
            setattr(config, k, v)
        bundles._dist = None
        bundles.expire()
        cls.box.cleanup()

    def setUp(self):
        plat("UPDATE bundle SET state = 'draft'")         # 每个测试都从一个版本也没发开始
        bundles.expire()

    def refused(self, status, words, fn, *a, **k):
        with self.assertRaises(Fail) as e:
            fn(*a, **k)
        self.assertEqual(e.exception.status, status, e.exception)
        self.assertIn(words, e.exception.body["error"])

    def build(self, version=None, min_native=1, api=API, server="", key=None) -> tuple[str, bytes]:
        """用打包工具打一个页面包，返回版本号和压缩包。"""
        version = version or fresh()
        src = Path(self.box.name) / f"src-{version}"
        (src / "assets").mkdir(parents=True, exist_ok=True)
        (src / "index.html").write_text(f"page {version}")
        (src / f"assets/index-{version}.js").write_text(f"js {version}")
        if server:
            (src / "app-server.json").write_text(json.dumps({"server": server, "version": version, "keys": []}))
        out = src.parent / f"bundle-{version}.zip"
        tool.pack(src, out, version=version, min_native=min_native, api=api)
        if key:
            tool.sign(out, key)
        return version, out.read_bytes()

    def craft(self, inside: dict, listed: dict | None = None, **m) -> bytes:
        """手工拼一个包：inside 是包里的文件，listed 是清单里写的，默认和包里一样；m 换掉清单里的某几项。"""
        listed = inside if listed is None else listed
        m = {"version": fresh(), "minNative": 1, "api": API, "server": "", "files": [{"path": p, "sha256": sha(b), "size": len(b)} for p, b in sorted(listed.items())]} | m
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("bundle.json", json.dumps(m, separators=(",", ":")))
            for p, b in inside.items():
                z.writestr(p, b)
        return buf.getvalue()

    def upload(self, data: bytes, who=None, note=""):
        return (who or self.boss).call("POST", "/vendor/bundles", content=data, params={"note": note}, headers={"Content-Type": "application/zip"})

    def ship(self, version, state, companies=(), reason="发布说明"):
        body = {"state": state, "companies": list(companies)}
        if state == "live":
            body["reason"] = reason
        return self.boss.put(f"/vendor/bundles/{version}", body)

    def listing(self) -> dict:
        return {r["version"]: r for r in self.boss.get("/vendor/bundles")["rows"]}

    def failures(self, version) -> int:
        return plat("SELECT failures FROM bundle WHERE version = $1", version)[0]["failures"]

    def slow_db(self, seconds=0.3, read: threading.Event | None = None):
        """这台主机看库、取包变慢（读到以后再等一会儿），好让几个请求同时赶上同一次刷新；读到了就通知 read。
        服务在同一个进程里，换掉 bundles 用的连接池就行。"""
        real = bundles.platform

        class Slow:
            def __init__(self):
                self.pool = real()

            def __getattr__(self, name):
                return getattr(self.pool, name)

            async def fetch(self, *a, **k):
                rows = await self.pool.fetch(*a, **k)
                if read:
                    read.set()
                await asyncio.sleep(seconds)
                return rows

            async def fetchrow(self, *a, **k):
                row = await self.pool.fetchrow(*a, **k)
                await asyncio.sleep(seconds)
                return row

        return patch.object(bundles, "platform", Slow)

    def together(self, *calls):
        """同时发出去，按顺序拿回结果。"""
        with ThreadPoolExecutor(len(calls)) as pool:
            return list(pool.map(lambda f: f(), calls))

    # ---------- 打包和上传 ----------

    def test_pack_and_upload(self):
        v, data = self.build()
        _, again = self.build(v)
        self.assertEqual(data, again)                                                   # 同样的页面打出同样的包
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            names, raw = z.namelist(), z.read("bundle.json")
        m = json.loads(raw)
        self.assertEqual(names[0], "bundle.json")
        self.assertEqual(list(m), ["version", "minNative", "api", "server", "files"])
        self.assertEqual(raw, json.dumps(m, separators=(",", ":")).encode())           # 紧凑格式，签名签的就是这些字节
        self.assertEqual(m["files"], [{"path": f"assets/index-{v}.js", "sha256": sha(f"js {v}".encode()), "size": len(f"js {v}")},
                                      {"path": "index.html", "sha256": sha(f"page {v}".encode()), "size": len(f"page {v}")}])
        self.assertEqual(self.upload(data, note=" 第一版 "), {"version": v})
        got = self.boss.get("/vendor/bundles")
        row = {r["version"]: r for r in got["rows"]}[v]
        self.assertEqual((row["state"], row["signed"], row["server"], row["note"], row["created_by"], row["min_native"], row["api"], row["failures"], row["companies"]),
                         ("draft", False, "", "第一版", "老板", 1, API, 0, []))
        self.assertEqual(row["size"], sum(f["size"] for f in m["files"]))
        self.assertEqual((got["dist"], got["api"], got["min"]), ("1.0.0", API, ""))
        stored = plat("SELECT manifest, zip, created_by FROM bundle WHERE version = $1", v)[0]
        self.assertEqual((bytes(stored["manifest"]), bytes(stored["zip"]), stored["created_by"]), (raw, data, self.boss.account))
        self.refused(409, "已经上传过", self.upload, data)
        src = Path(self.box.name) / f"src-{v}"
        for name in (".DS_Store", "Bundle.json", "js"):                                 # 打包时就拦住不能发的文件：隐藏文件、和清单只差大小写、没有扩展名
            (src / name).write_bytes(b"x")
            with self.subTest(name), self.assertRaises(SystemExit):
                tool.pack(src, src.parent / "bad.zip", version=fresh(), min_native=1, api=API)
            (src / name).unlink()

    def test_bad_packages_are_refused(self):
        page = {"index.html": b"<p>hi</p>"}
        cases = [
            (422, "不能发", self.craft(page | {"../evil.js": b"x"})),                                       # 跑到包外面
            (422, "不在 bundle.json 的清单里", self.craft(page | {"../evil.js": b"x"}, page)),
            (422, "不能发", self.craft(page | {"run.exe": b"x"})),                                          # 不认识的类型
            (422, "不能发", self.craft(page | {".env.js": b"x"})),                                          # 隐藏文件
            (422, "不能发", self.craft(page | {"/abs.js": b"x"})),
            (422, "不能发", self.craft(page, page | {"bundle.json": b"{}"})),
            (422, "不能发", self.craft(page | {"Bundle.json": b"{}"})),                                    # 手机上会把清单盖掉
            (422, "不能发", self.craft(page | {"BUNDLE.SIG": b"x"})),
            (422, "不能发", self.craft(page | {"js": b"x"})),                                              # 没有扩展名，只是名字像
            (422, "不能发", self.craft(page | {"html": b"x"})),
            (422, "重名", self.craft(page | {"a.js": b"1", "A.js": b"2"})),                                  # 手机上不分大小写
            (422, "找不到", self.craft(page, page | {"a.js": b"x"})),                                       # 清单里有、包里没有
            (422, "不在 bundle.json 的清单里", self.craft(page | {"a.js": b"x"}, page)),                     # 包里多出来的
            (422, "记的不一样", self.craft({"index.html": b"<p>ho</p>"}, page)),                             # 摘要对不上
            (422, "没有 index.html", self.craft({"a.js": b"x"})),
            (422, "版本号", self.craft(page, version="1.2")),
            (422, "版本号", self.craft(page, version="１.２.３")),                                           # 全角数字也不行
            (422, "缺少内容", self.craft(page, minNative="1")),
            (413, "太大", self.craft(page, files=[{"path": "index.html", "sha256": sha(page["index.html"]), "size": 31 * 1024 * 1024}])),
            (413, "解开以后太大", self.craft({"index.html": bytes(33 * 1024 * 1024)}, page)),               # 压得很小、解开巨大，解到清单写的大小就停
            (422, "打不开", b"not a zip"),
            (413, "太大", bytes(31 * 1024 * 1024)),
        ]
        link = io.BytesIO()
        with zipfile.ZipFile(link, "w") as z:
            i = zipfile.ZipInfo("index.html")
            i.external_attr = 0o120777 << 16                                                # 符号链接
            z.writestr(i, "/etc/passwd")
        cases.append((422, "不是普通文件", link.getvalue()))
        nobody = io.BytesIO()
        with zipfile.ZipFile(nobody, "w") as z:
            z.writestr("index.html", "x")
        cases.append((422, "没有 bundle.json", nobody.getvalue()))
        fat = io.BytesIO()
        with zipfile.ZipFile(fat, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("bundle.json", b" " * (2 * 1024 * 1024))                         # 清单最多 1 MB
        cases.append((413, "bundle.json 解开以后太大", fat.getvalue()))
        for status, words, data in cases:
            with self.subTest(words):
                self.refused(status, words, self.upload, data)
        self.assertEqual(self.upload(self.craft(page))["version"][:2], "5.")             # 对的包照样收

    def test_zip_headers_may_lie(self):
        """压缩包头里写的大小是假的（写 10 字节，其实 40 MB）：一块一块地解，内存不会跟着涨，包也不收。"""
        real = 40 * 1024 * 1024 + 7
        index = b"A" * real

        def lying(files: dict) -> bytes:
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
                for name, body in files.items():
                    z.writestr(name, body)
            data = buf.getvalue()
            self.assertEqual(data.count(struct.pack("<I", real)), 2)                    # 文件头和目录里各写一次大小
            return data.replace(struct.pack("<I", real), struct.pack("<I", 10))

        manifest = json.dumps({"version": fresh(), "minNative": 1, "api": API, "server": "", "files": [{"path": "index.html", "sha256": sha(index[:10]), "size": 10}]})
        for name, data in (("清单", lying({"bundle.json": index})), ("页面文件", lying({"bundle.json": manifest, "index.html": index}))):
            with self.subTest(name):
                tracemalloc.start()
                try:
                    with self.assertRaises(bundles.Stop):
                        bundles.inspect(data)
                    peak = tracemalloc.get_traced_memory()[1]
                finally:
                    tracemalloc.stop()
                self.assertLess(peak, 4 * 1024 * 1024)
                with self.assertRaises(Fail) as e:
                    self.upload(data)
                self.assertIn(e.exception.status, (413, 422))

    def test_signature_required_when_keys_set(self):
        keys = Path(self.box.name) / "keys"
        keys.mkdir()
        for n in ("good", "backup", "evil"):
            subprocess.run(["openssl", "ecparam", "-name", "prime256v1", "-genkey", "-noout", "-out", keys / f"{n}.key"], check=True)
            subprocess.run(["openssl", "ec", "-in", keys / f"{n}.key", "-pubout", "-out", keys / f"{n}.pub"], check=True, capture_output=True)
        (keys / "pub.pem").write_text((keys / "good.pub").read_text() + (keys / "backup.pub").read_text())     # 启用的和备用的
        low, high = fresh(), fresh()
        self.upload(self.build(high)[1])                                                # 没配公钥时，测试服务器收不签名的
        s = Shop()
        try:
            config.BUNDLE_KEYS = str(keys / "pub.pem")
            self.refused(422, "没有签名", self.upload, self.build()[1])
            self.refused(422, "签名对不上", self.upload, self.build(key=keys / "evil.key")[1])
            _, signed = self.build(key=keys / "good.key")
            with zipfile.ZipFile(io.BytesIO(signed)) as z:
                parts = {i.filename: z.read(i) for i in z.infolist()}
            changed = io.BytesIO()
            with zipfile.ZipFile(changed, "w") as z:                                    # 签完以后改了清单
                for name, body in parts.items():
                    z.writestr(name, body.replace(b'"minNative":1', b'"minNative":0') if name == "bundle.json" else body)
            self.refused(422, "签名对不上", self.upload, changed.getvalue())
            self.upload(signed)
            _, backup = self.build(low, key=keys / "backup.key")
            self.upload(backup)                                                        # 备用的那把也认
            self.assertTrue(self.listing()[low]["signed"])
            self.ship(low, "live")
            self.ship(high, "live")
            r = app(token_of(s)).get("/products")
            self.assertEqual(r.headers["x-erp-bundle"], low)                             # 没签名的那版配了公钥以后不再发
            self.assertEqual(httpx.get(f"{URL}/b/{high}/index.html").status_code, 404)
            sig = httpx.get(f"{URL}/b/{low}/bundle.sig")
            self.assertEqual(sig.status_code, 200)
            # 复核实际上传的文件。另签一次，即使清单相同，签名长度也可能不同。
            with zipfile.ZipFile(io.BytesIO(backup)) as z:
                self.assertEqual(sig.content, z.read("bundle.sig"))
        finally:
            config.BUNDLE_KEYS = ""
        try:
            config.HTTPS = True
            self.boss.http.cookies.set("__Host-erp_ops", self.boss.http.cookies.get("erp_ops"))
            self.refused(409, "ERP_BUNDLE_KEYS", self.upload, self.build()[1])           # 正式环境不配公钥不让传
        finally:
            self.boss.http.cookies.delete("__Host-erp_ops")
            config.HTTPS = False

    def test_server_and_api_must_fit(self):
        self.refused(422, "测试服务器", self.upload, self.build(server="https://erp.example.com")[1])
        try:
            config.PUBLIC_URL = "https://erp.example.com"
            self.refused(422, "https://erp.example.com", self.upload, self.build()[1])
            v = self.upload(self.build(server="https://erp.example.com")[1])["version"]
            self.assertEqual(self.listing()[v]["server"], "https://erp.example.com")
        finally:
            config.PUBLIC_URL = ""
        self.refused(422, "接口", self.upload, self.build(api=API + 1)[1])

    def test_only_vendor(self):
        s = Shop()
        ops_s = OpsClient()
        ops_s.http.cookies.update(s.http.cookies)
        _, data = self.build()
        self.refused(404, "不存在", s.get, "/vendor/bundles")
        self.refused(401, "运营后台", ops_s.get, "/vendor/bundles")
        self.refused(401, "运营后台", self.upload, data, ops_s)
        self.refused(401, "运营后台", ops_s.put, "/vendor/bundles/5.0.0", {"state": "live"})
        self.assertEqual(httpx.get(f"http://127.0.0.1:{OPS_PORT}/api/vendor/bundles").status_code, 401)
        ops_s.http.close()

    # ---------- 发给谁 ----------

    def test_states_pick_and_headers(self):
        a, b = Shop(), Shop()
        live, newshell, pilot, future = fresh(), fresh(), fresh(), fresh()
        self.upload(self.build(live)[1])
        self.upload(self.build(newshell, min_native=2)[1])
        self.upload(self.build(pilot)[1])
        try:
            bundles.API = API + 1                                                       # 当时服务器的接口级别更高
            self.upload(self.build(future, api=API + 1)[1])
        finally:
            bundles.API = API
        self.refused(422, "至少一家", self.ship, pilot, "pilot")
        self.refused(422, "没有编号是 999999999", self.ship, pilot, "pilot", [999999999])
        self.refused(404, "找不到", self.ship, "9.9.9", "live")
        self.refused(422, "状态", self.ship, pilot, "public")
        for v, state, who in ((live, "live", []), (newshell, "live", []), (pilot, "pilot", [a.id]), (future, "live", [])):
            self.ship(v, state, who)
        log = plat("SELECT state, companies, account FROM bundle_log WHERE version = $1 ORDER BY id", pilot)
        self.assertEqual([(r["state"], r["companies"], r["account"]) for r in log], [("pilot", [a.id], self.boss.account)])
        self.assertEqual(self.listing()[pilot]["companies"], [a.id])
        ta, tb = token_of(a), token_of(b)

        def target(token, native="1", path="/products"):
            r = app(token, native=native).get(path)
            self.assertEqual(r.status_code, 200, r.text)
            return r.headers["x-erp-bundle"]

        self.assertEqual(target(ta), pilot)                         # 试点企业拿试点版
        self.assertEqual(target(tb), live)                          # 别家拿全部发布的；外壳要 2 级的那版轮不到
        self.assertEqual(target(tb, "2"), newshell)
        self.assertEqual(target(ta, "2"), pilot)
        self.assertEqual(target(ta, None), "")                      # 老 App 不说外壳级别，什么也不发
        self.assertNotIn("x-erp-bundle", app(ta).get("/open").headers)                       # 不用登录的接口不知道是哪家，不说
        web = lambda who, path="/products": who.http.get(path, headers={"X-ERP-Version": "1.0.0"}).headers["x-erp-bundle"]
        self.assertEqual((web(a), web(b)), (pilot, newshell))                                 # 网页没有外壳的限制
        self.assertEqual((bundles.pick(a.id, 1), bundles.pick(None, None), bundles.pick(b.id, 0)), (pilot, newshell, None))
        self.assertNotIn(future, (bundles.pick(a.id, 9), bundles.pick(None, None)))         # 要的接口比服务器高
        self.assertNotIn("x-erp-bundle", a.http.get("/products").headers)                     # 不带版本号的不管
        for state in ("live", "withdrawn", "draft", "pilot"):                                 # 哪个状态都能改成别的
            self.ship(pilot, state, [b.id])
        self.assertEqual(len(plat("SELECT 1 FROM bundle_log WHERE version = $1", pilot)), 5)
        self.assertEqual((target(ta), target(tb)), (live, pilot))

    def test_only_pilot_looks_at_companies(self):
        """撤回、全部发布、退回草稿不看企业编号，填错了也不挡着撤回；试点时填的名单留着。"""
        a = Shop()
        v = self.upload(self.build()[1])["version"]
        self.ship(v, "pilot", [a.id])
        for state in ("withdrawn", "live", "draft"):
            self.ship(v, state, [999999999, -1, 0])
            self.assertEqual((self.listing()[v]["state"], self.listing()[v]["companies"]), (state, [a.id]))
        log = plat("SELECT state, companies FROM bundle_log WHERE version = $1 ORDER BY id", v)
        self.assertEqual([(r["state"], r["companies"]) for r in log], [("pilot", [a.id]), ("withdrawn", [a.id]), ("live", [a.id]), ("draft", [a.id])])
        self.refused(422, "没有编号是 999999999", self.ship, v, "pilot", [999999999])

    def test_bundle_header_only_after_login_check(self):
        """登录、加入、选企业的答复就按这家给；没核对登录的（不用登录的接口、地址不存在、登录失败）不说该用哪一版。"""
        a, b = Shop(), Shop()
        live, pilot = fresh(), fresh()
        for v in (live, pilot):
            self.upload(self.build(v)[1])
        self.ship(live, "live")
        self.ship(pilot, "pilot", [b.id])
        h = {"X-ERP-App": "ios", "X-ERP-Version": "1.0.0", "X-ERP-Native": "1"}
        login = lambda phone, password="test1234": httpx.post(f"{URL}/api/login", json={"phone": phone, "password": password}, headers=h)
        self.assertEqual(login(b.phone).headers["x-erp-bundle"], pilot)
        for r in (login(b.phone, "wrong-pass"), httpx.get(f"{URL}/api/open", headers=h), httpx.get(f"{URL}/api/nope", headers=h), httpx.get(f"{URL}/api/me", headers=h)):
            with self.subTest(r.request.url.path):
                self.assertNotIn("x-erp-bundle", r.headers)
        w = a.staff("sales")                                                            # 一个人在两家
        code = b.post("/members", {"phone": w.phone, "name": "兼职", "role": "keeper"})["code"]
        web = {"X-ERP-Version": "1.0.0"}
        r = w.http.post("/join", json={"company": b.id, "code": code, "password": "onlyme123"}, headers=web)
        self.assertEqual((r.status_code, r.headers["x-erp-bundle"]), (200, pilot))     # 加入的是试点企业，答复里就是试点版
        c = Client()
        self.assertEqual(c.http.post("/login", json={"phone": w.phone, "password": "onlyme123"}, headers=web).headers["x-erp-bundle"], live)    # 还没选企业
        for company, v in ((b.id, pilot), (a.id, live)):
            self.assertEqual(c.http.post("/choose", json={"company": company}, headers=web).headers["x-erp-bundle"], v)

    def test_withdrawn_version_reloads(self):
        s = Shop()
        old, new = fresh(), fresh()
        for v in (old, new):
            self.upload(self.build(v)[1])
            self.ship(v, "live")
        phone = app(token_of(s), version=new, platform="android")
        r = phone.get("/products")
        self.assertEqual((r.status_code, r.headers["x-erp-bundle"]), (200, new))
        self.ship(new, "withdrawn")
        r = phone.get("/products", headers={"Origin": "capacitor://localhost"})
        self.assertEqual((r.status_code, r.json()["code"], r.headers["x-erp-bundle"]), (426, "reload", old))
        self.assertEqual((r.headers["x-content-type-options"], r.headers["cache-control"], r.headers["access-control-allow-origin"]), ("nosniff", "no-store", "capacitor://localhost"))   # 426 也带安全头
        self.assertEqual(s.http.get("/products", headers={"X-ERP-Version": new}).status_code, 426)      # 网页也一样
        self.assertEqual(phone.get("/app/check", params={"version": new}).json(), {"allowed": False})   # 换版本用的接口不拦
        self.assertEqual(phone.get("/app/check", params={"version": old}).json(), {"allowed": True})
        self.assertEqual(httpx.get(f"{URL}/api/app/check", params={"version": "9.9.9"}).json(), {"allowed": True})
        self.assertEqual(phone.post("/app/report", json={"version": new, "reason": "rolled back"}).json(), {"ok": True})
        self.assertEqual(self.failures(new), 1)
        old_phone = app(token_of(s), version=old)
        try:
            config.MIN_APP_VERSION = "99.0.0"
            r = old_phone.get("/products")
            self.assertEqual((r.status_code, r.json()["code"], r.headers["x-erp-bundle"]), (426, "upgrade", old))
            self.assertEqual((r.headers["x-frame-options"], r.headers["cache-control"]), ("DENY", "no-store"))
        finally:
            config.MIN_APP_VERSION = ""
        self.ship(new, "draft")                                     # 退回草稿就不再拦
        self.assertEqual(phone.get("/products").status_code, 200)

    def test_refresh_never_uses_old_state(self):
        """该看库的时候，同时来的请求都等这一次看完，不拿旧的或空的凑合：刚撤回、刚启动时都拦得住。正在解的包，要文件的等它解完。"""
        old, new = fresh(), fresh()
        for v in (old, new):
            self.upload(self.build(v)[1])
            self.ship(v, "live")
        api = lambda: httpx.get(f"{URL}/api/open", headers={"X-ERP-Version": new}).status_code
        index = lambda: (lambda r: (r.status_code, r.text))(httpx.get(f"{URL}/b/{old}/index.html"))
        self.assertEqual(api(), 200)
        with self.slow_db():
            self.ship(new, "withdrawn")
            self.assertEqual(self.together(*[api] * 8), [426] * 8)
        bundles._rows, bundles._served = {}, []                                         # 像刚启动的进程：什么都没看过，本机也没解开过
        bundles._ready.clear()
        shutil.rmtree(config.BUNDLE_DIR / old)
        bundles.expire()
        with self.slow_db():
            got = self.together(*[api] * 4, *[index] * 4)
        self.assertEqual(got, [426] * 4 + [(200, f"page {old}")] * 4)

    def test_change_during_refresh_is_not_missed(self):
        """看库的中途厂商又改了：这一次读到的是改之前的，不算看过，下一个请求马上重新看，不等 10 秒。"""
        v = fresh()
        self.upload(self.build(v)[1])
        self.ship(v, "live")
        api = lambda: httpx.get(f"{URL}/api/open", headers={"X-ERP-Version": v}).status_code
        bundles.expire()
        read = threading.Event()
        with self.slow_db(1, read), ThreadPoolExecutor(1) as pool:
            first = pool.submit(api)
            self.assertTrue(read.wait(10))
            self.ship(v, "withdrawn")
            self.assertEqual(first.result(), 200)                                       # 已经读到的照旧答完
        self.assertEqual(api(), 426)

    def test_withdraw_does_not_wait_for_its_unpack(self):
        """刚发布、包还没解完就撤回：撤回后的请求马上回 426，不等这个用不着的包解完。"""
        v = fresh()
        self.upload(self.build(v)[1])
        gate, real = threading.Event(), bundles._unpack

        async def slow(version):
            while not gate.is_set():
                await asyncio.sleep(0.02)
            await real(version)

        api = lambda: httpx.get(f"{URL}/api/open", headers={"X-ERP-Version": v}, timeout=30).status_code
        with patch.object(bundles, "_unpack", slow), ThreadPoolExecutor(2) as pool:
            try:
                self.ship(v, "live")
                first = pool.submit(api)                                                # 看库的这个请求等包解完
                for _ in range(200):
                    if v in bundles._jobs:
                        break
                    time.sleep(0.02)
                self.assertIn(v, bundles._jobs)
                self.ship(v, "withdrawn")
                self.assertEqual(pool.submit(api).result(timeout=5), 426)               # 包还卡着，撤回照样马上拦
            finally:
                gate.set()
            self.assertEqual(first.result(timeout=10), 426)                             # 等包的那个也答完了，答的时候已经撤回

    def test_files_after_another_host_publishes(self):
        """别的主机撤回后又发布，这台还没到 10 秒不会自己去看：要文件时找不到就提前看一次库，不用等 10 秒。"""
        v, data = self.build()
        self.upload(data)
        self.ship(v, "withdrawn")
        get = lambda: httpx.get(f"{URL}/b/{v}/index.html").status_code
        self.assertEqual(get(), 404)
        plat("UPDATE bundle SET state = 'live' WHERE version = $1", v)                 # 别的主机改的，这台没收到 expire()
        bundles._at = time.monotonic() - 3                                              # 离上次看库 3 秒：不到 10 秒，过了 2 秒
        self.assertEqual(get(), 200)

    def test_report_counts_only_with_login(self):
        s = Shop()
        v = self.upload(self.build()[1])["version"]
        body = {"version": v, "reason": "rolled back"}
        self.assertEqual(httpx.post(f"{URL}/api/app/report", json=body | {"reason": "长" * 300}).json(), {"ok": True})     # 原因太长也照收，记日志时截短
        self.assertEqual(httpx.post(f"{URL}/api/app/report", json=body, headers={"Authorization": "Bearer nope"}).status_code, 200)   # 从不说要登录
        self.assertEqual(httpx.post(f"{URL}/api/app/report", json=body, headers=cookie(s)).status_code, 200)                          # 网页没带自定义请求头
        self.assertEqual(self.failures(v), 0)
        app(token_of(s)).post("/app/report", json=body)
        s.post("/app/report", body)
        self.assertEqual(self.failures(v), 2)
        self.assertEqual(self.listing()[v]["failures"], 2)

    # ---------- 文件 ----------

    def test_files_for_apps(self):
        s = Shop()
        v, data = self.build()
        self.upload(data)
        get = lambda p: httpx.get(f"{URL}/b/{v}/{p}")
        self.assertEqual(get("index.html").status_code, 404)                            # 草稿谁也拿不到
        stale = config.BUNDLE_DIR / v                                                   # 本机留着一份对不上的旧目录
        stale.mkdir(parents=True)
        (stale / "index.html").write_text("stale")
        (stale / "bundle.json").write_text("{}")
        self.ship(v, "pilot", [s.id])
        r = get("index.html")
        self.assertEqual((r.status_code, r.text, r.headers["cache-control"]), (200, f"page {v}", "public, max-age=31536000, immutable"))
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            self.assertEqual(get("bundle.json").content, z.read("bundle.json"))
        self.assertEqual(get(f"assets/index-{v}.js").text, f"js {v}")
        self.assertEqual(get("bundle.sig").status_code, 404)                            # 没签名
        self.assertEqual(get("nope.js").status_code, 404)
        conn = http.client.HTTPConnection("127.0.0.1", PORT)                           # 原样发出 ..，不让客户端先替我们规整
        conn.request("GET", f"/b/{v}/../../web/index.html")
        self.assertEqual(conn.getresponse().status, 404)
        conn.close()
        self.ship(v, "withdrawn")
        self.assertEqual(get("index.html").status_code, 404)
        self.ship(v, "live")
        self.assertEqual(get("index.html").status_code, 200)

    def test_web_page_follows_company(self):
        a, b = Shop(), Shop()
        live, pilot = fresh(), fresh()
        for v in (live, pilot):
            self.upload(self.build(v)[1])
        page = lambda who=None, path="": httpx.get(f"{URL}/{path}", headers=cookie(who))
        r = page(a)
        self.assertEqual((r.text, r.headers["etag"]), ("dist page", '"1.0.0"'))        # 还没发，用服务器自带的
        self.assertEqual(a.http.get("/me", headers={"X-ERP-Version": "1.0.0"}).headers["x-erp-bundle"], "1.0.0")
        self.ship(live, "live")
        self.ship(pilot, "pilot", [a.id])
        r = page(a)
        self.assertEqual((r.status_code, r.text, r.headers["cache-control"], "Cookie" in r.headers["vary"], r.headers["etag"]), (200, f"page {pilot}", "private, no-cache", True, f'"{pilot}"'))
        self.assertEqual((page(b).text, page().text, page(a, "doc/12").text), (f"page {live}", f"page {live}", f"page {pilot}"))
        for who, v in ((a, pilot), (b, live), (None, live)):                            # /index.html 和 / 一样按企业给，不给服务器自带的那份；换个写法也一样
            for path in ("index.html", "Index.html", "INDEX.HTML", "%2e/index.html"):
                r = page(who, path)
                self.assertEqual((r.text, r.headers["cache-control"], "Cookie" in r.headers["vary"], r.headers["etag"]), (f"page {v}", "private, no-cache", True, f'"{v}"'), path)
        r = page(path=f"assets/index-{pilot}.js")                                       # 试点版的文件谁都拿得到，首页才分企业
        self.assertEqual((r.status_code, r.text, r.headers["cache-control"]), (200, f"js {pilot}", "public, max-age=31536000, immutable"))
        self.assertEqual(page(path="assets/dist-a.js").text, "dist js")
        self.assertEqual(page(path="assets/nope.js").status_code, 404)                 # 不给首页冒充
        r = page(path="icon.svg")
        self.assertEqual((r.status_code, r.headers["cache-control"]), (200, "no-cache"))
        self.ship(live, "draft")
        self.ship(pilot, "withdrawn")
        self.assertEqual((page(a).text, page(a).headers["etag"]), ("dist page", '"1.0.0"'))
        self.assertEqual((page(a, "index.html").text, page(a, "index.html").headers["etag"]), ("dist page", '"1.0.0"'))
        self.assertEqual(page(path=f"assets/index-{pilot}.js").status_code, 404)

    def test_session_remembers_client(self):
        s = Shop()
        token = token_of(s)
        client = lambda t: plat("SELECT client FROM session WHERE token = $1", hashlib.sha256(t.encode()).digest())[0]["client"]
        app(token, version="2.0.0", native="1").get("/me")
        self.assertEqual(client(token), "ios 2.0.0 1")
        web = s.http.cookies["erp_session"]
        s.get("/me")
        self.assertEqual(client(web), "")                                               # 不带版本号不记
        s.http.get("/me", headers={"X-ERP-Version": "2.0.0"})
        self.assertEqual(client(web), "web 2.0.0 0")
        usage = {(u["platform"], u["version"]): u["count"] for u in self.boss.get("/vendor/bundles")["usage"]}
        self.assertGreaterEqual(usage[("ios", "2.0.0")], 1)
        self.assertGreaterEqual(usage[("web", "2.0.0")], 1)

    def test_apps_may_send_new_headers(self):
        ask = httpx.options(f"{URL}/api/products", headers={"Origin": "capacitor://localhost", "Access-Control-Request-Method": "GET",
                                                            "Access-Control-Request-Headers": "authorization,x-erp-app,x-erp-version,x-erp-native"})
        self.assertEqual(ask.status_code, 200)
        r = httpx.get(f"{URL}/api/open", headers={"Origin": "capacitor://localhost", "X-ERP-Version": "1.0.0", "X-ERP-App": "ios", "X-ERP-Native": "1"})
        self.assertIn("x-erp-bundle", r.headers["access-control-expose-headers"].lower())

    # ---------- 几处要对得上的地方 ----------

    def test_tool_and_server_share_rules(self):
        for name in ("VERSION", "PATH", "EXTS", "MAX_FILES", "MAX_BYTES", "EXTRA"):
            ours, theirs = getattr(bundles, name), getattr(tool, name)
            self.assertEqual(getattr(ours, "pattern", ours), getattr(theirs, "pattern", theirs), name)
        paths = ["index.html", "assets/a.js", "a.b/c.css", "sub/bundle.json", "x" * 197 + ".js", "x" * 198 + ".js", "js", "html", "assets/js", "a.js/js",
                 "bundle.json", "Bundle.json", "BUNDLE.SIG", ".env.js", "a/../b.js", "a.JS", "a.exe", "a."]
        self.assertEqual([p for p in paths if bundles.allowed(p)], ["index.html", "assets/a.js", "a.b/c.css", "sub/bundle.json", "x" * 197 + ".js"])
        self.assertEqual([p for p in paths if tool.allowed(p)], [p for p in paths if bundles.allowed(p)])

    def test_native_levels_agree(self):
        """iOS 和安卓的外壳级别要一样，而且不低于页面要求的。"""
        swift = ROOT / "apps/mobile/ios/App/App/Updater.swift"
        java = ROOT / "apps/mobile/android/app/src/main/java/com/erp2/app/UpdaterPlugin.java"
        pkg = json.loads((ROOT / "apps/web/package.json").read_text())
        if not (swift.is_file() and java.is_file() and "minNative" in pkg):
            self.skipTest("Updater.swift、UpdaterPlugin.java 或 package.json 的 minNative 还没有")
        ios = re.search(r"(?:let|var)\s+native\b[^=\n]*=\s*(\d+)", swift.read_text(), re.I)
        android = re.search(r"\bNATIVE\s*=\s*(\d+)", java.read_text())
        self.assertTrue(ios and android, "找不到外壳级别的常量")
        self.assertEqual(int(ios[1]), int(android[1]))
        self.assertGreaterEqual(int(ios[1]), pkg["minNative"])


if __name__ == "__main__":
    unittest.main()
