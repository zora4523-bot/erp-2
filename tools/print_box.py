"""本地打印接收端。首次用 --pair 显示绑定码；接收时使用 --output 记录原始字节，或 --printer 连接本机配置的打印机。"""

import argparse
import base64
import hashlib
import json
import os
import re
import secrets
import socket
import sys
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


class NoRedirect(HTTPRedirectHandler):
    """盒子只与管理员配置的服务地址通信。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def load_key(path):
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as f:
            f.write(secrets.token_urlsafe(32))
    secret = path.read_text().strip()
    if not re.fullmatch(r"[a-zA-Z0-9_-]{43}", secret):
        raise SystemExit("设备密钥文件格式不正确")
    return secret


def printer_address(value):
    try:
        target = urlsplit("//" + value)
        if (not target.hostname or not target.port or target.netloc != value or target.username is not None
                or "\\" in value or any(ch.isspace() for ch in value)):
            raise ValueError
        return target.hostname, target.port
    except ValueError:
        raise argparse.ArgumentTypeError("请输入打印机主机名:端口或 [IPv6]:端口，端口范围 1 到 65535") from None


def confirm(call, job, ok, note):
    # 只重试幂等回执，绝不自动重发打印指令。
    for attempt in range(3):
        try:
            return call("ack", job=job, success=ok, note=note)
        except (OSError, ValueError) as exc:
            if attempt == 2 or (isinstance(exc, HTTPError) and exc.code < 500):
                raise
            time.sleep(1 + attempt)


def save(job, output, destination):
    data = base64.b64decode(job["data"], validate=True)
    if not 0 < len(data) <= 192 * 1024:
        raise ValueError("数据长度异常")
    if output:
        output.mkdir(parents=True, exist_ok=True)
        file = output / f"job-{int(job['id'])}.bin"
        with os.fdopen(os.open(file, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        return "已保存到接收目录，请检查文件"
    with socket.create_connection(destination, timeout=15) as printer:
        printer.sendall(data)
    return "已写入打印机连接，请核对出纸"


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--company", type=int, required=True, help="企业编号")
    p.add_argument("--server", required=True, help="服务根地址")
    p.add_argument("--key-file", type=Path, default=Path.home() / ".erp2-print" / "device.key")
    action = p.add_mutually_exclusive_group(required=True)
    action.add_argument("--output", type=Path, help="接收文件目录")
    action.add_argument("--printer", type=printer_address, help="局域网打印机的主机名:端口")
    action.add_argument("--pair", action="store_true", help="显示二维码或手动绑定码")
    p.add_argument("--once", action="store_true", help="只领取一次")
    args = p.parse_args()
    try:
        host = urlsplit(args.server)
        if host.port == 0:
            raise ValueError
    except ValueError:
        p.error("请核对服务地址和端口")
    if (
        not host.hostname
        or host.username is not None
        or host.password is not None
        or any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in args.server)
        or "\\" in args.server
        or host.netloc.endswith(":")
        or host.query
        or host.fragment
        or host.path not in ("", "/")
        or (host.scheme != "https" and not (host.scheme == "http" and host.hostname in ("localhost", "127.0.0.1", "::1")))
    ):
        p.error("请输入 HTTPS 根地址，本机调试可以用回环地址")
    secret = load_key(args.key_file)
    if args.pair:
        pair = f"erp2:print:{args.company}:{hashlib.sha256(secret.encode()).hexdigest()}"
        try:
            import segno
        except ImportError:
            print("如需显示二维码，请在接收机的 Python 环境安装 segno")
        else:
            segno.make_qr(pair).terminal(compact=True)
        print(pair)
        return 0

    http = build_opener(NoRedirect())

    def call(path, **values):
        url = args.server.rstrip("/") + "/api/print/" + path
        raw = json.dumps({"company": args.company, **values}).encode()
        request = Request(url, data=raw, headers={"Content-Type": "application/json", "Authorization": "Box " + secret})
        with http.open(request, timeout=12) as response:
            return json.loads(response.read(512 * 1024))

    while True:
        delay = 5
        try:
            job = call("claim")["job"]
            if job:
                ok = True
                try:
                    note = save(job, args.output, args.printer)
                except (OSError, ValueError) as exc:
                    note = f"写入结果不确定（{type(exc).__name__}），请检查设备后再决定是否重打"
                    ok = False
                print(job["id"], note, flush=True)
                confirm(call, job["id"], ok, note)
                if args.once:
                    return 0 if ok else 1
                delay = 1
        except (OSError, ValueError, KeyError) as exc:
            msg = f"服务返回 {exc.code}" if isinstance(exc, HTTPError) else type(exc).__name__
            print(f"{msg}，请检查网络、服务及设备绑定。已领取的任务不会自动重印。", file=sys.stderr)
            if args.once:
                return 1
            delay = 15
        if args.once:
            return 0
        time.sleep(delay)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        pass
