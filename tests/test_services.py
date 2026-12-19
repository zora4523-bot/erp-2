import json
import unittest
from copy import deepcopy
from pathlib import Path

from apps.agent_worker.policy import project_progress, tool_registry
from apps.control.lifecycle import Phase, transition

ROOT = Path(__file__).resolve().parents[1]
SPEC = json.loads((ROOT / "docs/static/openapi/erp.json").read_text())


class ServiceChecks(unittest.TestCase):
    def test_enterprise_needs_explicit_reopening(self):
        ready = transition(Phase.REQUESTED, "start")
        with self.assertRaises(PermissionError):
            transition(ready, "ready")
        active = transition(ready, "ready", approved=True)
        hold = transition(active, "freeze")
        restore = transition(hold, "recover")
        with self.assertRaises(ValueError):
            transition(restore, "resume", approved=True)
        paused = transition(restore, "reconciled", approved=True)
        self.assertEqual(paused, Phase.PAUSED)
        closed = transition(paused, "close", approved=True)
        with self.assertRaises(ValueError):
            transition(closed, "resume", approved=True)

    def test_registry_fails_on_drift(self):
        self.assertEqual(len(tool_registry(SPEC)), 4)
        changed = deepcopy(SPEC)
        route = changed["paths"]["/proposals/{proposalRef}/confirm"]["post"]
        route["x-agent-visible"] = True
        with self.assertRaises(ValueError):
            tool_registry(changed)
        route["security"].append({"delegated": []})
        with self.assertRaises(ValueError):
            tool_registry(changed)

    def test_agent_gets_no_asset_or_price(self):
        safe = dict(
            proposalRef="prop_001",
            status="ready",
            revision=2,
            expiresAt="2026-12-19T14:00:00Z",
            lineCount=1,
        )
        self.assertEqual(
            safe, project_progress(dict(safe, unitPrice="25", label="ignored", assetRef="hidden"))
        )

    def test_recorded_store_rules(self):
        data = json.loads((ROOT / "examples/odoo19-evidence.json").read_text())
        for name in ("east", "west"):
            r = data["value"]["store_directory"][name]
            self.assertEqual([name], r["visible"])
            for field in ("other", "member_list", "create", "write", "delete"):
                self.assertIs(r[field + "_forbidden"], True)
