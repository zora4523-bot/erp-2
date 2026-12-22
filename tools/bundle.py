"""远程下发的页面包：打包、签名、生成签名密钥。只用 Python 自带的库和 openssl 命令。

python3 tools/bundle.py pack apps/web/dist .lab/bundle-0.1.1.zip   把构建好的页面打成包
python3 tools/bundle.py sign .lab/bundle-0.1.1.zip 私钥文件          给包签名，在放私钥的那台电脑上做
python3 tools/bundle.py keygen 仓库外的目录                          显示生成一对签名密钥的 openssl 命令

检查规则和服务器 apps/server/erp/bundles.py 里的一样，改一边要改另一边（有测试核对）。
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERSION = re.compile(r"[0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4}")
PATH = re.compile(r"(?:[A-Za-z0-9_-][A-Za-z0-9._-]*/)*[A-Za-z0-9_-][A-Za-z0-9._-]*")
EXTS = {"html", "js", "css", "json", "svg", "png", "jpg", "jpeg", "webp", "ico", "woff2", "txt", "webmanifest", "map"}
MAX_FILES = 300
MAX_BYTES = 30 * 1024 * 1024
EXTRA = {"bundle.json", "bundle.sig"}
STAMP = (1980, 1, 1, 0, 0, 0)       # 固定时间，同样的页面打出同样的包


def entry(name: str) -> zipfile.ZipInfo:
    i = zipfile.ZipInfo(name, STAMP)
    i.compress_type, i.external_attr = zipfile.ZIP_DEFLATED, 0o100644 << 16
    return i


def allowed(p: str) -> bool:
    """和服务器的 bundles.allowed 一样：最后一段要有扩展名，不能叫 bundle.json、bundle.sig（不分大小写）。"""
    name = p.rsplit("/", 1)[-1]
    return len(p) <= 200 and PATH.fullmatch(p) is not None and "." in name and name.rsplit(".", 1)[1] in EXTS and p.lower() not in EXTRA


def problem(m: dict) -> str:
    """清单哪里不符合规则，空着表示没问题。"""
    if not VERSION.fullmatch(m["version"]):
        return f"版本号 {m['version']} 不对，要写成 1.2.3 这样"
    if len(m["files"]) > MAX_FILES:
        return f"文件太多了，最多 {MAX_FILES} 个"
    lower = set()
    for f in m["files"]:
        p = f["path"]
        if not allowed(p):
            return f"{p} 不能放进页面包：文件名只能用字母、数字、._-，不能以点开头，不能叫 bundle.json、bundle.sig，要有扩展名，类型只能是 {' '.join(sorted(EXTS))}"
        if p.lower() in lower:
            return f"{p} 和别的文件只差大小写"
        lower.add(p.lower())
    if sum(f["size"] for f in m["files"]) > MAX_BYTES:
        return "页面加起来超过 30 MB 了"
    if not any(f["path"] == "index.html" for f in m["files"]):
        return "没有 index.html"
    return ""


def api_level() -> int:
    """页面按仓库里这一版服务器的接口写的，就要求这一级。"""
    return int(re.search(r"^API = (\d+)", (ROOT / "apps/server/erp/__init__.py").read_text(), re.M).group(1))


def pack(dist, out, version: str | None = None, min_native: int | None = None, api: int | None = None) -> bytes:
    """把 dist 打成页面包，返回 bundle.json 的字节。版本号默认取 dist/version.json，外壳级别取旁边 package.json 的 minNative。"""
    dist, out = Path(dist), Path(out)
    if not (dist / "index.html").is_file():
        sys.exit(f"{dist} 里没有 index.html，请先构建页面")
    pkg = json.loads((dist.parent / "package.json").read_text()) if (dist.parent / "package.json").is_file() else {}
    built = json.loads((dist / "version.json").read_text()).get("version") if (dist / "version.json").is_file() else None
    if version is None:
        if built and pkg.get("version") and built != pkg["version"]:
            sys.exit(f"{dist} 是按 {built} 构建的，package.json 已经是 {pkg['version']}，请重新构建")
        version = built or pkg.get("version") or ""
    fixed = json.loads((dist / "app-server.json").read_text()) if (dist / "app-server.json").is_file() else {}
    files, bodies = [], {}
    for p in sorted(dist.rglob("*")):
        rel = p.relative_to(dist).as_posix()
        if p.is_file() and rel not in EXTRA:
            bodies[rel] = p.read_bytes()
            files.append({"path": rel, "sha256": hashlib.sha256(bodies[rel]).hexdigest(), "size": len(bodies[rel])})
    files.sort(key=lambda f: f["path"])
    m = {"version": version, "minNative": pkg.get("minNative", 1) if min_native is None else min_native, "api": api_level() if api is None else api,
         "server": fixed.get("server") or "", "files": files}
    if why := problem(m):
        sys.exit(why)
    raw = json.dumps(m, ensure_ascii=False, separators=(",", ":")).encode()
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + ".tmp")
    with zipfile.ZipFile(tmp, "w") as z:
        z.writestr(entry("bundle.json"), raw)
        for f in files:
            z.writestr(entry(f["path"]), bodies[f["path"]])
    os.replace(tmp, out)
    return raw


def sign(path, key):
    """用私钥给 bundle.json 签名，签名写进包里的 bundle.sig（DER 格式再转 base64）。已经有签名就换掉。"""
    path = Path(path)
    with zipfile.ZipFile(path) as z:
        raw = z.read("bundle.json")
        keep = [(i, z.read(i)) for i in z.infolist() if i.filename != "bundle.sig"]
    with tempfile.TemporaryDirectory(prefix="erp-sign-") as d:
        (Path(d) / "bundle.json").write_bytes(raw)
        try:
            r = subprocess.run(["openssl", "dgst", "-sha256", "-sign", str(key), "-out", f"{d}/sig", f"{d}/bundle.json"])
        except FileNotFoundError:
            sys.exit("找不到 openssl 命令")
        if r.returncode or not (Path(d) / "sig").stat().st_size:
            sys.exit("签名失败，请检查私钥文件")
        sig = base64.b64encode((Path(d) / "sig").read_bytes())
    tmp = path.with_name(path.name + ".tmp")
    with zipfile.ZipFile(tmp, "w") as z:
        for i, body in keep:
            z.writestr(i, body)
        z.writestr(entry("bundle.sig"), sig)
    os.replace(tmp, path)


def keygen(folder):
    """只显示命令，不替你生成：私钥要在离线保管的地方生成，不能进仓库。"""
    d = Path(folder).resolve()
    if d.is_relative_to(ROOT):
        sys.exit("密钥不要放在仓库里，请换一个仓库外、离线保管的目录")
    private, public = shlex.quote(str(d / "erp-bundle.key")), shlex.quote(str(d / "erp-bundle.pub.pem"))
    print(f"openssl ecparam -name prime256v1 -genkey -noout -out {private}")
    print(f"openssl ec -in {private} -pubout -out {public}")
    print("私钥只用来签名，离线保管。公钥文件可以把启用的和备用的两把拼在一起（cat a.pub.pem b.pub.pem），"
          "打 App 和页面包时、服务器上都用 ERP_BUNDLE_KEYS 指向它。", file=sys.stderr)


if __name__ == "__main__":
    args = sys.argv[1:]
    if args[:1] == ["pack"] and len(args) == 3:
        raw = pack(args[1], args[2])
        m = json.loads(raw)
        print(f"打好了 {args[2]}：版本 {m['version']}，{len(m['files'])} 个文件，共 {sum(f['size'] for f in m['files'])} 字节"
              + ("" if m["server"] else "。没有写死服务器地址，只能传到测试服务器"))
    elif args[:1] == ["sign"] and len(args) == 3:
        sign(args[1], args[2])
        print(f"签好了 {args[1]}")
    elif args[:1] == ["keygen"] and len(args) == 2:
        keygen(args[1])
    else:
        sys.exit(__doc__)
