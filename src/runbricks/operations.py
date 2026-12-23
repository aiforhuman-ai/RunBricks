"""Fleet configuration uses compare-and-swap to reject stale operator actions."""

from __future__ import annotations

import time
from collections.abc import Callable

from pydantic import BaseModel, Field, model_validator

from .components import ConfigError, Conflict, invoke
from .runtime import new_id, require
from .types import LOCAL, identifier


class Fleet(BaseModel):
    name: str
    agent: str
    model: str
    candidate: str | None = None
    percent: int = Field(default=0, ge=0, le=100)
    paused: bool = False
    revision: int = 0

    @model_validator(mode="after")
    def valid(self):
        identifier(self.name)
        if self.percent and not self.candidate:
            raise ValueError("missing candidate")
        if self.model == self.candidate:
            raise ValueError("candidate already active")
        return self


class Fleets:
    def __init__(self, app, principal=LOCAL):
        self.app, self.p = app, principal

    async def list(self):
        require(self.p, "fleets:read")
        return await self.app.store_for(self.p.tenant).atomic(
            self.p.tenant, lambda tx: tx.scan("fleet")
        )

    async def get(self, name):
        require(self.p, "fleets:read")
        fleet = await self.app.store_for(self.p.tenant).atomic(
            self.p.tenant, lambda tx: tx.get("fleet", identifier(name))
        )
        if not fleet:
            raise KeyError(name)
        return fleet

    async def remove(self, name, expected):
        require(self.p, "fleets:write")
        identifier(name)

        def change(tx):
            old = tx.get("fleet", name)
            if not old:
                raise KeyError(name)
            if old["revision"] != expected:
                raise Conflict("stale fleet revision")
            tx.put("fleet_history", f"{name}/{expected}", old)
            tx.put("fleet_generation", name, {"last": expected})
            tx.delete("fleet", name)
            tx.put(
                "audit",
                new_id(),
                dict(
                    actor=self.p.subject,
                    action="fleet.remove",
                    target=name,
                    revision=expected,
                    at=time.time(),
                ),
            )
            return {"removed": name}

        return await self.app.store_for(self.p.tenant).atomic(self.p.tenant, change)

    async def apply(self, fleet: Fleet):
        require(self.p, "fleets:write")
        f = Fleet.model_validate(fleet.model_dump())
        tenant = self.p.tenant
        for binding in (f.model, f.candidate):
            if binding:
                self.app.definition(f.agent, binding, tenant)

        def change(tx):
            old = tx.get("fleet", f.name)
            if (old or {}).get("revision", 0) != f.revision:
                raise Conflict("stale fleet revision")
            if old and old["agent"] != f.agent:
                raise ConfigError("cannot change fleet agent")
            rev = f.revision or tx.get("fleet_generation", f.name, {}).get("last", 0)
            new = dict(f.model_dump(), revision=rev + 1, status="paused" if f.paused else "active")
            if old:
                tx.put("fleet_history", f"{f.name}/{f.revision}", old)
            tx.put("fleet", f.name, new)
            tx.put(
                "audit",
                new_id(),
                dict(
                    actor=self.p.subject,
                    action="fleet.apply",
                    at=time.time(),
                    target=f.name,
                    revision=new["revision"],
                ),
            )
            return new

        return await self.app.store_for(tenant).atomic(tenant, change)

    async def rollback(self, name, revision, *, expected):
        require(self.p, "fleets:write")
        identifier(name)
        old = await self.app.store_for(self.p.tenant).atomic(
            self.p.tenant, lambda tx: tx.get("fleet_history", f"{name}/{revision}")
        )
        if not old:
            raise KeyError(name)
        return await self.apply(Fleet.model_validate(dict(old, revision=expected)))


class Case(BaseModel):
    input: object
    expected: object


async def evaluate(
    app, agent, cases, *, model=None, principal=LOCAL, scorer: Callable | None = None
):
    """Run approved fixtures only. Only an explicitly substituted fixture app may have write tools."""
    require(principal, "eval")
    a = app.agents[agent]
    if a.loop or any(t.effect == "write" for t in a.tools):
        raise ConfigError("use a separate read-only fixture agent")
    rows = []
    for c in cases:
        result = await app.run(agent, c.input, model=model, principal=principal)
        passed = result.success and (
            await invoke(scorer, result.output, c.expected)
            if scorer
            else result.output == c.expected
        )
        rows.append(
            dict(
                run=result.id,
                passed=bool(passed),
                tokens=result.tokens,
                seconds=result.updated - result.created,
            )
        )
    if not rows:
        raise ValueError("supply evaluation cases")
    return {
        "count": len(rows),
        "pass_rate": sum(r["passed"] for r in rows) / len(rows),
        "rows": rows,
    }
