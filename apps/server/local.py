"""在自己电脑上一条命令跑起整套系统：数据库 + 程序 + 示例企业。测试也用这里的函数起临时数据库。

数据都在仓库的 .lab/ 里，停掉再开还在；想从头再来，删掉 .lab/pgdata 就行。
"""
import argparse
import asyncio
import json
import os
import secrets
import shutil
import signal
import socket
import subprocess
import sys
from pathlib import Path

import asyncpg

ROOT = Path(__file__).resolve().parents[2]
LAB = ROOT / ".lab"
PLACES = ["/opt/homebrew/opt/postgresql@18/bin", "/usr/local/opt/postgresql@18/bin", "/Applications/Postgres.app/Contents/Versions/18/bin", "/Library/PostgreSQL/18/bin", "/usr/lib/postgresql/18/bin", "/usr/pgsql-18/bin"]


def find_pg() -> Path:
    on_path = shutil.which("pg_ctl")
    for p in [os.environ.get("PG_BIN"), LAB / "pg18/bin", *PLACES, on_path and Path(on_path).parent]:
        if p and (Path(p) / "initdb").exists():
            return Path(p)
    sys.exit("找不到 PostgreSQL 18。装好以后再运行，或用 PG_BIN=/路径/bin 指明它在哪里")


def free_port(want: int = 0) -> int:
    for port in (want, 0):
        with socket.socket() as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)      # 刚停掉的端口马上就能再用
            try:
                s.bind(("127.0.0.1", port))
                return s.getsockname()[1]
            except OSError:
                continue
    raise SystemExit("没有空闲端口")


def my_address() -> str:
    """这台电脑在局域网里的地址，给手机打开用。只是问一下系统会走哪块网卡，不会真的发东西出去。"""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("192.0.2.1", 9))
            return s.getsockname()[0]
        except OSError:
            return "127.0.0.1"


class Database:
    """一个只听本机的 PostgreSQL。"""

    def __init__(self, folder: Path, port: int, fast: bool = False, books: tuple[str, ...] = ("biz0",)):
        self.names = ("platform", *books)
        self.bin, self.data, self.port, self.fast = find_pg(), folder / "pgdata", port, fast
        self.secret = folder / "pg.secret"

    def url(self, role: str, db: str) -> str:
        return f"postgresql://{role}:{self.secret.read_text()}@127.0.0.1:{self.port}/{db}"

    def start(self):
        env = os.environ | {"LC_ALL": "C", "TZ": "Asia/Shanghai"}
        lock = self.data / "postmaster.pid"
        if lock.exists() and subprocess.run([self.bin / "pg_ctl", "-D", self.data, "status"], stdout=subprocess.DEVNULL).returncode == 0:
            self.port = int(lock.read_text().splitlines()[3])       # 上次没关干净，数据库还开着，接着用
            return
        if not self.data.exists():
            self.data.parent.mkdir(parents=True, exist_ok=True)
            self.secret.touch(mode=0o600)
            self.secret.write_text(secrets.token_urlsafe(18))
            subprocess.run([self.bin / "initdb", "-D", self.data, "-U", "postgres", "--auth=scram-sha-256", f"--pwfile={self.secret}", "--encoding=UTF8", "--locale-provider=builtin", "--builtin-locale=C.UTF-8", "--locale=C",
                            *(["--no-sync"] if self.fast else [])], check=True, stdout=subprocess.DEVNULL, env=env)
        opts = f"-p {self.port} -c listen_addresses=127.0.0.1 -c unix_socket_directories='' -c timezone=Asia/Shanghai" + (" -c fsync=off -c synchronous_commit=off -c full_page_writes=off" if self.fast else "")
        subprocess.run([self.bin / "pg_ctl", "-D", self.data, "-l", self.data.parent / "pg.log", "-o", opts, "-w", "start"], check=True, stdout=subprocess.DEVNULL, env=env)

    def stop(self):
        subprocess.run([self.bin / "pg_ctl", "-D", self.data, "-m", "fast", "-w", "stop"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    async def prepare(self):
        """建两个角色和几个库，再建表。已经有了就跳过。"""
        conn = await asyncpg.connect(self.url("postgres", "postgres"))
        for role in ("erp_owner", "erp_app"):
            if not await conn.fetchval("SELECT 1 FROM pg_roles WHERE rolname = $1", role):
                await conn.execute(f"CREATE ROLE {role} LOGIN PASSWORD '{self.secret.read_text()}'")
        for name in self.names:
            if not await conn.fetchval("SELECT 1 FROM pg_database WHERE datname = $1", name):
                await conn.execute(f"CREATE DATABASE {name} OWNER erp_owner")
        await conn.close()

    def env(self) -> dict[str, str]:
        return {"DB_URLS": json.dumps({n: self.url("erp_app", n) for n in self.names}), "DB_OWNER_URLS": json.dumps({n: self.url("erp_owner", n) for n in self.names})}


def main():
    a = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    a.add_argument("--host", default="127.0.0.1", help="填 0.0.0.0 时，同一个无线网里的手机也能打开")
    a.add_argument("--port", type=int, default=8000)
    a.add_argument("--reload", action="store_true", help="改了代码自动重启")
    a = a.parse_args()
    with socket.socket() as s:
        if s.connect_ex(("127.0.0.1", a.port)) == 0:
            sys.exit(f"{a.port} 端口已经有程序在用。如果是之前开着的，直接打开 http://127.0.0.1:{a.port}；想再开一个，换个端口：make app APP_PORT=8010 OPS_PORT=8011")
    for name in ("SIGTERM", "SIGHUP"):          # 关掉终端窗口也要把数据库停好
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), signal.default_int_handler)
    db = Database(LAB, free_port(5439))
    try:
        db.start()
        asyncio.run(db.prepare())
        env = os.environ | db.env() | {"ERP_OPEN_SIGNUP": "1", "PYTHONDONTWRITEBYTECODE": "1"}
        here = Path(__file__).parent
        for step in ("migrate", "demo"):
            subprocess.run([sys.executable, "-m", "erp", step], cwd=here, env=env, check=True)
        host = my_address() if a.host == "0.0.0.0" else a.host
        print(f"\n  打开 http://{host}:{a.port}\n  示例老板 13800000000 / demo1234，销售员 13800000001 / demo1234\n  运营后台的账号另外建：make ops-user PHONE=手机号 NAME=姓名\n  按 Ctrl+C 停止\n", flush=True)
        subprocess.run([sys.executable, "-m", "uvicorn", "erp.main:app", "--host", a.host, "--port", str(a.port), "--log-level", "warning", *(["--reload"] if a.reload else [])], cwd=here, env=env)
    except KeyboardInterrupt:
        pass
    finally:
        db.stop()


if __name__ == "__main__":
    main()
