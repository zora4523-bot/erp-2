"""Deny by default. Shaping a model-visible tool list never grants access to ERP data."""

from types import MappingProxyType

LIMITS = MappingProxyType({"read": 5, "progress": 10, "propose": 1})
TOOL_BUDGET = MappingProxyType(
    {
        "readInventory": "read",
        "readSale": "read",
        "proposeFromImage": "propose",
        "readProposalProgress": "progress",
    }
)


def tool_registry(contract):
    """Check the exact set of agent-visible methods and routes before building any adapters."""
    allowed = {
        ("get", "/inventory"): "readInventory",
        ("get", "/sales/{saleRef}"): "readSale",
        ("post", "/proposals"): "proposeFromImage",
        ("get", "/agent/proposals/{proposalRef}"): "readProposalProgress",
    }
    visible = {}
    for resource, group in contract["paths"].items():
        for verb, operation in group.items():
            exposed = operation.get("x-agent-visible")
            delegated = any("delegated" in row for row in operation["security"])
            if exposed is not delegated:
                raise ValueError("invalid tool credential policy")
            if exposed:
                visible[(verb, resource)] = operation["operationId"]
    if visible != allowed or set(visible.values()) != set(TOOL_BUDGET):
        raise ValueError("review tool allowlist before enabling the worker")
    return MappingProxyType({name: route for route, name in visible.items()})


def project_progress(record):
    """Pass through only the documented non-content fields. Validate on the API boundary first."""
    return {
        name: record[name] for name in ("proposalRef", "status", "revision", "expiresAt", "lineCount")
    }
