"""Executable specification, kept out of runtime imports.

All identities and confirmations in this file are synthetic. No token is signed,
no remote model is called, and the dictionaries do not implement SQL transactions.
"""

import hashlib
import json
import unicodedata
from copy import deepcopy
from datetime import datetime, timezone
from decimal import ROUND_HALF_UP, localcontext
from decimal import Decimal as D


def check(ok, error):
    if not ok:
        raise ValueError(error)


def canonical(data):
    """Canonical snapshot v1. Fields are closed, string amounts have explicit scales."""

    def tidy(x):
        if isinstance(x, str):
            return unicodedata.normalize("NFC", x)
        if type(x) in (int, bool) or x is None:
            return x
        if isinstance(x, list):
            return [tidy(v) for v in x]
        if isinstance(x, dict):
            check(all(k.isascii() for k in x), "SCHEMA")
            return {k: tidy(v) for k, v in x.items()}
        raise ValueError("NO_FLOAT")

    return json.dumps(
        tidy(data), ensure_ascii=False, allow_nan=False, separators=(",", ":"), sort_keys=True
    ).encode("utf-8")


def digest(data):
    return hashlib.sha256(canonical(data)).hexdigest()


def cents(n):
    return D(n).quantize(D("0.01"), rounding=ROUND_HALF_UP)


def quote(line):
    """One CNY line, discount in the entered price basis. Half-up to cents."""
    with localcontext() as ctx:
        ctx.prec = 48
        count, price, rate, discount = (
            D(line[k]) for k in ("quantity", "unitPrice", "taxRate", "discount")
        )
        check(count > 0 and price >= 0 and D(0) <= rate <= 1 and discount >= 0, "INVALID_INPUT")
        base = count * price - discount
        check(base >= 0, "INVALID_INPUT")
        # One percentage tax, Odoo round_per_line. First round the entered
        # basis. Never round a third independent gross amount.
        base = cents(base)
        if line["taxMode"] == "inclusive":
            total = base
            tax = cents(base * rate / (1 + rate))
            untaxed = total - tax
        else:
            check(line["taxMode"] == "exclusive", "INVALID_INPUT")
            untaxed = cents(base)
            tax = cents(base * rate)
            total = untaxed + tax
        residual = total - untaxed - tax
        check(residual == 0 and total < D("1000000000000"), "AMOUNT_CHANGED")
        return {
            k: format(x, ".2f")
            for k, x in [("untaxed", untaxed), ("tax", tax), ("rounding", residual), ("total", total)]
        }


def verify_snapshot(view, binding, expected_lines):
    rows = view["lines"]
    ids = [line["sourceLine"] for line in rows]
    check(rows and ids == sorted(expected_lines) and len(ids) == len(set(ids)), "LINES_MISMATCH")
    for line in rows:
        x, y, w, h = line["box"]
        check(0 <= x < w <= view["imageWidth"] and 0 <= y < h <= view["imageHeight"], "INVALID_INPUT")
        check(line["review"] == "matched", "PENDING_REVIEW")
        check(all(line[k] == value for k, value in quote(line).items()), "AMOUNT_CHANGED")
    for k in ["untaxed", "tax", "total", "discount", "rounding"]:
        check(sum(D(line[k]) for line in rows) == D(view[k]), "AMOUNT_CHANGED")
    data = {k: v for k, v in view.items() if k != "digest"}
    check(view["digest"] == digest({"v": 1, "binding": binding, "snapshot": data}), "AMOUNT_CHANGED")


def principal(tenant="org_a", actor="member_a"):
    return {
        "tenant": tenant,
        "actor": actor,
        "session": "session_a",
        "authVersion": 2,
        "epoch": "epoch_001",
        "aud": "employee",
        "active": True,
    }


def bind(p):
    return {k: p[k] for k in ("tenant", "actor", "session", "authVersion", "epoch")}


def accept_asset(p, owner):
    check(p["active"] and p["aud"] == "employee" and bind(p) == owner, "NOT_FOUND")


def progress(view):
    """An allowlist. Do not pass through extracted text or prices."""
    return {
        **{k: view[k] for k in ("proposalRef", "revision", "expiresAt", "status")},
        "lineCount": len(view.get("lines", [])),
    }


