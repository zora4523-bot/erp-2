"""远程下发的页面版本。厂商后台上传的包存在平台库，每台主机解到本机再发；该发哪一版跟着接口回复的 X-ERP-Bundle 走。

库里的状态每台主机最多 10 秒看一次，撤回最晚 10 秒生效。打包工具 tools/bundle.py 里有同样的检查规则，改一边要改另一边。
"""
import asyncio
import base64
import binascii
import hashlib
import io
import json
import logging
import os
import re
import secrets
import shutil
import stat
import subprocess
import tempfile
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from . import API, config
from .auth import current
from .db import Reply, platform, pools
from .rules import Stop

log = logging.getLogger("erp")
router = APIRouter(prefix="/api/app")

VERSION = re.compile(r"[0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4}")
PATH = re.compile(r"(?:[A-Za-z0-9_-][A-Za-z0-9._-]*/)*[A-Za-z0-9_-][A-Za-z0-9._-]*")      # 每段不以点开头，就不会有 .. 和隐藏文件
SHA = re.compile(r"[0-9a-f]{64}")
EXTS = {"html", "js", "css", "json", "svg", "png", "jpg", "jpeg", "webp", "ico", "woff2", "txt", "webmanifest", "map"}
MAX_FILES = 300
MAX_BYTES = 30 * 1024 * 1024
EXTRA = {"bundle.json", "bundle.sig"}       # 包里除了页面文件只许有这两个
EXTRA_MAX = 1024 * 1024                     # 这两个各自最多 1 MB
SERVED = ("pilot", "live")


def key(version: str) -> tuple[int, ...]:
    """版本号按段比大小，只用在检查过格式的版本号上。"""
    return tuple(int(x) for x in version.split("."))


def allowed(p: str) -> bool:
    """页面文件的路径能不能发。最后一段要有扩展名（叫 js 的文件 iOS 不收）；
    不能叫 bundle.json、bundle.sig，大小写不同也不行：手机和 Mac 的文件名不分大小写，Bundle.json 会把清单盖掉。"""
    name = p.rsplit("/", 1)[-1]
    return len(p) <= 200 and PATH.fullmatch(p) is not None and "." in name and name.rsplit(".", 1)[1] in EXTS and p.lower() not in EXTRA


# ---------- 检查包 ----------

def manifest_of(raw: bytes) -> dict:
    """检查 bundle.json。App 下载时也照这些规则再查一遍。"""
    try:
        m = json.loads(raw)
    except ValueError:
        raise Stop(422, "bundle.json 不是合法的 JSON，请用 make bundle 重新打包") from None
    if not isinstance(m, dict) or not isinstance(m.get("version"), str) or not VERSION.fullmatch(m["version"]):
        raise Stop(422, "bundle.json 里的版本号不对，要写成 1.2.3 这样")
    if any(type(m.get(k)) is not int or m[k] < 0 for k in ("minNative", "api")) or not isinstance(m.get("server"), str) or not isinstance(m.get("files"), list):
        raise Stop(422, "bundle.json 缺少内容，请用 make bundle 重新打包")
    if len(m["files"]) > MAX_FILES:
        raise Stop(413, f"页面包里的文件太多了，最多 {MAX_FILES} 个")
    paths, lower, total = set(), set(), 0
    for f in m["files"]:
        p = f.get("path") if isinstance(f, dict) else None
        if not isinstance(p, str) or not allowed(p):
            raise Stop(422, f"页面包里有不能发的文件：{str(p)[:80]}")
        if p.lower() in lower:          # 手机和 Mac 的文件名不分大小写，会互相覆盖
            raise Stop(422, f"页面包里有重名的文件：{p}")
        if not isinstance(f.get("sha256"), str) or not SHA.fullmatch(f["sha256"]) or type(f.get("size")) is not int or f["size"] < 0:
            raise Stop(422, f"bundle.json 里 {p} 的大小或摘要写得不对")
        paths.add(p)
        lower.add(p.lower())
        total += f["size"]
    if total > MAX_BYTES:
        raise Stop(413, "页面包太大了，最多 30 MB")
    if "index.html" not in paths:
        raise Stop(422, "页面包里没有 index.html")
    return m


