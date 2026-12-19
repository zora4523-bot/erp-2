"""Prepare a new pinned Odoo/OCA source tree. Never execute the archives."""

import argparse
import hashlib
import json
import re
import shutil
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path

SOURCES = {
    "odoo-19": ("odoo/odoo", "od19"),
    "queue": ("OCA/queue", "queue"),
    "stock-logistics-workflow": ("OCA/stock-logistics-workflow", "stock-logistics-workflow"),
    "reporting-engine": ("OCA/reporting-engine", "reporting-engine"),
    "server-tools": ("OCA/server-tools", "server-tools"),
}


def main():
    if sys.version_info < (3, 12):
        raise SystemExit("Python 3.12+ required")
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("output", type=Path, help="previously unused path")
    cli.add_argument("--archives", type=Path, help="use local .tar.gz archives only")
    opts = cli.parse_args()
    settings = json.loads(Path(__file__).with_name("sources.json").read_text())
    dest = opts.output.absolute()
    if dest.exists() or dest.is_symlink():
        raise SystemExit("Use a new output folder")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="sources-", dir=dest.parent) as temp:
        stage = Path(temp)
        result = stage / "source"
        result.mkdir()
        for name, (repo, folder) in SOURCES.items():
            item = settings[name]
            rev = item["commit"]
            url = f"https://codeload.github.com/{repo}/tar.gz/{rev}"
            if (
                item["repo"] != repo
                or not re.fullmatch("[0-9a-f]{40}", rev)
                or item["archive"] != url
            ):
                raise ValueError("Unexpected source data for " + name)
            print(repo, rev, flush=True)
            archive = (opts.archives or stage) / (name.replace("odoo-", "odoo") + ".tar.gz")
            if not opts.archives:
                with urllib.request.urlopen(url, timeout=180) as stream, archive.open("xb") as target:
                    shutil.copyfileobj(stream, target)
            with archive.open("rb") as data:
                if hashlib.file_digest(data, "sha256").hexdigest() != item["sha256"]:
                    raise ValueError(
                        "Unexpected archive hash. Inspect upstream commit and packaging first."
                    )
            raw = stage / name
            raw.mkdir()
            with tarfile.open(archive, "r:gz") as bag:
                bag.extractall(raw, filter="data")
            children = list(raw.iterdir())
            if len(children) != 1 or children[0].is_symlink() or not children[0].is_dir():
                raise ValueError("Invalid source archive")
            children[0].rename(result / folder)
        result.rename(dest)


if __name__ == "__main__":
    main()
