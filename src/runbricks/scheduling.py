"""Durable one-shot and interval schedules driven by a trusted tenant worker."""

from __future__ import annotations

from .components import Conflict
from .runtime import new_id, now, require
from .types import LOCAL, Principal, digest, identifier


class Schedules:
    def __init__(self, app, principal=LOCAL):
        self.app, self.p = app, principal
        self.store = app.store_for(principal.tenant)

    async def create(self, name, agent, input, *, at, every=None, session=None, fleet=None):
        require(self.p, "schedule")
        require(self.p, "run")
        identifier(name)
        if agent not in self.app.agents:
            raise KeyError(agent)
        if every is not None and every < 1:
            raise ValueError("interval must be at least one second")
        if session:
            identifier(session)

        def insert(tx):
            if tx.get("schedule", name):
                raise Conflict("schedule exists")
            tx.put(
                "schedule",
                name,
                dict(
                    name=name,
                    id=new_id(),
                    agent=agent,
                    input=input,
                    due=float(at),
                    every=every,
                    principal=self.p.model_dump(mode="json"),
                    session=session,
                    fleet=fleet,
                    status="enabled",
                ),
            )

        await self.store.atomic(self.p.tenant, insert)

    async def remove(self, name):
        require(self.p, "schedule")

        def delete(tx):
            task = tx.get("schedule", name)
            if not task:
                raise KeyError(name)
            if self.p.subject != task["principal"]["subject"]:
                require(self.p, "runs:manage")
            tx.delete("schedule", name)

        await self.store.atomic(self.p.tenant, delete)

    async def tick(self, *, timestamp=None):
        """Queue a single missed occurrence per schedule. Concurrent schedulers share an idempotency key."""
        require(self.p, "runs:manage")
        current = now() if timestamp is None else timestamp
        due = await self.store.atomic(
            self.p.tenant,
            lambda tx: [
                t for t in tx.scan("schedule", state="enabled", limit=10000) if t["due"] <= current
            ],
        )
        queued = []
        for t in due:
            actor = Principal.model_validate(t["principal"])
            if actor.tenant != self.p.tenant:
                raise Conflict("invalid schedule tenant")
            try:
                rid = await self.app.enqueue(
                    t["agent"],
                    t["input"],
                    principal=actor,
                    session=t["session"],
                    fleet=t["fleet"],
                    key="schedule-" + digest([t["id"], t["due"]]),
                )
            except (Conflict, KeyError):
                continue

            def advance(tx, task=t):
                row = tx.get("schedule", task["name"])
                if not row or row["id"] != task["id"] or row["due"] != task["due"]:
                    return False
                if row["every"]:
                    row["due"] += ((current - row["due"]) // row["every"] + 1) * row["every"]
                else:
                    row["status"] = "completed"
                tx.put("schedule", row["name"], row)
                return True

            if await self.store.atomic(self.p.tenant, advance):
                queued.append(rid)
        return queued
