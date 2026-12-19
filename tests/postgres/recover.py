"""Single-machine PG18 mechanism check. Never connect to a running service.

Use three ephemeral clusters behind private Unix sockets. Archives, files and
control records live on the same disk here. This is not a Pigsty HA exercise.
"""

import argparse
import hashlib
import json
import os
import re
import subprocess
import tempfile
import time
from contextlib import ExitStack
from pathlib import Path


def require(ok, why):
    if not ok:
        raise RuntimeError(why)


def wait_for(test, reason):
    end = time.monotonic() + 25
    while time.monotonic() < end:
        if test():
            return
        time.sleep(0.12)
    raise RuntimeError(reason)


def run(pg, base, stack):
    # Ignore all PG* environment variables, service files and interactive prompts.
    home = str(base)
    require(re.fullmatch(r"/tmp/erp-pg-[a-z0-9_]+", home), "unexpected lab location")
    env = {
        "PATH": f"{pg}:/usr/bin:/bin",
        "HOME": home,
        "TMPDIR": home,
        "LC_ALL": "C",
        "TZ": "UTC",
        "PGPASSFILE": str(base / "unused"),
        "PGCONNECT_TIMEOUT": "5",
    }

    def exec_pg(command, *args, sql=None):
        p = subprocess.run(
            [str(pg / command), *map(str, args)],
            cwd=base,
            env=env,
            capture_output=True,
            encoding="utf8",
            input=sql,
            timeout=110,
            check=False,
        )
        if p.returncode:
            raise RuntimeError(f"{command} failed\n" + p.stderr[-1500:])
        return p.stdout.strip()

    ver = exec_pg("postgres", "--version")
    require(re.search(r"\b18\.", ver), "PostgreSQL 18 required")
    ports = {"primary": 55001, "standby": 55002, "sandbox": 55003}

    def addr(node):
        return ["-w", "-h", home, "-p", ports[node], "-U", "test_admin"]

    def sql(body, db="postgres", node="primary"):
        return exec_pg("psql", "-X", *addr(node), "-d", db, "-qAt", "-v", "ON_ERROR_STOP=1", sql=body)

    def conf(node, options):
        with (base / node / "postgresql.conf").open("a") as out:
            out.write(f"\nport={ports[node]}\n{options}\n")

    def ctl(node, action, *extra):
        return exec_pg("pg_ctl", "-D", base / node, "-w", "-t", 55, *extra, action)

    def stop(node, mode="fast"):
        if (base / node / "postmaster.pid").exists():
            ctl(node, "stop", "-m", mode)

    def start(node):
        stack.callback(stop, node)
        try:
            ctl(node, "start", "-l", base / (node + ".log"))
        except RuntimeError as exc:
            raise RuntimeError((base / (node + ".log")).read_text()[-1700:]) from exc
        require(
            Path(sql("SHOW data_directory", node=node)).samefile(base / node)
            and not sql("SHOW listen_addresses", node=node),
            "unexpected server",
        )

    def backup(dest):
        exec_pg("pg_basebackup", *addr("primary"), "-c", "fast", "-X", "stream", "-D", base / dest)
        exec_pg("pg_verifybackup", base / dest)

    archive = base / "archive"
    archive.mkdir()
    objects = base / "objects"
    objects.mkdir()

    def asset(text):
        data = text.encode()
        key = hashlib.sha256(data).hexdigest()
        with (objects / key).open("xb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        return key

    exec_pg(
        "initdb",
        "-D",
        base / "primary",
        "--locale=C",
        "-E",
        "UTF8",
        "-U",
        "test_admin",
        "--auth-local=trust",
        "--auth-host=reject",
    )
    conf(
        "primary",
        f"""
listen_addresses=''
unix_socket_directories='{home}'
fsync=on
full_page_writes=on
synchronous_commit=on
archive_mode=on
archive_command='test ! -f {archive}/%f && cp %p {archive}/%f.part && mv {archive}/%f.part {archive}/%f'
statement_timeout='30s'
idle_in_transaction_session_timeout='30s'
""",
    )
    start("primary")
    sql("CREATE DATABASE tenant_a;\nCREATE DATABASE tenant_b;")
    sql(
        "CREATE TABLE orders(id bigint GENERATED ALWAYS AS IDENTITY, ref text UNIQUE, business_no int UNIQUE, version text, amount int);",
        "tenant_a",
    )
    sql("CREATE TABLE counter(value int); INSERT INTO counter VALUES(0);", "tenant_b")
    backup("standby")
    conf(
        "standby",
        f"""
archive_mode=off
primary_conninfo='host={home} port={ports["primary"]} user=test_admin application_name=erp_sync'
synchronous_standby_names='FIRST 1 (erp_sync)'
""",
    )
    (base / "standby" / "standby.signal").touch()
    start("standby")
    conf("primary", "synchronous_standby_names='FIRST 1 (erp_sync)'")
    ctl("primary", "reload")
    wait_for(
        lambda: (
            sql("SELECT sync_state FROM pg_stat_replication WHERE application_name='erp_sync'")
            == "sync"
        ),
        "no sync standby",
    )
    require(
        sql("SHOW synchronous_commit") == "on" and sql("SHOW fsync") == "on",
        "synchronous commit required",
    )
    backup("sandbox")
    original = asset("Original file A")
    later = asset("Later file A")
    sql(
        f"INSERT INTO orders(ref, business_no, version, amount) VALUES ('ok_before',101,'{original}',36);",
        "tenant_a",
    )
    sql("SELECT pg_create_restore_point('known_good');")
    sql(
        f"INSERT INTO orders(ref, business_no, version, amount) VALUES ('ok_after',102,'{later}',-12);",
        "tenant_a",
    )
    sql("UPDATE counter SET value=value+1;", "tenant_b")
    # Preserve the acknowledged number registry outside the restored cluster.
    issued = {
        ref: int(n)
        for ref, n in (
            row.split("|")
            for row in sql("SELECT ref,business_no FROM orders", "tenant_a").splitlines()
        )
    }
    lost_window = set(issued)
    require(lost_window == {"ok_before", "ok_after"}, "expected two acknowledged orders")
    segment = sql("SELECT pg_walfile_name(pg_current_wal_lsn());")
    sql("SELECT pg_switch_wal()")
    wait_for(lambda: (archive / segment).is_file(), "WAL missing from lab archive")
    conf(
        "sandbox",
        f"""
archive_mode=off
synchronous_standby_names=''
restore_command='cp {archive}/%f %p'
recovery_target_name='known_good'
recovery_target_action='promote'
""",
    )
    (base / "sandbox" / "recovery.signal").touch()
    start("sandbox")
    wait_for(
        lambda: sql("SELECT pg_is_in_recovery()", node="sandbox") == "f", "PITR target not reached"
    )
    sql("UPDATE counter SET value=value+1;", "tenant_b")
    require(
        sql("SELECT ref FROM orders", "tenant_a", "sandbox") == "ok_before", "incorrect restore point"
    )
    dump = base / "tenant_a.dump"
    exec_pg("pg_dump", *addr("sandbox"), "-Fc", "-f", dump, "tenant_a")
    sql("CREATE DATABASE recovered_a")
    exec_pg(
        "pg_restore",
        *addr("primary"),
        "--exit-on-error",
        "--no-owner",
        "--no-privileges",
        "-d",
        "recovered_a",
        dump,
    )
    sql("UPDATE counter SET value=value+1;", "tenant_b")
    refs = set(sql("SELECT ref FROM orders", "recovered_a").splitlines())
    requires_review = sorted(lost_window - refs)
    restored = sql("SELECT version FROM orders", "recovered_a")
    require(
        restored == original
        and hashlib.sha256((objects / restored).read_bytes()).hexdigest() == restored,
        "unavailable or wrong object",
    )
    require(
        requires_review == ["ok_after"]
        and sql("SELECT sum(amount) FROM orders", "recovered_a") == "36",
        "untracked difference",
    )
    # A restored sequence may be ahead after WAL replay. Check transfer and
    # uniqueness, not gaplessness. A separate business number is never recycled.
    sequence_state = "SELECT last_value, is_called FROM orders_id_seq"
    require(
        sql(sequence_state, "recovered_a") == sql(sequence_state, "tenant_a", "sandbox"),
        "sequence state mismatch",
    )
    next_id = int(sql("SELECT nextval(pg_get_serial_sequence('orders','id'))", "recovered_a"))
    require(
        next_id > int(sql("SELECT MAX(id) FROM orders", "recovered_a")), "would reuse an existing key"
    )
    local_max = int(sql("SELECT MAX(business_no) FROM orders", "recovered_a"))
    require(local_max + 1 in issued.values(), "expected historical number collision")
    next_business_no = max(local_max, max(issued.values())) + 1
    require(next_business_no == 103, "attempted to recycle an issued number")
    require(sql("SELECT value FROM counter", "tenant_b") == "3", "tenant B overwritten")
    require(
        sql("SELECT sync_state FROM pg_stat_replication WHERE application_name='erp_sync'") == "sync",
        "no sync on fault",
    )
    # There are no writers after this. The only primary is explicitly stopped.
    stop("primary", "immediate")
    ctl("standby", "promote")
    require(sql("SELECT pg_is_in_recovery()", node="standby") == "f", "promotion failed")
    require(
        set(sql("SELECT ref FROM orders", "tenant_a", "standby").splitlines()) == lost_window,
        "acknowledged rows missing",
    )
    require(sql("SELECT value FROM counter", "tenant_b", "standby") == "3", "lost B updates")
    return {
        "postgres": ver,
        "temporary": True,
        "synchronous_commit": "on",
        "sync_standbys": 1,
        "backup_verified": True,
        "restore_target": "known_good",
        "object_match": True,
        "recovered_refs": sorted(refs),
        "difference_for_review": requires_review,
        "replayed_commands": 0,
        "next_sequence": next_id,
        "next_business_number": next_business_no,
        "rejected_reused_number": local_max + 1,
        "tenant_b_updates": 3,
        "original_acks_visible_after_promotion": len(lost_window),
        "manual_promotion": True,
        "pigsty": False,
        "off_host_storage": False,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pg-bin", required=True, type=Path)
    args = parser.parse_args()
    require(os.name == "posix" and os.getuid() != 0, "ordinary macOS or Linux user required")
    with tempfile.TemporaryDirectory(dir="/tmp", prefix="erp-pg-") as tmp, ExitStack() as stack:
        os.chmod(tmp, 0o700)
        data = run(args.pg_bin.resolve(), Path(tmp), stack)
    print(json.dumps(data, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
