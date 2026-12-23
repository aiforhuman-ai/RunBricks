"""Tenant-scoped alerts. Notification delivery is best effort, incidents persist until resolved."""

import time
from dataclasses import dataclass

from .components import invoke
from .runtime import require
from .types import LOCAL, digest, identifier


@dataclass(frozen=True)
class AlertRule:
    name: str
    condition: object
    cooldown: float = 300

    def __post_init__(self):
        identifier(self.name)
        if self.cooldown < 0:
            raise ValueError("negative alert cooldown")


class Alerts:
    def __init__(self, app, *rules, notify=None):
        self.app, self.rules, self.notify = app, rules, notify
        app.on("*")(self.observe)

    async def observe(self, event):
        for rule in self.rules:
            if not await invoke(rule.condition, dict(event)):
                continue
            tenant = event["tenant"]
            key = digest([rule.name, event["agent"], event["release"]])

            def accept(tx, key=key, rule=rule, tenant=tenant):
                old = tx.get("alert", key, {})
                now = time.time()
                send = old.get("status") != "open" or now - old.get("notified", 0) >= rule.cooldown
                item = dict(
                    id=key,
                    rule=rule.name,
                    agent=event["agent"],
                    run=event["run"],
                    tenant=tenant,
                    count=old.get("count", 0) + 1,
                    status="open",
                    last=now,
                    notified=now if send else old["notified"],
                )
                tx.put("alert", key, item)
                return item if send else None

            alert = await self.app.store_for(tenant).atomic(tenant, accept)
            if self.notify and alert:
                await invoke(self.notify, alert)

    async def list(self, *, principal=LOCAL):
        require(principal, "alerts:read")
        return await self.app.store_for(principal.tenant).atomic(
            principal.tenant, lambda tx: tx.scan("alert")
        )

    async def resolve(self, id, *, principal=LOCAL):
        require(principal, "alerts:manage")

        def close(tx):
            item = tx.get("alert", id)
            if not item:
                raise KeyError(id)
            item.update(status="resolved", resolved_by=principal.subject)
            tx.put("alert", id, item)

        await self.app.store_for(principal.tenant).atomic(principal.tenant, close)
