"""Multi-tenant pull workers and tenant-scoped operational controls."""

from __future__ import annotations

import asyncio
import logging
import math
import time
from collections import Counter

from pydantic import BaseModel, ConfigDict, Field

from .components import ConfigError, Conflict
from .runtime import claim, clock, new_id, require, resolve_claim
from .scheduling import Schedules
from .types import LOCAL, Principal, identifier

log = logging.getLogger(__name__)


class Limits(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    max_running: int | None = Field(default=None, ge=1)
    revision: int = Field(default=0, ge=0)


class Workers:
    """The bound principal selects a single trusted tenant for every operation."""

    def __init__(self, app, principal=LOCAL):
        self.principal = principal
        self.store = app.store_for(principal.tenant)

    async def snapshot(self):
        require(self.principal, "workers:read")

        def inspect(tx):
            at = clock(tx)
            if hasattr(tx, "queue_stats"):
                stats = tx.queue_stats()
            else:
                stats = {}
                for state in ("queued", "running", "waiting", "review"):
                    row = tx.scan("run", state=state, oldest=True, limit=1)
                    if row:
                        stats[state] = (tx.count("run", state=state), row[0]["updated"])
            running = stats.get("running", (0,))[0]
            if hasattr(tx, "active_counts"):
                counts = tx.active_counts(at)
            else:
                records = tx.scan("run", state="running", limit=running)
                counts = Counter(r.get("worker") for r in records if r["lease"] > at)
            active = sum(counts.values())
            rows = []
            for row in tx.scan("worker", limit=1000):
                n = counts.get(row["id"], 0)
                if row["expires"] <= at:
                    state = "offline"
                elif row["drain"] or row["retiring"]:
                    state = "draining" if n else "drained"
                else:
                    state = "ready"
                rows.append({**row, "state": state, "active": n})
            rows.sort(key=lambda w: (w["state"] == "offline", w["id"]))
            return dict(
                workers=rows,
                limits=tx.get("limits", "execution", Limits().model_dump()),
                queued=stats.get("queued", (0,))[0],
                active=active,
                expired=running - active,
                waiting=stats.get("waiting", (0,))[0],
                review=stats.get("review", (0,))[0],
                oldest_seconds=max(0.0, at - stats.get("queued", (0, at))[1]),
                timestamp=at,
            )

        return await self.store.atomic(self.principal.tenant, inspect)

    async def configure(self, limits: Limits):
        require(self.principal, "workers:manage")
        limits = Limits.model_validate(limits.model_dump())

        def update(tx):
            old = tx.get("limits", "execution", {})
            if old.get("revision", 0) != limits.revision:
                raise Conflict("stale execution limits")
            new = dict(max_running=limits.max_running, revision=limits.revision + 1)
            tx.put("limits", "execution", new)
            tx.put(
                "audit",
                new_id(),
                dict(
                    action="workers.limit",
                    actor=self.principal.subject,
                    target="tenant",
                    at=clock(tx),
                    **new,
                ),
            )
            return new

        return await self.store.atomic(self.principal.tenant, update)

    async def set_drain(self, worker_id: str, drain: bool, *, expected: int):
        require(self.principal, "workers:manage")
        identifier(worker_id)
        if type(drain) is not bool:
            raise ValueError("drain must be boolean")

        def update(tx):
            row = tx.get("worker", worker_id)
            if not row:
                raise KeyError("worker")
            if row["revision"] != expected or row["expires"] <= clock(tx) or row["retiring"]:
                raise Conflict("stale or offline worker")
            row.update(drain=drain, revision=expected + 1)
            tx.put("worker", worker_id, row)
            tx.put(
                "audit",
                new_id(),
                dict(
                    action="worker.drain" if drain else "worker.resume",
                    actor=self.principal.subject,
                    target=worker_id,
                    at=clock(tx),
                    revision=row["revision"],
                ),
            )
            return row

        return await self.store.atomic(self.principal.tenant, update)


class Worker:
    """Poll only the assigned tenants and fleets. Slots refill as jobs finish."""

    def __init__(
        self,
        app,
        *,
        tenants=("local",),
        slots=None,
        fleets=None,
        agents=None,
        poll_seconds=0.25,
        heartbeat_seconds=5,
        schedules=False,
    ):
        if isinstance(tenants, str) or isinstance(fleets, str) or isinstance(agents, str):
            raise ConfigError("pass a sequence of names")
        self.tenants = tuple(dict.fromkeys(tenants))
        for t in self.tenants:
            Principal(tenant=t, subject="worker")
        self.app = app
        self.slots = app.concurrency if slots is None else slots
        self.fleets = None if fleets is None else frozenset(identifier(f) for f in fleets)
        self.agents = None if agents is None else frozenset(identifier(a) for a in agents)
        if self.agents is not None and self.agents - app.agents.keys():
            raise ConfigError("unknown worker agent")
        if (
            not self.tenants
            or type(self.slots) is not int
            or self.slots < 1
            or self.slots > app.concurrency
            or not all(math.isfinite(n) and n > 0 for n in (poll_seconds, heartbeat_seconds))
        ):
            raise ConfigError("invalid worker capacity, timings or tenants")
        self.poll_seconds = poll_seconds
        self.heartbeat_seconds = heartbeat_seconds
        self.schedules = schedules
        self.id = new_id()[:16]
        self._next = 0
        self._locks = {t: asyncio.Lock() for t in self.tenants}
        self._idle_until = {}
        self._stop = asyncio.Event()
        self._finished = asyncio.Event()
        self._ready = asyncio.Event()
        self._task = None

    def _eligible(self, r):
        return (
            not self._stop.is_set()
            and (self.fleets is None or r.get("fleet") in self.fleets)
            and (self.agents is None or r["agent"] in self.agents)
        )

    async def _step(self, *, resilient=False):
        # Advance before yielding so concurrent lanes prefer different tenants.
        start = self._next
        self._next = (start + 1) % len(self.tenants)
        for offset in range(len(self.tenants)):
            if self._stop.is_set():
                break
            tenant = self.tenants[(start + offset) % len(self.tenants)]
            try:
                async with self.app.gate:
                    # Share an empty poll between slots. Claims already serialize per tenant
                    # in the database. Only hold this local lock for the short claim itself.
                    async with self._locks[tenant]:
                        if resilient and self._idle_until.get(tenant, 0) > time.monotonic():
                            continue
                        state, row = await claim(
                            self.app, None, tenant, worker_id=self.id, eligible=self._eligible
                        )
                        if row is None:
                            self._idle_until[tenant] = time.monotonic() + self.poll_seconds
                            continue
                    try:
                        result = await resolve_claim(self.app, tenant, state, row)
                    finally:
                        self._idle_until.pop(tenant, None)
            except Exception as exc:
                if not resilient:
                    raise
                log.warning("worker dispatch failed (%s)", type(exc).__name__)
                continue
            if result is not None:
                return result
        return None

    async def run_once(self, batch=32):
        if batch < 1:
            raise ValueError("batch must be positive")
        done = []
        while len(done) < batch:
            take = min(self.slots, batch - len(done))
            wave = await asyncio.gather(*(self._step() for _ in range(take)))
            finished = [r for r in wave if r is not None]
            done.extend(finished)
            if len(finished) < take:
                break
        return done

    async def _publish(self, tenant, *, offline=False):
        def beat(tx):
            at = clock(tx)
            old = tx.get("worker", self.id, {})
            row = dict(
                id=self.id,
                version=self.app.version,
                slots=self.slots,
                agents=sorted(self.app.agents if self.agents is None else self.agents),
                fleets=sorted(self.fleets) if self.fleets is not None else None,
                revision=old.get("revision", 0),
                drain=old.get("drain", False),
                retiring=self._stop.is_set(),
                seen=at,
                expires=at if offline else at + 3 * self.heartbeat_seconds,
            )
            tx.put("worker", self.id, row)

        await self.app.store_for(tenant).atomic(tenant, beat)

    async def _sleep(self, seconds, *, retiring=False):
        try:
            await asyncio.wait_for((self._finished if retiring else self._stop).wait(), seconds)
        except TimeoutError:
            pass

    async def _lane(self):
        while not self._stop.is_set():
            if await self._step(resilient=True) is None:
                await self._sleep(self.poll_seconds)

    async def _admin(self, tenant):
        while not self._finished.is_set():
            retiring = self._stop.is_set()
            try:
                await self._publish(tenant)
            except Exception as exc:
                log.warning("worker heartbeat failed (%s)", type(exc).__name__)
            await self._sleep(self.heartbeat_seconds, retiring=retiring)

    async def _schedule(self, tenant):
        scheduler = Schedules(self.app, LOCAL.model_copy(update={"tenant": tenant}))
        while not self._stop.is_set():
            try:
                await scheduler.tick()
            except Exception as exc:
                log.warning("schedule tick failed (%s)", type(exc).__name__)
            await self._sleep(min(1, self.heartbeat_seconds))

    async def _lanes(self):
        try:
            async with asyncio.TaskGroup() as tg:
                for _ in range(self.slots):
                    tg.create_task(self._lane())
        finally:
            self._finished.set()

    def stop(self):
        """Stop new claims. Await serve() for current calls to finish."""
        self._stop.set()

    async def serve(self):
        if self._ready.is_set():
            raise RuntimeError("worker is single use")
        try:
            await asyncio.gather(*(self._publish(t) for t in self.tenants))
            self._ready.set()
            async with asyncio.TaskGroup() as tg:
                for tenant in self.tenants:
                    tg.create_task(self._admin(tenant))
                    if self.schedules:
                        tg.create_task(self._schedule(tenant))
                tg.create_task(self._lanes())
        finally:
            self._stop.set()
            await asyncio.gather(
                *(self._publish(t, offline=True) for t in self.tenants), return_exceptions=True
            )

    async def __aenter__(self):
        self._task = asyncio.create_task(self.serve())
        ready = asyncio.create_task(self._ready.wait())
        try:
            await asyncio.wait((self._task, ready), return_when=asyncio.FIRST_COMPLETED)
            if self._task.done():
                await self._task
            return self
        finally:
            ready.cancel()

    async def __aexit__(self, *exc):
        self.stop()
        await self._task
