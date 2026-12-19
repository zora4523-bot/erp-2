"""Pure transition rules for the subscription coordinator, with no database credentials."""

from enum import StrEnum


class Phase(StrEnum):
    REQUESTED = "requested"
    PREPARING = "preparing"
    ACTIVE = "active"
    PAUSED = "paused"
    RECOVERING = "recovering"
    CLOSED = "closed"


# The caller serializes by enterprise and consumes each external event once.
_RULES = {
    (Phase.REQUESTED, "start"): Phase.PREPARING,
    (Phase.PREPARING, "ready"): Phase.ACTIVE,
    (Phase.PREPARING, "cancel"): Phase.CLOSED,
    (Phase.ACTIVE, "freeze"): Phase.PAUSED,
    (Phase.PAUSED, "recover"): Phase.RECOVERING,
    (Phase.RECOVERING, "reconciled"): Phase.PAUSED,
    (Phase.PAUSED, "resume"): Phase.ACTIVE,
    (Phase.PAUSED, "close"): Phase.CLOSED,
}


def transition(state, event, *, approved=False):
    target = _RULES.get((state, event))
    if target is None:
        raise ValueError("illegal enterprise transition")
    if target in {Phase.ACTIVE, Phase.CLOSED} or event == "reconciled":
        if approved is not True:
            raise PermissionError("requires verified operational approvals")
    return target
