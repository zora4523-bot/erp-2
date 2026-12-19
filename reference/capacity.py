"""Sizing hypotheses only. All numerators are explicit, never an SLA."""

from dataclasses import dataclass
from math import ceil, floor


@dataclass(frozen=True)
class Budget:
    postgres_limit: int = 400
    reserved: int = 64
    safe_fraction: float = 0.80
    active_sessions: int = 2 * 3 + 3 + 3 + 3 + 1
    host_gib: float = 64.0
    platform_gib: float = 8.0
    tenant_gib: float = 2.5

    @property
    def sustainable(self):
        pg = floor((self.postgres_limit - self.reserved) * self.safe_fraction / self.active_sessions)
        memory = floor((self.host_gib - self.platform_gib) * self.safe_fraction / self.tenant_gib)
        return min(pg, memory)

    def plan(self, tenants):
        if self.sustainable < 1 or type(tenants) is not int or tenants < 1:
            raise ValueError("invalid capacity")
        groups = ceil(tenants / self.sustainable)
        peak = ceil(tenants / groups)
        return {
            "tenants": tenants,
            "tenant_sessions": tenants * self.active_sessions,
            "one_group_sessions": tenants * self.active_sessions + self.reserved,
            "one_survivor_gib": tenants * self.tenant_gib + self.platform_gib,
            "minimum_groups": groups,
            "peak_tenants_per_group": peak,
            "peak_sessions_per_group": peak * self.active_sessions + self.reserved,
            "survivor_gib_per_group": peak * self.tenant_gib + self.platform_gib,
        }


if __name__ == "__main__":
    import json

    print(json.dumps([Budget().plan(n) for n in (10, 50, 100)], indent=2))
