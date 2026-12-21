"""Acceptance tests for the pre-merge database migration checker."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
MIGRATIONS_REL = Path("apps/server/erp/migrations")


def _write_sql(tree_root: Path, db: str, filename: str, content: str) -> Path:
    path = tree_root / MIGRATIONS_REL / db / filename
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def _snapshot_tree(root: Path) -> dict[str, bytes]:
    return {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


def _run_cli(*args: str, cwd: Path = REPO_ROOT) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    existing = env.get("PYTHONPATH")
    env["PYTHONPATH"] = (
        f"{REPO_ROOT}{os.pathsep}{existing}" if existing else str(REPO_ROOT)
    )
    return subprocess.run(
        [sys.executable, "-B", "-m", "tools.migration_check", *args],
        cwd=cwd,
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )


class MigrationCheckAcceptanceTests(unittest.TestCase):
    """End-to-end acceptance criteria for Task C."""

    def test_reproduce_three_platform_0003_files_and_identical_0002_and_cross_db_isolation(self) -> None:
        """Reproduce 0003_reminder/bundles/portal order group, identical 0002_devices, and cross-db isolation."""
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            tree_reminder = base / "worktree_reminder"
            tree_bundles = base / "worktree_bundles"
            tree_portal = base / "worktree_portal"

            shared_platform_init = "CREATE TABLE platform_init(id bigint PRIMARY KEY);\n"
            shared_biz_init = "CREATE TABLE biz_init(id bigint PRIMARY KEY);\n"
            shared_devices = "CREATE TABLE devices(id bigint PRIMARY KEY);\n"

            for tree in (tree_reminder, tree_bundles, tree_portal):
                _write_sql(tree, "platform", "0001_init.sql", shared_platform_init)
                _write_sql(tree, "biz", "0001_init.sql", shared_biz_init)

            # Two identical 0002_devices.sql files across two worktrees -> must merge with no false positive.
            _write_sql(tree_reminder, "platform", "0002_devices.sql", shared_devices)
            _write_sql(tree_bundles, "platform", "0002_devices.sql", shared_devices)

            # Three distinct platform 0003_*.sql files -> must produce exactly one order-check group.
            _write_sql(tree_reminder, "platform", "0003_reminder.sql", "CREATE TABLE reminder(id bigint);\n")
            _write_sql(tree_bundles, "platform", "0003_bundles.sql", "CREATE TABLE bundles(id bigint);\n")
            _write_sql(tree_portal, "platform", "0003_portal.sql", "CREATE TABLE portal(id bigint);\n")

            # Same number 0003 in biz -> must NOT interfere with platform 0003.
            _write_sql(tree_reminder, "biz", "0003_biz_note.sql", "CREATE TABLE biz_note(id bigint);\n")

            before = _snapshot_tree(base)

            # Check JSON output for exact structured expectations.
            res_json = _run_cli(
                "--json",
                "worktree_reminder",
                "worktree_bundles",
                "worktree_portal",
                cwd=base,
            )
            self.assertEqual(res_json.returncode, 2, msg=res_json.stderr or res_json.stdout)
            data = json.loads(res_json.stdout)

            self.assertEqual(data["exit_code"], 2)
            self.assertEqual(data["summary"]["error_count"], 0)
            self.assertEqual(data["summary"]["order_warning_count"], 1)

            platform_db = data["databases"]["platform"]
            biz_db = data["databases"]["biz"]

            # 0002_devices.sql merged as identical content, not an error or warning.
            platform_by_name = {e["filename"]: e for e in platform_db["entries"]}
            self.assertEqual(
                platform_by_name["0002_devices.sql"]["sources"],
                ["worktree_reminder", "worktree_bundles"],
            )
            self.assertEqual(platform_by_name["0002_devices.sql"]["diff_types"], ["same_content"])

            # Exactly one order-check group on platform 0003 covering all three files.
            self.assertEqual(len(platform_db["order_warnings"]), 1)
            warning = platform_db["order_warnings"][0]
            self.assertEqual(warning["db"], "platform")
            self.assertEqual(warning["number"], 3)
            self.assertEqual(
                warning["execution_order"],
                ["0003_bundles.sql", "0003_portal.sql", "0003_reminder.sql"],
            )

            # biz has no conflicts and no order warnings despite having 0001_init.sql and 0003_biz_note.sql.
            self.assertEqual(biz_db["content_conflicts"], [])
            self.assertEqual(biz_db["order_warnings"], [])
            biz_by_name = {e["filename"]: e for e in biz_db["entries"]}
            self.assertEqual(biz_by_name["0003_biz_note.sql"]["diff_types"], ["single_source"])

            # Check human-readable text output contains required columns and sections.
            res_text = _run_cli(
                "worktree_reminder",
                "worktree_bundles",
                "worktree_portal",
                cwd=base,
            )
            self.assertEqual(res_text.returncode, 2)
            out = res_text.stdout
            for token in (
                "[platform]",
                "[biz]",
                "库",
                "编号",
                "文件名",
                "来源",
                "差异类型",
                "0002_devices.sql",
                "同名同内容",
                "0003_bundles.sql",
                "0003_portal.sql",
                "0003_reminder.sql",
                "0003_biz_note.sql",
                "同库同编号不同文件名",
                "顺序核对提示（共 1 组）",
            ):
                self.assertIn(token, out)

            # Strictly read-only: checked trees must be byte-for-byte unchanged.
            self.assertEqual(_snapshot_tree(base), before)

    def test_identical_0002_devices_and_cross_db_same_number_exit_zero(self) -> None:
        """Two identical 0002_devices.sql files and cross-db same number must NOT produce false positives."""
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            tree_a = base / "tree_a"
            tree_b = base / "tree_b"

            _write_sql(tree_a, "platform", "0001_init.sql", "SELECT 'platform_init';\n")
            _write_sql(tree_b, "platform", "0001_init.sql", "SELECT 'platform_init';\n")
            _write_sql(tree_a, "platform", "0002_devices.sql", "CREATE TABLE devices(id bigint);\n")
            _write_sql(tree_b, "platform", "0002_devices.sql", "CREATE TABLE devices(id bigint);\n")

            # Different database (biz) reuses numbers 0001 and 0002 with totally different SQL and filenames.
            _write_sql(tree_a, "biz", "0001_init.sql", "SELECT 'biz_init';\n")
            _write_sql(tree_b, "biz", "0001_init.sql", "SELECT 'biz_init';\n")
            _write_sql(tree_a, "biz", "0002_move_and_files.sql", "CREATE TABLE files(id bigint);\n")

            res = _run_cli("--json", "tree_a", "tree_b", cwd=base)
            self.assertEqual(res.returncode, 0, msg=res.stderr or res.stdout)
            data = json.loads(res.stdout)
            self.assertEqual(data["summary"]["error_count"], 0)
            self.assertEqual(data["summary"]["order_warning_count"], 0)
            platform_entries = {e["filename"]: e for e in data["databases"]["platform"]["entries"]}
            self.assertEqual(platform_entries["0002_devices.sql"]["sources"], ["tree_a", "tree_b"])
            self.assertEqual(platform_entries["0002_devices.sql"]["diff_types"], ["same_content"])

    def test_same_filename_different_content_reports_error(self) -> None:
        """Same db + same filename + different content must fail with exit code 1."""
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            tree_a = base / "tree_a"
            tree_b = base / "tree_b"

            _write_sql(tree_a, "platform", "0002_devices.sql", "CREATE TABLE devices(id bigint);\n")
            _write_sql(
                tree_b,
                "platform",
                "0002_devices.sql",
                "CREATE TABLE devices(id bigint, label text);\n",
            )

            res = _run_cli("tree_a", "tree_b", cwd=base)
            self.assertEqual(res.returncode, 1)
            self.assertIn("同名不同内容", res.stdout)
            self.assertIn("0002_devices.sql", res.stdout)
            self.assertIn("tree_a", res.stdout)
            self.assertIn("tree_b", res.stdout)

    def test_reads_uncommitted_on_disk_changes_without_git(self) -> None:
        """Direct disk reads immediately reflect modified or added SQL files with no git repo present."""
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            tree_a = base / "plain_a"
            tree_b = base / "plain_b"

            file_a = _write_sql(tree_a, "biz", "0002_orders.sql", "SELECT 1;\n")
            _write_sql(tree_b, "biz", "0002_orders.sql", "SELECT 1;\n")

            res1 = _run_cli("plain_a", "plain_b", cwd=base)
            self.assertEqual(res1.returncode, 0)

            # Simulate an uncommitted edit directly on disk.
            file_a.write_text("SELECT 2;\n", encoding="utf-8")
            res2 = _run_cli("plain_a", "plain_b", cwd=base)
            self.assertEqual(res2.returncode, 1)
            self.assertIn("同名不同内容", res2.stdout)

    def test_committed_synthetic_fixtures_reproduce_scenario_with_relative_paths(self) -> None:
        """The synthetic fixtures used in README reproduce the expected order warning cleanly."""
        res = _run_cli(
            "tools/migration_check/tests/fixtures/tree_reminder",
            "tools/migration_check/tests/fixtures/tree_bundles",
            "tools/migration_check/tests/fixtures/tree_portal",
            cwd=REPO_ROOT,
        )
        self.assertEqual(res.returncode, 2, msg=res.stderr or res.stdout)
        self.assertIn("0003_bundles.sql", res.stdout)
        self.assertIn("0003_portal.sql", res.stdout)
        self.assertIn("0003_reminder.sql", res.stdout)
        self.assertIn("0002_devices.sql", res.stdout)
        self.assertIn("顺序核对提示（共 1 组）", res.stdout)
        self.assertNotIn(str(REPO_ROOT), res.stdout)


if __name__ == "__main__":
    unittest.main()
