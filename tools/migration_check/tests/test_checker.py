"""Unit and edge-case tests for tools.migration_check."""

from __future__ import annotations

import io
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.migration_check import (
    EXIT_ERROR,
    EXIT_OK,
    EXIT_ORDER_WARNING,
    EXIT_USAGE_ERROR,
    InputError,
    check_directories,
    format_text,
    main,
)

MIG = Path("apps/server/erp/migrations")


def _put(root: Path, db: str, name: str, content: str) -> Path:
    p = root / MIG / db / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
    return p


class CheckerEdgeCaseTests(unittest.TestCase):
    def test_conflict_and_order_warning_on_same_number_reports_both(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            a, b, c = base / "a", base / "b", base / "c"
            _put(a, "platform", "0003_reminder.sql", "SELECT 1;\n")
            _put(b, "platform", "0003_reminder.sql", "SELECT 2;\n")
            _put(c, "platform", "0003_portal.sql", "SELECT 3;\n")
            report = check_directories([a, b, c])
            self.assertEqual(report["exit_code"], EXIT_ERROR)
            self.assertEqual(len(report["databases"]["platform"]["content_conflicts"]), 1)
            self.assertEqual(len(report["databases"]["platform"]["order_warnings"]), 1)
            text = format_text(report)
            self.assertIn("错误明细（共 1 处）", text)
            self.assertIn("顺序核对提示（共 1 组）", text)

    def test_single_tree_duplicate_number_and_padding_mismatch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tree = Path(tmp) / "merged"
            _put(tree, "biz", "003_alpha.sql", "SELECT 1;\n")
            _put(tree, "biz", "0003_beta.sql", "SELECT 2;\n")
            report = check_directories([tree])
            self.assertEqual(report["exit_code"], EXIT_ORDER_WARNING)
            warn = report["databases"]["biz"]["order_warnings"][0]
            self.assertEqual(warn["number"], 3)
            self.assertEqual(warn["execution_order"], ["0003_beta.sql", "003_alpha.sql"])
            self.assertIn("003", warn["number_display"])
            self.assertIn("0003", warn["number_display"])

    def test_missing_number_prefix_is_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tree = Path(tmp) / "t"
            _put(tree, "platform", "hotfix.sql", "SELECT 1;\n")
            report = check_directories([tree])
            self.assertEqual(report["exit_code"], EXIT_ERROR)
            self.assertEqual(len(report["databases"]["platform"]["invalid_names"]), 1)
            self.assertIn("缺少编号前缀", format_text(report))

    def test_disambiguates_duplicate_basenames_and_handles_missing_subfolder(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            a, b = base / "g1" / "erp", base / "g2" / "erp"
            _put(a, "platform", "0001_init.sql", "SELECT 1;\n")
            _put(b, "platform", "0001_init.sql", "SELECT 1;\n")
            report = check_directories([a, b])
            self.assertEqual(report["exit_code"], EXIT_OK)
            labels = [s["label"] for s in report["sources"]]
            self.assertEqual(len(set(labels)), 2)
            self.assertEqual(report["databases"]["biz"]["entries"], [])

    def test_invalid_inputs_return_usage_error_code(self) -> None:
        buf_out, buf_err = io.StringIO(), io.StringIO()
        self.assertEqual(main([], stdout=buf_out, stderr=buf_err), EXIT_USAGE_ERROR)
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            missing = base / "does_not_exist"
            self.assertEqual(main([str(missing)], stdout=io.StringIO(), stderr=io.StringIO()), EXIT_USAGE_ERROR)

            no_mig = base / "no_migrations"
            no_mig.mkdir()
            self.assertEqual(main([str(no_mig)], stdout=io.StringIO(), stderr=io.StringIO()), EXIT_USAGE_ERROR)

            bad_db = base / "bad_db"
            (bad_db / MIG).mkdir(parents=True)
            (bad_db / MIG / "platform").write_text("not a dir", encoding="utf-8")
            with self.assertRaises(InputError):
                check_directories([bad_db])

            dir_as_sql = base / "dir_as_sql"
            (dir_as_sql / MIG / "platform" / "0001_bad.sql").mkdir(parents=True)
            with self.assertRaises(InputError):
                check_directories([dir_as_sql])

            with self.assertRaises(InputError):
                check_directories([REPO_ROOT], migrations_relpath=base.resolve())

    def test_empty_or_unreadable_tree_cannot_pass(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / MIG / "biz").mkdir(parents=True)
            with self.assertRaises(InputError):
                check_directories([root])
            _put(root, "biz", "0001_init.sql", "SELECT 1;")
            with patch.object(Path, "iterdir", side_effect=PermissionError("无法读取")):
                with self.assertRaises(InputError):
                    check_directories([root])

    def test_explicit_migrations_directory_stays_inside_project(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            project = root / "project"
            other = root / "other"
            _put(project, "biz", "0001_init.sql", "SELECT 1;")
            _put(other, "biz", "0001_init.sql", "SELECT 2;")
            with self.assertRaises(InputError):
                check_directories([project], migrations_relpath=Path("../other") / MIG)
            link = project / MIG / "platform"
            try:
                link.symlink_to(other / MIG / "biz", target_is_directory=True)
            except (OSError, NotImplementedError):
                self.skipTest("该系统不支持创建符号链接")
            with self.assertRaises(InputError):
                check_directories([project])

    def test_direct_directory_entrypoint_works(self) -> None:
        res = subprocess.run(
            [sys.executable, "-B", "tools/migration_check", "tools/migration_check/tests/fixtures/tree_reminder"],
            cwd=REPO_ROOT,
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(res.returncode, EXIT_OK, msg=res.stderr or res.stdout)
        self.assertIn("0001_init.sql", res.stdout)
        self.assertIn("0003_biz_note.sql", res.stdout)


if __name__ == "__main__":
    unittest.main()
