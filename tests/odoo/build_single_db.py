"""Build a temporary single-database Odoo 19 tree for integration testing.

Refuse any upstream drift. Never rewrite a checkout in place.
This prototype is not a production Odoo distribution.
"""

import ast
import hashlib
import shutil
from pathlib import Path

PINS = {
    "addons/bus/models/bus.py": "20949dedd39883d671072ef27455461d4e47a7c32d0e2b739b6f0bca37b52ec2",
    "odoo/addons/base/models/ir_cron.py": "d6ec7b1579a8852315c6f75b4851f29bd29e3ff418bffc0faac9ce578b4c8649",
    "odoo/service/server.py": "ec4cbfa1b2463af2316ae2ac0f99cb62719eedd6e57e5fdd9d85e241d55b6323",
    "addons/web/controllers/home.py": "bcec3a2ce902615c173e0f0fa939b8340cc3226c12384c24bd63190ffbad4324",
    "odoo/service/db.py": "1493d8fd6e46255ef397ea618a339330df4042c2b4836f7ff244453520472f0b",
    "odoo/cli/server.py": "d8379c69994f8c9175ea8efa799178d89420e8fb199eff7d6b1eb90eb9ce3cfb",
    "odoo/sql_db.py": "3dcd0f3b231619b511cc6e65119b1fa36d4043a289f966dee35b4bd2fb9e35fd",
}
HELPER = """

def _erp_single_database():
    from odoo.tools import config
    import os
    import re
    name = os.environ.get("ERP_BUS_DB", "")
    if not re.fullmatch(r"[a-z][a-z0-9_]{2,47}", name):
        raise RuntimeError("missing single database")
    if name in {"postgres", "template0", "template1"} or config["db_name"] != [name]:
        raise RuntimeError("tenant configuration mismatch")
    if config["list_db"] or config["dbfilter"] != "^" + name + "$":
        raise RuntimeError("database list or filter not restricted")
    return name
"""


def build(source: Path, destination: Path):
    source, destination = source.resolve(), destination.resolve()
    if destination.exists() or destination.is_relative_to(source):
        raise ValueError("destination must be a new sibling or an unused temporary directory")
    for name, sha in PINS.items():
        if hashlib.sha256((source / name).read_bytes()).hexdigest() != sha:
            raise ValueError("Review upstream changes before rebuilding " + name)
    shutil.copytree(
        source, destination, symlinks=True, ignore=shutil.ignore_patterns(".git", "__pycache__")
    )
    for name in PINS:
        f = destination / name
        if f.is_symlink() or not f.resolve().is_relative_to(destination):
            raise ValueError("unexpected file path")
        original = f.read_text(encoding="utf-8")
        src = original
        if name == "odoo/service/db.py":
            start = src.index("    if not odoo.tools.config['dbfilter']", src.index("def list_dbs("))
            end = src.index("def list_db_incompatible", start)
            src = src[:start] + "    return [_erp_single_database()]\n\n" + src[end:]
        elif name == "odoo/cli/server.py":
            start = src.index("    for db_name in config['db_name']:", src.index("def main("))
            end = src.index('    stop = config["stop_after_init"]', start)
            src = src[:start] + "    _erp_single_database()\n" + src[end:]
        elif name == "odoo/sql_db.py":
            start = src.index("    global _Pool,", src.index("def db_connect("))
            src = (
                src[:start]
                + (
                    "    if to != _erp_single_database() or allow_uri:\n"
                    '        raise PermissionError("database not bound to worker")\n'
                )
                + src[start:]
            )
        else:
            for quote in ("'", '"'):
                src = src.replace(
                    f"db_connect({quote}postgres{quote})", "db_connect(_erp_single_database())"
                )
            src = src.replace(
                "Bus.loop listen imbus on db postgres", "Bus.loop listen imbus on tenant database"
            )
        if src == original:
            raise RuntimeError("no change for " + name)
        src += HELPER
        ast.parse(src, filename=name)
        f.write_text(src, encoding="utf-8")
    return destination