def inspect(data: bytes) -> tuple[bytes, str, dict, dict[str, bytes]]:
    """检查整个压缩包：每个文件都在清单里，大小和摘要都对得上，清单里的也一个不少。返回清单、签名和每个文件的内容。
    压缩包头里写的大小可以是假的，不能信：每个文件一块一块地解，解到清单里写的大小（清单和签名各 1 MB）还没完、或者加起来超了，马上停。"""
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
        infos = z.infolist()
        by = {i.filename: i for i in infos}
        if len(infos) > MAX_FILES + len(EXTRA):
            raise Stop(413, f"页面包里的文件太多了，最多 {MAX_FILES} 个")
        if len(by) < len(infos):
            raise Stop(422, "页面包里有重名的文件")
        for i in infos:
            if i.is_dir() or stat.S_ISLNK(i.external_attr >> 16):
                raise Stop(422, f"页面包里的 {i.filename[:80]} 不是普通文件")
        if "bundle.json" not in by:
            raise Stop(422, "页面包里没有 bundle.json，请用 make bundle 打包")
        total = 0

        def read(name: str, limit: int) -> bytes:
            nonlocal total
            out = bytearray()
            with z.open(by[name]) as f:
                while chunk := f.read(64 * 1024):
                    out += chunk
                    total += len(chunk)
                    if total > MAX_BYTES + 2 * EXTRA_MAX:
                        raise Stop(413, "页面包解开以后太大了，最多 30 MB")
                    if len(out) > limit:
                        raise Stop(413, f"页面包里的 {name[:80]} 解开以后太大了，最多 {limit} 字节")
            return bytes(out)

        raw = read("bundle.json", EXTRA_MAX)
        m = manifest_of(raw)
        sig = read("bundle.sig", EXTRA_MAX).decode("ascii").strip() if "bundle.sig" in by else ""
        listed, bodies = {f["path"]: f for f in m["files"]}, {}
        for name in by:
            if name in EXTRA:
                continue
            f = listed.get(name)
            if f is None:
                raise Stop(422, f"页面包里的 {name[:80]} 不在 bundle.json 的清单里")
            body = read(name, f["size"])
            if len(body) != f["size"] or hashlib.sha256(body).hexdigest() != f["sha256"]:
                raise Stop(422, f"页面包里的 {name} 和 bundle.json 记的不一样，可能被改过")
            bodies[name] = body
        if lost := sorted(set(listed) - set(by)):
            raise Stop(422, f"bundle.json 里的 {lost[0]} 在包里找不到")
        return raw, sig, m, bodies
    except Stop:
        raise
    except Exception:           # 压缩包本身坏了、加了密码、用了不认识的压缩方式
        raise Stop(422, "页面包打不开，可能坏了，请重新打包") from None


def signed(raw: bytes, sig: str) -> bool:
    """用 openssl 验签，公钥文件里有几把就试几把，有一把对得上就行。"""
    try:
        keys = re.findall(r"-----BEGIN PUBLIC KEY-----.+?-----END PUBLIC KEY-----", Path(config.BUNDLE_KEYS).read_text(), re.S)
    except (OSError, UnicodeDecodeError):
        raise Stop(503, "读不了页面签名公钥文件 ERP_BUNDLE_KEYS") from None
    if not keys:
        raise Stop(503, "页面签名公钥文件 ERP_BUNDLE_KEYS 里没有公钥")
    try:
        der = base64.b64decode(sig, validate=True)
    except (binascii.Error, ValueError):
        return False
    with tempfile.TemporaryDirectory(prefix="erp-sig-") as d:
        (Path(d) / "m").write_bytes(raw)
        (Path(d) / "s").write_bytes(der)
        for n, k in enumerate(keys):
            (Path(d) / f"{n}.pem").write_text(k + "\n")
            try:
                r = subprocess.run(["openssl", "dgst", "-sha256", "-verify", f"{d}/{n}.pem", "-signature", f"{d}/s", f"{d}/m"], capture_output=True, timeout=20)
            except FileNotFoundError:
                raise Stop(503, "服务器上没有 openssl 命令，验不了页面签名，请先装上") from None
            except subprocess.TimeoutExpired:
                continue
            if r.returncode == 0:
                return True
    return False


