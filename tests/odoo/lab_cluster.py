"""一次性本地 PostgreSQL 18 测试实例，只允许临时套接字连接。"""

import contextlib
import os
import re
import subprocess as sp
import tempfile
from pathlib import Path


def must(cond, msg):
    if not cond:
        raise RuntimeError(msg)


@contextlib.contextmanager
def isolated(pg):
    must(os.name == "posix" and os.getuid() != 0, "请用普通用户在 macOS 或 Linux 运行")
    with tempfile.TemporaryDirectory(dir="/tmp", prefix="qerp-") as tmp:
        root = Path(tmp)
        root.chmod(0o700)
        dbdir = root / "db"
        env = dict(
            PATH=f"{pg}:/usr/bin:/bin",
            HOME=tmp,
            TMPDIR=tmp,
            LANG="C",
            TZ="UTC",
            PYTHONUTF8="1",
            PGCLIENTENCODING="UTF8",
            PGCONNECT_TIMEOUT="8",
            PGPASSFILE=str(root / "unused_pgpass"),
            PYTHONDONTWRITEBYTECODE="1",
            PYTHONNOUSERSITE="1",
        )

        def pgexec(prog, *args, sql=None, ok=True):
            r = sp.run(
                [str(pg / prog), *map(str, args)],
                cwd=tmp,
                env=env,
                input=sql,
                encoding="utf-8",
                capture_output=True,
                timeout=95,
            )
            must((r.returncode == 0) == ok, f"{prog} {r.stderr}")
            return (r.stdout if ok else r.stderr).strip()

        ver = pgexec("postgres", "--version")
        must(re.search(r"\b18\.", ver), ver)
        pgexec(
            "initdb",
            "-D",
            dbdir,
            "--locale=C",
            "-E",
            "UTF8",
            "-U",
            "lab_owner",
            "--auth-local=trust",
            "--auth-host=reject",
            "--no-sync",
        )
        with (dbdir / "postgresql.conf").open("a") as out:
            out.write(
                f"\nlisten_addresses=''\nunix_socket_directories='{tmp}'\nport=55439\n"
                "statement_timeout='150s'\nidle_in_transaction_session_timeout='180s'\n"
            )
        common = ["-D", dbdir, "-w", "-t", "80"]
        try:
            pgexec("pg_ctl", *common, "-l", root / "server.log", "start")

            def sql(statement, user="lab_owner", db="postgres", ok=True):
                return pgexec(
                    "psql",
                    "-X",
                    "-w",
                    "-h",
                    tmp,
                    "-p",
                    "55439",
                    "-U",
                    user,
                    "-d",
                    db,
                    "-qAt",
                    "-v",
                    "ON_ERROR_STOP=1",
                    "-v",
                    "VERBOSITY=verbose",
                    sql=statement,
                    ok=ok,
                )

            must(
                Path(sql("show data_directory;")).samefile(dbdir)
                and sql("show listen_addresses;") == "",
                "实例环境不符合要求",
            )
            for s in ("a", "b"):
                sql(f"""CREATE ROLE u_{s} LOGIN NOSUPERUSER NOCREATEROLE NOCREATEDB;
                        CREATE DATABASE lab_{s} OWNER u_{s} TEMPLATE template0;
                        REVOKE ALL ON DATABASE lab_{s} FROM PUBLIC;""")
                sql(
                    "CREATE EXTENSION unaccent; CREATE EXTENSION pg_trgm; CREATE EXTENSION btree_gist;",
                    db=f"lab_{s}",
                )
            for x, y in [("a", "b"), ("b", "a")]:
                must(
                    sql(f"select has_database_privilege('u_{x}','lab_{y}','CONNECT');") == "f"
                    and "permission denied for database"
                    in sql("select 1;", "u_" + x, "lab_" + y, False),
                    "未按预期拒绝跨库连接",
                )
            yield root, env, sql, ver
        finally:
            if (dbdir / "postmaster.pid").exists():
                pgexec("pg_ctl", *common, "-m", "fast", "stop")
