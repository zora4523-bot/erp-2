"""Executable examples for reviewers. Never use them as an authorization service or ledger."""

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal


@dataclass(frozen=True)
class Switch:
    """Evidence to be collected by an independent controller before cutover."""

    old_ingress_closed: bool
    work_paused: bool
    old_host_fenced: bool
    old_login_revoked: bool
    old_sessions_drained: bool
    old_storage_and_egress_revoked: bool
    authoritative_primary: bool
    objects_available: bool
    reconciliation_checked: bool

    def may_activate(self, previous_fence, proposed_fence):
        return all(value is True for value in vars(self).values()) and (
            type(previous_fence) is type(proposed_fence) is int
            and 0 < previous_fence < proposed_fence
        )


def open_day(posting_date: date, today: date, lock_dates):
    """Conservative base policy for stock and accounting actions. No implicit date shifts."""
    if posting_date != today or any(posting_date <= lock for lock in lock_dates if lock is not None):
        raise ValueError("LOCKED_OR_BACKDATED")
    return posting_date


def split_cents(amount, weights):
    """Integer cents. Deterministic highest remainder, breaking ties by row number."""
    if (
        type(amount) is not int
        or not weights
        or any(type(w) is not int or w < 0 for w in weights)
        or not sum(weights)
    ):
        raise ValueError("NEEDS_REVIEW")
    total = sum(weights)
    quotients = [divmod(abs(amount) * w, total) for w in weights]
    result = [q for q, _ in quotients]
    order = sorted(range(len(result)), key=lambda i: (-quotients[i][1], i))
    for i in order[: abs(amount) - sum(result)]:
        result[i] += 1
    return [v if amount >= 0 else -v for v in result]


def single_receipt(units, delivered, estimated, variance, charges):
    """A single source and one sale. In cents. Multiple sources need AVCO replay."""
    if any(type(x) is not int for x in [units, delivered, estimated, variance, charges]) or (
        units <= 0
        or delivered < 0
        or delivered > units
        or min(estimated, charges, estimated + variance) < 0
    ):
        raise ValueError("NEEDS_REVIEW")

    def sold(value):
        return int(
            (Decimal(value) * delivered / units).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
        )

    final = estimated + variance + charges
    change = sold(final) - sold(estimated)
    return {
        "sold": sold(final),
        "ending": final - sold(final),
        "sold_delta": change,
        "ending_delta": variance + charges - change,
    }