async def accept(data: bytes) -> tuple[bytes, str, dict]:
    """厂商上传的包：格式、服务器地址、接口级别、签名都要对。"""
    if not config.BUNDLE_KEYS and config.HTTPS:
        raise Stop(409, "正式环境要先配置页面签名公钥 ERP_BUNDLE_KEYS")
    raw, sig, m, _ = await asyncio.to_thread(inspect, data)
    if m["server"] != config.PUBLIC_URL:
        raise Stop(422, f"这个包是给 {m['server'] or '测试服务器'} 打的，这台服务器是 {config.PUBLIC_URL or '测试服务器（没设 ERP_PUBLIC_URL）'}，请用对的 SERVER 重新打包")
    if m["api"] > API:
        raise Stop(422, f"这一版页面要第 {m['api']} 级接口，这台服务器只到第 {API} 级，请先升级服务器")
    if config.BUNDLE_KEYS:
        if not sig:
            raise Stop(422, "页面包没有签名，请先用 tools/bundle.py sign 签名")
        if not await asyncio.to_thread(signed, raw, sig):
            raise Stop(422, "签名对不上：不是用我们的私钥签的，或者签完以后包被改过")
    return raw, sig, m


# ---------- 本机缓存 ----------

@dataclass(frozen=True)
class Row:
    version: str
    min_native: int
    api: int
    state: str
    companies: frozenset


_rows: dict[str, Row] = {}      # 草稿以外的全部版本，撤回的也在，用来拦住还在用它的页面
_served: list[Row] = []         # 试点和全部发布、已经解开验过的，新的在前
_ready: set[str] = set()
_bad: set[str] = set()          # 验不过的，这个进程里不再试，免得每 10 秒刷一遍日志。改了公钥配置要重启
_jobs: dict[str, asyncio.Task] = {}     # 正在解的版本，一版只解一次
_at = -1e9                      # 上次看完库的时间
_changes = 0                    # expire() 调过几次
_lock = asyncio.Lock()
_dist: str | None = None


def expire():
    """厂商刚改过状态，这台主机马上重新看。"""
    global _at, _changes
    _at, _changes = -1e9, _changes + 1


def _due(force: bool) -> bool:
    return time.monotonic() - _at >= (2 if force else 10) and "platform" in pools


async def refresh(force: bool = False):
    """最多 10 秒看一次库；找不到文件时可以提前看，但 2 秒内只看一次。
    到时候了就排队等这一次看完，不拿旧的或空的凑合：刚启动、刚撤回时凑合，就会放过该拦的页面。
    看完马上换上，撤回的马上不发；新版本的包换上以后再解，解包时别人不用等，只有看库的这个请求等它解完。库连不上就先用旧的。"""
    global _at, _rows
    if not _due(force):
        return
    async with _lock:
        if not _due(force):         # 排队时前面的人刚看过
            return
        n = _changes
        try:
            rows = await platform().fetch("SELECT version, min_native, api, state, companies FROM bundle WHERE state <> 'draft'")
        except Exception as e:
            log.warning("读不了页面版本，先用上次的 %s", type(e).__name__)
            _at = time.monotonic()  # 隔一会儿再试，免得库不通时每个请求都排队等它出错
            return
        _rows = {r["version"]: Row(r["version"], r["min_native"], r["api"], r["state"], frozenset(r["companies"])) for r in rows}
        _sort()
        if n == _changes:           # 看的中途厂商又改了，读到的可能是改之前的，下一个请求再看
            _at = time.monotonic()
        for r in _rows.values():
            if r.state in SERVED and r.version not in _ready and r.version not in _bad and r.version not in _jobs:
                _jobs[r.version] = asyncio.create_task(_prepare(r.version))
        jobs = _serving()
    await _wait(jobs)


