"""Core read-only migration checker and CLI (Python stdlib only)."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import unicodedata
from collections import defaultdict
from pathlib import Path
from typing import Any, Sequence

DATABASES = ("platform", "biz")
DEFAULT_MIGRATIONS_RELPATH = Path("apps/server/erp/migrations")
EXIT_OK, EXIT_ERROR, EXIT_ORDER_WARNING, EXIT_USAGE_ERROR = 0, 1, 2, 3
_NUM_RE = re.compile(r"^(\d+)")


class InputError(ValueError):
    """Raised when an input project directory or SQL file cannot be read."""


def _make_sources(dirs: Sequence[str | os.PathLike[str]]) -> list[dict[str, Any]]:
    if not dirs:
        raise InputError("请至少传入一个工程目录")
    raw = [Path(d).as_posix() for d in dirs]
    shorts = [p if p in (".", "..") else Path(p).name or p for p in raw]
    counts: dict[str, int] = defaultdict(int)
    for s in shorts:
        counts[s] += 1
    seen: dict[str, int] = defaultdict(int)
    sources: list[dict[str, Any]] = []
    for raw_arg, path_str, short in zip(dirs, raw, shorts):
        label = short if counts[short] == 1 else path_str
        seen[label] += 1
        if seen[label] > 1:
            label = f"{label}#{seen[label]}"
        sources.append({"label": label, "path": path_str, "fs_path": Path(raw_arg)})
    return sources


def _scan_source(src: dict[str, Any], rel: Path) -> dict[str, list[tuple[str, str]]]:
    found: dict[str, list[tuple[str, str]]] = {db: [] for db in DATABASES}
    try:
        root = src["fs_path"].resolve(strict=True)
        if not root.is_dir():
            raise InputError(f"工程路径不是目录 {src['path']}")
        migrations = root / rel
        if not migrations.resolve().is_relative_to(root) or not migrations.is_dir():
            raise InputError(f"在 {src['path']} 内找不到迁移目录 {rel.as_posix()}")
        for db in DATABASES:
            folder = migrations / db
            if not folder.exists() and not folder.is_symlink():
                continue
            if not folder.resolve(strict=True).is_relative_to(root) or not folder.is_dir():
                raise InputError(f"迁移目录无效或超出工程范围 {folder}")
            # iterdir 在目录不可读时会报错，避免把扫描失败当成没有差异。
            for path in sorted(folder.iterdir()):
                if not path.name.endswith(".sql"):
                    continue
                if not path.resolve(strict=True).is_relative_to(root) or not path.is_file():
                    raise InputError(f"迁移文件无效或超出工程范围 {path}")
                digest = hashlib.sha256(path.read_bytes()).hexdigest()
                found[db].append((path.name, digest))
    except (OSError, RuntimeError) as exc:
        raise InputError(f"读取工程 {src['path']} 失败，{exc}") from exc
    if not any(found.values()):
        raise InputError(f"在 {src['path']} 的 {rel.as_posix()} 内没有找到 platform 或 biz 迁移脚本")
    return found


def _analyze_db(db: str, by_file: dict[str, list[tuple[str, str]]]) -> dict[str, Any]:
    by_num: dict[int, list[str]] = defaultdict(list)
    parsed: dict[str, tuple[int | None, str]] = {}
    for name in sorted(by_file):
        m = _NUM_RE.match(name)
        num, num_txt = (int(m.group(1)), m.group(1)) if m else (None, "-")
        parsed[name] = (num, num_txt)
        if num is not None:
            by_num[num].append(name)
    order_nums = {n for n, names in by_num.items() if len(names) > 1}
    entries, conflicts, invalid = [], [], []
    for name in sorted(by_file, key=lambda n: (parsed[n][0] is None, parsed[n][0] or 0, n)):
        num, num_txt = parsed[name]
        recs = by_file[name]
        sources = [s for s, _ in recs]
        vmap: dict[str, list[str]] = {}
        for s, digest in recs:
            vmap.setdefault(digest, []).append(s)
        variants = [{"sha256": d, "short_hash": d[:8], "sources": ss} for d, ss in vmap.items()]
        diff_types, labels = [], []
        if len(variants) > 1:
            diff_types.append("content_conflict")
            labels.append("同名不同内容")
            conflicts.append({"db": db, "number": num, "number_text": num_txt, "filename": name, "variants": variants})
        elif len(sources) > 1:
            diff_types.append("same_content")
            labels.append("同名同内容")
        if num is None:
            diff_types.append("missing_number")
            labels.append("缺少编号前缀")
            invalid.append({"db": db, "filename": name, "sources": sources})
        if num in order_nums:
            diff_types.append("order_check")
            labels.append("同库同编号不同文件名")
        if not diff_types:
            diff_types.append("single_source")
            labels.append("单来源")
        entries.append({"db": db, "number": num, "number_text": num_txt, "filename": name, "sources": sources,
                        "variants": variants, "diff_types": diff_types, "diff_label": "；".join(labels)})
    entry_map = {e["filename"]: e for e in entries}
    warnings = []
    for num in sorted(order_nums):
        names = sorted(by_num[num])
        prefixes = sorted({parsed[n][1] for n in names})
        num_disp = prefixes[0] if len(prefixes) == 1 else f"{num} ({'/'.join(prefixes)})"
        warnings.append({"db": db, "number": num, "number_display": num_disp, "execution_order": names,
                         "files": [{"filename": n, "number_text": parsed[n][1], "sources": entry_map[n]["sources"],
                                    "has_content_conflict": len(entry_map[n]["variants"]) > 1} for n in names]})
    return {"db": db, "entries": entries, "content_conflicts": conflicts, "order_warnings": warnings, "invalid_names": invalid}


def check_directories(
    directories: Sequence[str | os.PathLike[str]],
    *,
    migrations_relpath: str | os.PathLike[str] = DEFAULT_MIGRATIONS_RELPATH,
) -> dict[str, Any]:
    rel = Path(migrations_relpath)
    if rel.is_absolute() or ".." in rel.parts:
        raise InputError(f"请使用工程内的相对路径，收到 {migrations_relpath}")
    sources = _make_sources(directories)
    collected: dict[str, dict[str, list[tuple[str, str]]]] = {db: defaultdict(list) for db in DATABASES}
    for src in sources:
        scanned = _scan_source(src, rel)
        for db in DATABASES:
            for filename, digest in scanned[db]:
                collected[db][filename].append((src["label"], digest))
    dbs = {db: _analyze_db(db, collected[db]) for db in DATABASES}
    err_n = sum(len(dbs[db]["content_conflicts"]) + len(dbs[db]["invalid_names"]) for db in DATABASES)
    warn_n = sum(len(dbs[db]["order_warnings"]) for db in DATABASES)
    code = EXIT_ERROR if err_n else (EXIT_ORDER_WARNING if warn_n else EXIT_OK)
    return {
        "sources": [{"label": s["label"], "path": s["path"]} for s in sources],
        "databases": dbs,
        "summary": {"source_count": len(sources), "error_count": err_n, "order_warning_count": warn_n},
        "exit_code": code,
    }


def _w(text: str) -> int:
    return sum(2 if unicodedata.east_asian_width(c) in ("W", "F") else 1 for c in text)


def _pad(text: str, width: int) -> str:
    return text + " " * max(0, width - _w(text))


def format_json(report: dict[str, Any]) -> str:
    return json.dumps(report, ensure_ascii=False, indent=2) + "\n"


def format_text(report: dict[str, Any]) -> str:
    lines = ["检查来源"]
    for s in report["sources"]:
        lines.append(f"  - {s['label']}" if s["label"] == s["path"] else f"  - {s['label']} ({s['path']})")
    headers = ("库", "编号", "文件名", "来源", "差异类型")
    for db in DATABASES:
        lines.extend(["", f"[{db}]"])
        entries = report["databases"][db]["entries"]
        if not entries:
            lines.append("  （无迁移脚本）")
            continue
        rows = [(e["db"], e["number_text"], e["filename"], ", ".join(e["sources"]), e["diff_label"]) for e in entries]
        widths = [max(_w(h), *(_w(r[i]) for r in rows)) for i, h in enumerate(headers)]
        lines.append("  ".join(_pad(h, widths[i]) for i, h in enumerate(headers)).rstrip())
        lines.append("  ".join("-" * w for w in widths))
        for r in rows:
            lines.append("  ".join(_pad(r[i], widths[i]) for i in range(len(headers))).rstrip())
    conflicts = [c for db in DATABASES for c in report["databases"][db]["content_conflicts"]]
    invalids = [x for db in DATABASES for x in report["databases"][db]["invalid_names"]]
    warnings = [w for db in DATABASES for w in report["databases"][db]["order_warnings"]]
    if conflicts or invalids:
        lines.extend(["", f"错误明细（共 {len(conflicts) + len(invalids)} 处）"])
        idx = 1
        for c in conflicts:
            lines.append(f"  {idx}. [{c['db']}] 编号 {c['number_text']} 文件 {c['filename']} 存在 {len(c['variants'])} 份不同内容（同名不同内容）")
            for v in c["variants"]:
                lines.append(f"     - 内容摘要 {v['short_hash']}  来源 {', '.join(v['sources'])}")
            lines.append("     已执行过同名脚本的库不会自动重跑改写后的内容。请先核对已有版本并确认是否需要新增迁移。")
            idx += 1
        for x in invalids:
            lines.append(f"  {idx}. [{x['db']}] 文件 {x['filename']} 缺少数字编号前缀（来源 {', '.join(x['sources'])}）。")
            idx += 1
    if warnings:
        lines.extend(["", f"顺序核对提示（共 {len(warnings)} 组）"])
        for i, w in enumerate(warnings, 1):
            lines.append(f"  {i}. [{w['db']}] 编号 {w['number_display']} 存在 {len(w['files'])} 个不同文件名")
            for f in w["files"]:
                lines.append(f"     - {f['filename']}  来源 {', '.join(f['sources'])}")
            order = " -> ".join(w["execution_order"])
            lines.append(f"     若均未执行，文件名顺序为 {order}。执行记录以完整文件名为准，请核对依赖顺序。")
    s = report["summary"]
    lines.extend(["", f"已检查 {s['source_count']} 个来源，发现 {s['error_count']} 处错误，{s['order_warning_count']} 组顺序核对提示（退出码 {report['exit_code']}）。"])
    return "\n".join(lines) + "\n"


class _Parser(argparse.ArgumentParser):
    def __init__(self, *args: Any, err: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._err = err

    def error(self, message: str) -> None:
        self.print_usage(self._err)
        raise InputError(message)


def main(argv: Sequence[str] | None = None, *, stdout: Any = None, stderr: Any = None) -> int:
    out = sys.stdout if stdout is None else stdout
    err = sys.stderr if stderr is None else stderr
    parser = _Parser(
        prog="python3 -m tools.migration_check",
        description="只读检查多个 ERP 2 工程目录中的 platform / biz SQL 迁移脚本（不连库、不改名、不改 SQL）。",
        err=err,
    )
    parser.add_argument("directories", nargs="+", help="要比较的工程目录（显式传入，读取磁盘上含未提交的 SQL 文件）")
    parser.add_argument("--json", action="store_true", help="以 JSON 格式输出检查结果")
    parser.add_argument("--migrations-dir", default=DEFAULT_MIGRATIONS_RELPATH.as_posix(),
                        help="相对工程目录的迁移路径（默认 apps/server/erp/migrations）")
    try:
        ns = parser.parse_args(argv)
        report = check_directories(ns.directories, migrations_relpath=ns.migrations_dir)
    except InputError as exc:
        print(f"输入错误，{exc}", file=err)
        return EXIT_USAGE_ERROR
    print(format_json(report) if ns.json else format_text(report), end="", file=out)
    return report["exit_code"]


if __name__ == "__main__":
    raise SystemExit(main())