def allow_stock(p, task, sku, warehouse):
    check(p["active"] and p["aud"] == "delegated" and bind(p) == task["binding"], "NOT_ALLOWED")
    check(task["tool"] == "readInventory" and (sku, warehouse) in task["choices"], "NOT_ALLOWED")
    check(task["remaining"] > 0, "TASK_EXCEEDED")
    task["remaining"] -= 1


class ConfirmationModel:
    """Sequential oracle for acceptance tests. Presence verification below is a stand-in."""

    def __init__(self, actor, view, *, source_ids=(1,)):
        self.source_ids = tuple(source_ids)
        self.owner = bind(actor)
        self.view = deepcopy(view)
        self.allowed = True
        self.epoch = actor["epoch"]
        self.receipt = self.fingerprint = self.key = None
        self.current_price_version = view["priceRevision"]
        self.used_proof = False
        self.created = 0
        self.current_revision = view["revision"]

    def confirm(self, p, key, version, body, *, now, verified_presence=True):
        check(p["active"] and p["aud"] == "employee" and self.allowed, "NOT_ALLOWED")
        check(p["epoch"] == self.epoch, "EPOCH_CHANGED")
        check(bind(p) == self.owner, "NOT_ALLOWED")
        fp = digest(
            dict(
                binding=bind(p),
                intent=body["intent"],
                proposal=self.view["proposalRef"],
                version=version,
                snapshot=body["digest"],
            )
        )
        if self.receipt:
            check(key == self.key and fp == self.fingerprint, "REPLAY_MISMATCH")
            return deepcopy(self.receipt)
        check(self.current_revision == version, "REVISION_CHANGED")
        check(
            body["intent"] == "create_sales_draft" and self.view["status"] == "ready",
            "PENDING_REVIEW",
        )
        check(datetime.fromisoformat(self.view["expiresAt"].replace("Z", "+00:00")) > now, "EXPIRED")
        check(
            self.current_price_version == self.view["priceRevision"]
            and body["digest"] == self.view["digest"],
            "AMOUNT_CHANGED",
        )
        check(
            verified_presence and not self.used_proof and bool(body.get("presenceProof")),
            "PROOF_REQUIRED",
        )
        verify_snapshot(self.view, self.owner, self.source_ids)
        self.receipt = dict(
            proposalRef=self.view["proposalRef"],
            saleRef="order_001",
            state="draft",
            eventRef="event_001",
            commandRef="commit_01",
            epoch=self.epoch,
            createdAt=now.astimezone(timezone.utc).isoformat(),
        )
        self.key, self.fingerprint, self.used_proof = key, fp, True
        self.created += 1
        self.current_revision += 1
        self.view = dict(
            proposalRef=self.view["proposalRef"],
            revision=self.current_revision,
            status="executed",
            expiresAt=self.view["expiresAt"],
            receipt=deepcopy(self.receipt),
        )
        return deepcopy(self.receipt)


class CaptureModel:
    """One immutable asset version. The state represents server records only."""

    def __init__(self, employee, asset, expires_at):
        self.owner = bind(employee)
        self.asset = asset
        self.expires_at = expires_at
        self.fingerprint = None
        self.capture = None
        self.proposal = None
        self.jobs = 0

    def register(self, p, key, request, *, now, allowed):
        accept_asset(p, self.owner)
        check(request["assetRef"] == self.asset and allowed, "NOT_FOUND")
        check(now < self.expires_at, "EXPIRED")
        fp = digest(dict(key=key, request=request))
        if self.capture is not None:
            check(self.fingerprint == fp, "CAPTURE_ALREADY_USED")
            return self.capture
        self.capture = "capture_01"
        self.fingerprint = fp
        return self.capture

    def propose(self, p, capture, *, now, granted_capture):
        check(
            p["active"] and p["aud"] in ("employee", "delegated") and bind(p) == self.owner,
            "NOT_FOUND",
        )
        check(capture and capture == self.capture and capture == granted_capture, "NOT_FOUND")
        check(now < self.expires_at, "EXPIRED")
        if self.proposal is None:
            self.proposal = "proposal_01"
            self.jobs += 1
        return self.proposal