def _serving() -> list[asyncio.Task]:
    """正在解、而且还要发的版本。解到一半被撤回的不用等，撤回的 426 马上回。"""
    return [j for v, j in _jobs.items() if (r := _rows.get(v)) and r.state in SERVED]


async def _prepare(version: str):
    try:
        await _unpack(version)
        _ready.add(version)
    except Stop as e:
        _bad.add(version)
        log.error("页面版本 %s 没有通过检查，不会发出去：%s", version, e.message)
    except Exception as e:          # 库或磁盘一时出错，下一轮再试
        log.warning("页面版本 %s 这次没解开，稍后再试：%r", version, e)
    finally:
        _jobs.pop(version, None)
        _sort()


async def _wait(jobs):
    """等解包。不直接 await：这个请求断了，包照样解完。"""
    if jobs:
        await asyncio.wait(jobs)


def _sort():
    global _served
    _served = sorted((r for r in _rows.values() if r.state in SERVED and r.version in _ready), key=lambda r: key(r.version), reverse=True)


async def _unpack(version: str):
    """本机已经有同一份就直接用；没有就从库里取压缩包，再查一遍，解到临时目录，整个换过去。别的进程同时在解也不要紧。"""
    r = await platform().fetchrow("SELECT manifest, signature FROM bundle WHERE version = $1", version)
    manifest, sig = bytes(r["manifest"]), r["signature"]
    if config.BUNDLE_KEYS and not await asyncio.to_thread(signed, manifest, sig):
        raise Stop(422, "签名对不上")
    folder = config.BUNDLE_DIR / version

    def same() -> bool:
        return (folder / "index.html").is_file() and (folder / "bundle.json").is_file() and (folder / "bundle.json").read_bytes() == manifest

    if await asyncio.to_thread(same):
        return
    data = await platform().fetchval("SELECT zip FROM bundle WHERE version = $1", version)

    def write():
        raw, _, m, bodies = inspect(data)
        if raw != manifest:
            raise Stop(422, "压缩包里的 bundle.json 和库里存的不一样")
        config.BUNDLE_DIR.mkdir(parents=True, exist_ok=True)
        tmp = config.BUNDLE_DIR / f"{version}.tmp-{secrets.token_hex(4)}"
        try:
            for f in m["files"]:            # 路径都查过：没有 ..、不以 / 开头，写不到目录外面
                (tmp / f["path"]).parent.mkdir(parents=True, exist_ok=True)
                (tmp / f["path"]).write_bytes(bodies[f["path"]])
            (tmp / "bundle.json").write_bytes(manifest)
            if sig:
                (tmp / "bundle.sig").write_text(sig)
            if same():
                return
            if folder.exists():             # 本机的旧目录和库里的对不上（比如库重建过），挪开再删
                old = config.BUNDLE_DIR / f"{version}.old-{secrets.token_hex(4)}"
                os.replace(folder, old)
                shutil.rmtree(old, ignore_errors=True)
            try:
                os.replace(tmp, folder)
            except OSError:
                if not same():              # 别的进程抢先换好了就用它的
                    raise
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    await asyncio.to_thread(write)


# ---------- 该发哪一版 ----------

