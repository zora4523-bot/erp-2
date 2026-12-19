"""Invoked exclusively by run_lab.py in a temporary Unix-socket cluster."""

import json
import os
import sys
import threading
import time
from configparser import ConfigParser
from pathlib import Path


def require(value, message):
    if not value:
        raise RuntimeError(message)


def local_connection_only(event, args):
    if event == "socket.connect" and isinstance(args[1], tuple):
        raise PermissionError("No TCP connections in the isolated lab")


mode, src, conf, database = sys.argv[1:]
cfg = ConfigParser(interpolation=None)
cfg.read(conf)
base = Path(conf).resolve().parent.parent
require(
    base.parent == Path("/tmp").resolve() and base.name.startswith("qerp-"),
    "temporary cluster required",
)
require(database in ("lab_a", "lab_b") and os.environ.get("ERP_BUS_DB") == database, "lab only")
require(
    Path(cfg["options"]["db_host"]).resolve() == base and cfg["options"]["db_name"] == database,
    "wrong host",
)
sys.addaudithook(local_connection_only)
sys.path.insert(0, src)
import odoo
import odoo.cli

if mode == "install":
    modules = "base,web,bus"
    if database == "lab_a":
        modules += ",sale_management,sale_stock,stock_account,purchase_stock,contacts,l10n_cn,account,stock_landed_costs,stock_no_negative,queue_job,merchant_core"
    sys.argv = [
        str(Path(src) / "odoo-bin"),
        "-c",
        conf,
        "-i",
        modules,
        "--without-demo",
        "--no-http",
        "--stop-after-init",
    ]
    odoo.cli.main()
    raise SystemExit(0)
from odoo import api
from odoo.modules.registry import Registry
from odoo.service.db import list_dbs
from odoo.tools import config

config.parse_config(["-c", conf, "--no-http"])
require(
    list_dbs(force=True) == [database],
    "forced database selection did not return exactly one database",
)
registry = Registry(database)
with registry.cursor() as cr:
    env = api.Environment(
        cr,
        odoo.SUPERUSER_ID,
        {"lang": "en_US", "tracking_disable": True, "mail_notify_force_send": False},
    )
    if mode == "prepare" and database == "lab_a":
        from store_scope import seed
        from valuation import provision

        provision(env)
        seed(env)
        cr.commit()
        out = {"provisioned": True}
    elif mode == "bus":
        from contextlib import closing

        import psycopg2
        from odoo.addons.bus.models import bus

        class Probe:
            def __init__(self):
                self._channels = set()
                self.event = threading.Event()

            def subscribe(self, channels, last):
                self._channels = channels

            def trigger_notification_dispatching(self):
                self.event.set()

        probe = Probe()
        dispatch = bus.ImDispatch()
        dispatch.subscribe(["lab-same-channel"], 0, database, probe)
        # Only query our own session state through the same unprivileged database role.
        opts = cfg["options"]
        connected = False
        with closing(
            psycopg2.connect(
                host=opts["db_host"],
                port=opts.getint("db_port"),
                dbname=database,
                user=opts["db_user"],
            )
        ) as cx:
            cx.autocommit = True
            with cx.cursor() as check:
                for _ in range(100):
                    check.execute(
                        "SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() "
                        "AND usename=current_user AND pid NOT IN (%s, pg_backend_pid())",
                        (cr._cnx.get_backend_pid(),),
                    )
                    if check.fetchone()[0] >= 1:
                        connected = True
                        break
                    time.sleep(0.04)
        require(connected, "ImDispatch failed to connect")
        time.sleep(0.15)
        env["bus.bus"]._sendone("lab-same-channel", "lab.changed", {"test": "synthetic"})
        cr.commit()
        require(probe.event.wait(6), "local listener was not notified")
        data = env["bus.bus"]._poll(["lab-same-channel"])
        require(any(d["message"]["type"] == "lab.changed" for d in data), "tenant event missing")
        env["ir.cron"]._notifydb()
        out = {
            "dispatcher_called": True,
            "stored_event": True,
            "single_db": list_dbs(force=True) == [database],
        }
        original = os.environ["ERP_BUS_DB"]
        try:
            os.environ["ERP_BUS_DB"] = "other_lab"
            try:
                list_dbs(force=True)
            except RuntimeError:
                out["mismatched_configuration_denied"] = True
            else:
                raise RuntimeError("configuration mismatch not denied")
        finally:
            os.environ["ERP_BUS_DB"] = original
            bus.stop_event.set()
    elif mode == "value" and database == "lab_a":
        from store_scope import check_employees
        from valuation import exercise

        out = exercise(env)
        out["store_directory"] = check_employees(env)
        cr.commit()
    else:
        raise ValueError(mode)
print("RESULT " + json.dumps(out, ensure_ascii=False, sort_keys=True))
