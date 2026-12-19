"""Design-level checks and assertions about recorded clean-room runs."""

import json
import unittest
from dataclasses import fields, replace
from datetime import date, timedelta
from pathlib import Path

from reference.capacity import Budget
from reference.operations import Switch, open_day, single_receipt, split_cents

ROOT = Path(__file__).resolve().parents[1]


def evidence(name):
    return json.loads((ROOT / "examples" / (name + ".json")).read_text())


class OperatingRules(unittest.TestCase):
    def test_fence_fails_closed(self):
        proofs = Switch(**{f.name: True for f in fields(Switch)})
        self.assertTrue(proofs.may_activate(4, 5))
        self.assertFalse(proofs.may_activate(4, 4))
        self.assertFalse(proofs.may_activate(4, 3))
        for f in fields(proofs):
            with self.subTest(missing=f.name):
                self.assertFalse(replace(proofs, **{f.name: False}).may_activate(4, 5))
                self.assertFalse(replace(proofs, **{f.name: None}).may_activate(4, 5))

    def test_capacity(self):
        b = Budget()
        self.assertEqual(16, b.sustainable)
        self.assertEqual(1, b.plan(16)["minimum_groups"])
        self.assertEqual(2, b.plan(17)["minimum_groups"])
        self.assertEqual([b.plan(n) for n in [10, 50, 100]], evidence("capacity"))
        self.assertEqual([1, 4, 7], [r["minimum_groups"] for r in evidence("capacity")])
        self.assertEqual(8, replace(b, tenant_gib=5).sustainable)
        with self.assertRaises(ValueError):
            b.plan(0)

    def test_variance_and_fees(self):
        self.assertEqual(
            single_receipt(10, 2, 5000, 1000, 500),
            {"sold": 1300, "ending": 5200, "sold_delta": 300, "ending_delta": 1200},
        )
        for qty in range(1, 25):
            for sold in range(qty + 1):
                for diff in [1000, -400, -3, 0, 1]:
                    r = single_receipt(qty, sold, 5000, diff, 7)
                    self.assertEqual(r["sold"] + r["ending"], 5000 + diff + 7)
                    self.assertEqual(r["sold_delta"] + r["ending_delta"], diff + 7)
        with self.assertRaises(ValueError):
            single_receipt(10, 11, 5000, 1000, 0)

    def test_largest_remainder(self):
        self.assertEqual([34, 33, 33], split_cents(100, [1, 1, 1]))
        self.assertEqual([-1, -2, 0], split_cents(-3, [3, 4, 0]))
        self.assertEqual([0, 0, 1], split_cents(1, [1, 1, 3]))
        with self.assertRaises(ValueError):
            split_cents(500, [0, 0])

    def test_locks(self):
        today = date(2026, 12, 19)
        then = today - timedelta(days=1)
        self.assertEqual(today, open_day(today, today, [None, then]))
        for locks, action in [
            ([None, today], today),
            ([then], then),
            ([], then),
            ([], today + timedelta(days=1)),
        ]:
            with self.assertRaises(ValueError):
                open_day(action, today, locks)

    def test_recorded_odoo_trial(self):
        record = evidence("odoo19-evidence")
        for db, other in [("lab_a", "lab_b"), ("lab_b", "lab_a")]:
            self.assertEqual(set(record[db]["denied"]), {other, "postgres", "template1"})
            self.assertEqual(0, record[db]["other_database_notifications"])
            self.assertEqual(set(record[db]["local_channels"]), {"imbus", "cron_trigger"})
            self.assertTrue(
                record[db]["dispatcher_called"] and record[db]["mismatched_configuration_denied"]
            )
        v = record["value"]
        self.assertEqual(
            [50, 140, 119, 200, 207], [row["inventory_value"] for row in v["inventory_steps"]]
        )
        self.assertEqual(
            (21, 7, 24, 10),
            (v["delivery_value"], v["return_value"], v["net_sales"], v["realized_margin"]),
        )
        self.assertEqual(0, sum(v["posted_balances_by_type"].values()))
        self.assertEqual(
            v["receipts"] - v["delivery_value"] + v["return_value"], v["closing"]["debit"]
        )

    def test_recorded_wal_trial(self):
        result = evidence("postgres-recovery")
        self.assertTrue(
            result["object_match"] and result["backup_verified"] and result["manual_promotion"]
        )
        self.assertEqual(["ok_after"], result["difference_for_review"])
        self.assertEqual(0, result["replayed_commands"])
        self.assertGreater(result["next_sequence"], 1)
        self.assertGreater(result["next_business_number"], result["rejected_reused_number"])
        self.assertEqual(3, result["tenant_b_updates"])
        self.assertEqual(2, result["original_acks_visible_after_promotion"])


if __name__ == "__main__":
    unittest.main()
