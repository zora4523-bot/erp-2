"""Runs on a fresh PostgreSQL 18 server, never takes a database address."""

import argparse
import contextlib
import json
import subprocess as sp
import sys
import tempfile
from pathlib import Path

import psycopg2
from build_single_db import build
from lab_cluster import isolated, must

HERE = Path(__file__).resolve().parent


def exercise(pg, refs, src, valuation):
    with isolated(pg) as (root, env, sql, version):
        out = {"postgres": version, "http": False, "temporary": True}
        sql(
            "REVOKE CONNECT ON DATABASE postgres FROM PUBLIC; REVOKE CONNECT ON DATABASE template1 FROM PUBLIC;"
        )

        def invoke(db, role, mode):
            folder = root / db
            folder.mkdir(exist_ok=True)
            conf = folder / "erp.conf"
            addons = [
                src / "addons",
                refs / "stock-logistics-workflow",
                refs / "queue",
                HERE.parents[1] / "addons",
            ]
            conf.write_text(f"""[options]
db_host = {root}
db_port = 55439
db_user = {role}
db_name = {db}
dbfilter = ^{db}$
list_db = False
data_dir = {folder}
addons_path = {",".join(str(x) for x in addons)}
http_enable = False
max_cron_threads = 0
workers = 0
log_level = warn
""")
            cmd = [sys.executable, "-B", str(HERE / "worker.py"), mode, str(src), str(conf), db]
            r = sp.run(
                cmd,
                timeout=400,
                cwd=root,
                env={**env, "ERP_BUS_DB": db},
                stdout=sp.PIPE,
                stderr=sp.PIPE,
                encoding="utf8",
            )
            must(r.returncode == 0, f"{mode} {db}\n" + r.stderr[-4000:])
            if mode != "install":
                return json.loads(
                    next(x[7:] for x in r.stdout.splitlines() if x.startswith("RESULT "))
                )

        for suffix in "ab":
            name = "lab_" + suffix
            role = "run_" + suffix
            sql(
                f"CREATE ROLE {role} LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS; "
                f"GRANT CONNECT,TEMPORARY ON DATABASE {name} TO {role};"
            )
            print("installing ephemeral", name, file=sys.stderr, flush=True)
            invoke(name, "u_" + suffix, "install")
            if valuation and suffix == "a":
                invoke(name, "u_" + suffix, "prepare")
            sql(
                f"REVOKE CREATE ON SCHEMA public FROM PUBLIC; GRANT USAGE ON SCHEMA public TO {role}; "
                f"GRANT SELECT,INSERT,UPDATE,DELETE ON ALL TABLES IN SCHEMA public TO {role}; "
                f"GRANT SELECT,UPDATE,USAGE ON ALL SEQUENCES IN SCHEMA public TO {role};",
                db=name,
            )
            must(
                sql(
                    "SELECT has_database_privilege(current_user,current_database(),'CREATE');",
                    role,
                    name,
                )
                == "f",
                "unexpected create privilege",
            )
            blocked = []
            for db in ["postgres", "template1", "lab_b" if suffix == "a" else "lab_a"]:
                msg = sql("SELECT 1;", role, db, False)
                must(
                    "permission denied for database" in msg,
                    "rejection was not a CONNECT privilege failure",
                )
                blocked.append(db)
            out[name] = {"denied": blocked}
        with contextlib.ExitStack() as stack:
            listeners = {}
            for key in "ab":
                cx = stack.enter_context(
                    contextlib.closing(
                        psycopg2.connect(
                            host=str(root), port=55439, dbname="lab_" + key, user="run_" + key
                        )
                    )
                )
                cx.autocommit = True
                with cx.cursor() as cur:
                    cur.execute("LISTEN imbus; LISTEN cron_trigger")
                listeners[key] = cx
            for key in "ab":
                name = "lab_" + key
                for cx in listeners.values():
                    cx.poll()
                    cx.notifies.clear()
                report = invoke(name, "run_" + key, "bus")
                for receiver, cx in listeners.items():
                    with cx.cursor() as cur:
                        cur.execute("SELECT 1")
                    cx.poll()
                    seen = {n.channel for n in cx.notifies}
                    expected = {"imbus", "cron_trigger"} if receiver == key else set()
                    must(seen == expected, f"{key} to {receiver} unexpected notifications {seen}")
                report["other_database_notifications"] = 0
                report["local_channels"] = sorted(["imbus", "cron_trigger"])
                out[name].update(report)
        if valuation:
            out["value"] = invoke("lab_a", "run_a", "value")
    return out


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--pg-bin", type=Path, required=True)
    cli.add_argument("--refs", type=Path, required=True)
    cli.add_argument("--notifications-only", action="store_true")
    args = cli.parse_args()
    refs = args.refs.resolve()
    with tempfile.TemporaryDirectory(dir="/tmp", prefix="erp-sandbox-") as tmp:
        src = build(refs / "od19", Path(tmp) / "odoo-single")
        result = exercise(args.pg_bin.resolve(), refs, src, not args.notifications_only)
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