def pick(company: int | None, native: int | None) -> str | None:
    """全部发布的，加上这家企业在试点的，取最新的一版。外壳太旧、要的接口这台服务器没有的不算。网页没有外壳，native 是 None。"""
    for r in _served:
        if r.api <= API and (native is None or r.min_native <= native) and (r.state == "live" or company in r.companies):
            return r.version
    return None


def dist() -> str:
    """服务器上构建好的网页是哪一版，启动后读一次。"""
    global _dist
    if _dist is None:
        try:
            v = json.loads((config.WEB_DIR / "version.json").read_text())["version"]
        except (OSError, ValueError, KeyError, TypeError):
            v = ""
        _dist = v if isinstance(v, str) and VERSION.fullmatch(v) else "0.0.0"
    return _dist


def withdrawn(version: str) -> bool:
    r = _rows.get(version)
    return r is not None and r.state == "withdrawn"


def web_target(company: int | None) -> tuple[str, bool]:
    """网页该用哪一版：服务器自带的和下发的谁新用谁。返回版本号，和是不是服务器自带的那份。"""
    d, b = dist(), pick(company, None)
    if b and (withdrawn(d) or key(b) > key(d)):
        return b, False
    return d, True


def _file(version: str, path: str) -> Path | None:
    r = _rows.get(version)
    if r is None or r.state not in SERVED or version not in _ready or not (path in EXTRA or allowed(path)):
        return None
    f = config.BUNDLE_DIR / version / path
    return f if f.is_file() else None


async def file(version: str, path: str) -> Path | None:
    """/b/版本/文件，App 从这里下载。找不到就提前看一次库：别的主机刚发布或者撤回后又发布，这台还不知道。
    这一版正在解，就等它解完，不能先回 404。"""
    f = _file(version, path)
    if f is None and VERSION.fullmatch(version) and version not in _bad and (path in EXTRA or allowed(path)):
        await refresh(force=True)
        await _wait([j] if (j := _jobs.get(version)) else [])
        f = _file(version, path)
    return f


def _asset(path: str) -> Path | None:
    root = config.WEB_DIR.resolve()
    f = (root / path).resolve()
    if f.parent == root and f.name.lower() == "index.html":        # 首页按企业给，换个写法（./index.html、Index.html）也不能拿到自带的那份
        return None
    if f.is_file() and f.is_relative_to(root):
        return f
    if allowed(path):
        for r in _served:
            if (f := config.BUNDLE_DIR / r.version / path).is_file():
                return f
    return None


async def asset(path: str) -> Path | None:
    """网页的文件：先找服务器自带的，再找下发的各版。assets 下找不到时提前看一次库、等正在解的包解完，别的地址多半是页面路由，不用看。"""
    if (f := _asset(path)) is None and path.startswith("assets/"):
        await refresh(force=True)
        await _wait(_serving())
        f = _asset(path)
    return f


def level(native: str | None) -> int:
    """App 带来的外壳级别。老 App 不带，当作 0，就不会收到要新外壳的页面。"""
    return int(native) if native and native.isascii() and native.isdigit() and len(native) < 6 else 0


# ---------- App 用的接口，不检查版本 ----------

@router.get("/check")
async def check_version(version: str = ""):
    """App 启动时问一下自己正在用的这一版有没有被撤回。只看本机缓存"""
    await refresh()
    return Reply({"allowed": not withdrawn(version)})


class ReportIn(BaseModel):
    version: str = Field(max_length=40)
    reason: str = Field(default="", max_length=2000)


@router.post("/report")
async def report(body: ReportIn, request: Request):
    """App 换上新页面后没能打开，自己退回去了。登录着的才记一次失败，免得被人刷数；没登录也不报错"""
    try:
        await current(request)
    except Stop:
        pass
    else:
        await platform().execute("UPDATE bundle SET failures = failures + 1 WHERE version = $1", body.version)
    log.warning("页面版本 %r 在 %r 上没能打开：%r", body.version, request.headers.get("x-erp-app") or "web", body.reason[:200])
    return Reply({"ok": True})
