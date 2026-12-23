"""Application composition, tenant-aware run API and release pinning."""

from __future__ import annotations

import asyncio
import copy
import logging
from contextlib import asynccontextmanager
from functools import partial

from pydantic import BaseModel, TypeAdapter

from .components import ConfigError, Conflict, Registry, invoke
from .providers import Echo, resolve
from .runtime import FINAL, audit, drive, new_id, now, record, require, visible
from .store import SQLite
from .types import LOCAL, Agent, RunResult, digest, identifier, tool

log = logging.getLogger(__name__)


class Plan(BaseModel):
    name: str
    version: str
    agents: list[dict]
    components: list[dict]
    fingerprint: str

    def export(self):
        return self.model_dump(mode="json")

    def diff(self, other):
        return {
            k: (v, other.export().get(k))
            for k, v in self.export().items()
            if v != other.export().get(k)
        }


class RunHandle:
    def __init__(self, app, id, principal, task=None):
        self.app, self.id, self.principal, self.task = app, id, principal, task

    async def get(self):
        return await self.app.get(self.id, principal=self.principal)

    async def wait(self):
        if self.task:
            await self.task
        while (r := await self.get()).status in ("queued", "running"):
            await asyncio.sleep(0.05)
        return r

    async def trace(self):
        return await self.app.trace(self.id, principal=self.principal)

    async def cancel(self):
        return await self.app.cancel(self.id, principal=self.principal)

    async def events(self, after=0):
        while True:
            r = await self.get()
            for event in await self.trace():
                if event["seq"] > after:
                    after = event["seq"]
                    yield event
            if r.status not in ("queued", "running"):
                break
            await asyncio.sleep(0.05)
        if self.task:
            await self.task


class Application:
    def __init__(
        self,
        name="runbricks",
        *,
        version="1",
        storage=None,
        lease_seconds=30,
        model_timeout=120,
        concurrency=16,
        executor=None,
        max_queued=1024,
        queue_only=False,
    ):
        self.name = identifier(name)
        self.worker_id = new_id()[:12]
        if concurrency < 1 or lease_seconds <= 0:
            raise ConfigError("invalid execution limits")
        self.version = version
        self.storage = storage or SQLite()
        self.registry = Registry()
        self.executor = executor
        self.queue_only = queue_only
        self.concurrency = concurrency
        self.max_queued = max_queued
        self.lease_seconds, self.model_timeout = lease_seconds, model_timeout
        self.gate = asyncio.Semaphore(concurrency)
        self.models = {"local": Echo()}
        self.agents = {}
        self.bindings = {}
        self.stores = {}
        self.routes = {}
        self.listeners = []
        self.policies = []
        self.current_grants = None
        self.middleware = []
        self.tasks = set()
        self.tools = {}

    def instance(self, agent, id, *, principal=LOCAL):
        from .patterns import Instance

        return Instance(self, agent, id, principal)

    def register(self, name, value, **opts):
        self.registry.register(name, value, **opts)
        return self

    def use(self, obj):
        if hasattr(obj, "configure"):
            obj.configure(self)
        elif hasattr(obj, "__component__"):
            self.register(obj.__component__.name, obj)
        elif hasattr(obj, "atomic"):
            self.storage = obj
        else:
            raise ConfigError("use a bundle, component or store")
        return self

    def register_provider(self, name, provider):
        if name in self.models:
            raise ConfigError(f"duplicate provider {name}")
        self.models[name] = provider
        return self

    def bind(self, tenant, *, storage=None, providers=None, services=None):
        if storage:
            self.stores[tenant] = storage
        if providers:
            self.routes[tenant] = dict(providers)
        if services:
            self.bindings[tenant] = dict(services)
        return self

    def store_for(self, tenant):
        return self.stores.get(tenant, self.storage)

    def provider(self, name, tenant):
        if name in self.routes.get(tenant, {}):
            return self.routes[tenant][name]
        if name not in self.models:
            self.models[name] = resolve(name)
        return self.models[name]

    def add(self, agent):
        if agent.name in self.agents:
            raise ConfigError(f"duplicate agent {agent.name}")
        if not isinstance(agent.model, str):
            self.register_provider(agent.name + "-model", agent.model)
            agent = copy.copy(agent)
            agent.model = agent.name + "-model"
        self.agents[agent.name] = agent
        return self

    def agent(self, name=None, **opts):
        def wrap(fn):
            a = Agent(name or fn.__name__, loop=fn, **opts)
            self.add(a)
            return a

        return wrap

    def tool(self, **options):
        def wrap(fn):
            t = tool(fn, **options)
            if t.name in self.tools:
                raise ConfigError("duplicate tool")
            self.tools[t.name] = t
            return t

        return wrap

    def policy(self, fn):
        self.policies.append(fn)
        return fn

    def on(self, event):
        def wrap(fn):
            self.listeners.append((event, fn))
            return fn

        return wrap

    async def emit(self, tenant, event):
        for name, fn in self.listeners:
            if name == "*" or name == event["name"]:
                try:
                    async with asyncio.timeout(2):
                        await invoke(fn, dict(tenant=tenant, **event))
                except Exception:
                    log.warning("event observer failed")

    async def intercept(self, kind, ctx, request, final):
        async def call_at(i, value):
            if i == len(self.middleware):
                return await invoke(final, value)
            return await invoke(self.middleware[i], kind, ctx, value, partial(call_at, i + 1))

        return await call_at(0, request)

    def definition(self, name, model, tenant):
        a = self.agents[name]
        if a.steps or a.loop:
            if model != a.model:
                raise ConfigError("custom loops own their model binding")
            provider = None
        else:
            provider = self.provider(model, tenant)
        if provider is not None:
            missing = (set(a.requirements) | ({"tools"} if a.tools else set())) - set(
                provider.capabilities
            )
            if missing:
                raise ConfigError(f"{name} requires {sorted(missing)}")
        for t in a.tools:
            for dep in t.inject.values():
                if dep not in self.registry.specs and dep not in self.bindings.get(tenant, {}):
                    raise ConfigError(f"missing service {dep}")
        binding = dict(
            adapter=type(provider).__qualname__,
            version=str(getattr(provider, "version", "1")),
            model=getattr(provider, "model", model)
            if isinstance(getattr(provider, "model", None), str)
            else model,
        )
        if hasattr(provider, "contract"):
            binding.update(
                contract=type(provider.contract).__qualname__,
                config=digest([provider.url, provider.options]),
            )
        return dict(
            name=name,
            version=a.version,
            model=model,
            binding=binding,
            steps=a.steps,
            instructions_digest=digest(a.instructions),
            max_steps=a.max_steps,
            max_tokens=a.max_tokens,
            requirements=sorted(a.requirements),
            output=TypeAdapter(a.output).json_schema() if a.output else None,
            tools=[
                dict(
                    name=t.name,
                    version=t.version,
                    schema_digest=digest(t.schema()),
                    effect=t.effect,
                    approval=t.approval,
                    permissions=list(t.permissions),
                    timeout=t.timeout,
                    retries=t.retries,
                )
                for t in a.tools
            ],
        )

    def release(self, name, model, tenant):
        return digest(
            [self.name, self.version, self.registry.plan(), self.definition(name, model, tenant)]
        )

    def plan(self, tenant="local"):
        components = self.registry.plan()
        agents = [self.definition(k, self.agents[k].model, tenant) for k in sorted(self.agents)]
        return Plan(
            name=self.name,
            version=self.version,
            agents=agents,
            components=components,
            fingerprint=digest([self.name, self.version, agents, components]),
        )

    async def enqueue(
        self, agent, input, *, principal=LOCAL, session=None, key=None, fleet=None, model=None
    ):
        require(principal, "run")
        tenant = principal.tenant
        if agent not in self.agents:
            raise KeyError("agent")
        if model:
            require(principal, "models:select")
        if session is not None:
            identifier(session)
        rid = new_id()
        owner = principal.subject
        sid = digest([agent, owner, session]) if session else None
        fingerprint = digest([agent, input, sid, fleet, model])
        request_key = digest([owner, key]) if key else None

        def create(tx):
            if request_key and (existing := tx.get("key", request_key)):
                if existing["fingerprint"] != fingerprint:
                    raise Conflict("idempotency key already used")
                return existing["id"]
            if self.max_queued and tx.count("run", state="queued") >= self.max_queued:
                raise Conflict("tenant backlog full")
            if sid and tx.get("instance", sid, {}).get("status", "ready") != "ready":
                raise Conflict("instance paused or archived")
            prior = tx.get("session", sid) if sid else None
            chosen = model or self.agents[agent].model
            if fleet:
                if model:
                    raise ConfigError("cannot override fleet model")
                f = tx.get("fleet", fleet)
                if not f or agent != f["agent"]:
                    raise KeyError("fleet")
                if f["status"] != "active":
                    raise Conflict("intake paused")
                bucket = int(digest([tenant, agent, sid or rid])[:8], 16) % 100
                chosen = f["candidate"] if bucket < f["percent"] else f["model"]
            if prior:
                if prior["active"]:
                    raise Conflict("session is busy")
                if prior["fleet"] != fleet or model and model != prior["model"]:
                    raise Conflict("session binding mismatch")
                chosen = prior["model"]
            rev = self.release(agent, chosen, tenant)
            if prior and prior["release"] != rev:
                raise Conflict("session needs its original release")
            if sid:
                tx.put(
                    "session",
                    sid,
                    dict(
                        history=prior["history"] if prior else [],
                        model=chosen,
                        release=rev,
                        active=rid,
                        fleet=fleet,
                    ),
                )
            r = dict(
                id=rid,
                agent=agent,
                tenant=tenant,
                subject=owner,
                grants=sorted(principal.grants),
                session=session,
                session_key=sid,
                fleet=fleet,
                history=prior["history"] if prior else [],
                model=chosen,
                release=rev,
                input=input,
                output=None,
                turns=[],
                step=0,
                seq=0,
                tokens=0,
                created=now(),
                operation=None,
                approved=None,
                awaiting=None,
                trace=[],
                error=None,
                lease=0,
            )
            record(tx, r, "queued", "run.queued")
            if request_key:
                tx.put("key", request_key, {"fingerprint": fingerprint, "id": rid})
            return rid

        return await self.store_for(tenant).atomic(tenant, create)

    async def execute(self, id, tenant="local"):
        while True:
            async with self.gate:
                result = await drive(self, id, tenant)
            if result is not None:
                return result
            # Release local capacity while another worker holds the tenant's last slot.
            await asyncio.sleep(0.05)

    async def dispatch(self, id, tenant):
        if self.queue_only:
            return await self.store_for(tenant).atomic(
                tenant, lambda tx: RunResult.model_validate(tx.get("run", id))
            )
        if self.executor:
            return await self.executor.dispatch(self, id, tenant)
        return await self.execute(id, tenant)

    async def submit(self, agent, input, *, principal=LOCAL, **opts):
        rid = await self.enqueue(agent, input, principal=principal, **opts)
        if self.queue_only:
            return RunHandle(self, rid, principal)
        task = asyncio.create_task(self.dispatch(rid, principal.tenant))
        self.tasks.add(task)

        def done(task):
            self.tasks.discard(task)
            if not task.cancelled() and task.exception():
                log.warning("background dispatch failed")

        task.add_done_callback(done)
        return RunHandle(self, rid, principal, task)

    async def run(self, agent, input, **opts):
        return await (await self.submit(agent, input, **opts)).wait()

    def run_sync(self, agent, input, **opts):
        return asyncio.run(self.run(agent, input, **opts))

    async def stream(self, agent, input, **opts):
        handle = await self.submit(agent, input, **opts)
        async for event in handle.events():
            yield event

    async def get(self, id, *, principal=LOCAL):
        return await self.store_for(principal.tenant).atomic(
            principal.tenant, lambda tx: RunResult.model_validate(visible(tx, id, principal))
        )

    async def trace(self, id, *, principal=LOCAL):
        require(principal, "traces:read")
        return await self.store_for(principal.tenant).atomic(
            principal.tenant, lambda tx: visible(tx, id, principal)["trace"]
        )

    async def runs(self, *, principal=LOCAL, limit=50):
        require(principal, "runs:manage")
        return await self.store_for(principal.tenant).atomic(
            principal.tenant,
            lambda tx: [RunResult.model_validate(r) for r in tx.scan("run", limit=limit)],
        )

    async def audit(self, *, principal=LOCAL):
        require(principal, "audit:read")
        return await self.store_for(principal.tenant).atomic(
            principal.tenant, lambda tx: tx.scan("audit")
        )

    async def review(self, id, *, principal=LOCAL):
        require(principal, "approve")

        def load(tx):
            r = tx.get("run", id)
            if not r:
                raise KeyError("run")
            if r["status"] != "waiting":
                raise Conflict("no pending approval")
            turn = r["turns"][-1]
            call = turn["calls"][len(turn["results"])]
            return {**r["awaiting"], "arguments": call["arguments"], "subject": r["subject"]}

        return await self.store_for(principal.tenant).atomic(principal.tenant, load)

    async def decide(self, id, approval_digest, approve, *, principal=LOCAL):
        require(principal, "approve")
        if type(approve) is not bool:
            raise ValueError("a decision must be boolean")

        def apply(tx):
            r = tx.get("run", id)
            if not r:
                raise KeyError("run")
            if r["status"] != "waiting" or approval_digest != r["awaiting"]["digest"]:
                raise Conflict("stale approval")
            r["awaiting"] = None
            r["approved"] = approval_digest if approve else None
            action = "approved" if approve else "denied"
            audit(tx, r, action, principal.subject, operation=approval_digest)
            record(tx, r, "queued" if approve else "cancelled", "approval." + action)
            return RunResult.model_validate(r)

        result = await self.store_for(principal.tenant).atomic(principal.tenant, apply)
        if approve:
            return await self.dispatch(id, principal.tenant)
        return result

    async def reconcile(self, id, receipt, *, principal=LOCAL):
        """A manager confirms an observed write using its external receipt. Never repeats it."""
        require(principal, "reconcile")

        def apply(tx):
            r = tx.get("run", id)
            if not r:
                raise KeyError("run")
            if r["status"] != "review":
                raise Conflict("not under review")
            turn = r["turns"][-1]
            c = turn["calls"][len(turn["results"])]
            turn["results"].append(dict(id=c["id"], name=c["name"], value=receipt))
            audit(
                tx,
                r,
                "reconciled",
                principal.subject,
                operation=r["operation"],
                receipt=digest(receipt),
            )
            r.update(error=None, operation=None)
            record(tx, r, "queued", "tool.reconciled")

        await self.store_for(principal.tenant).atomic(principal.tenant, apply)
        return await self.dispatch(id, principal.tenant)

    async def cancel(self, id, *, principal=LOCAL):
        require(principal, "cancel")

        def apply(tx):
            r = visible(tx, id, principal)
            if r["operation"]:
                raise Conflict("cannot cancel an outstanding write")
            if r["status"] not in FINAL:
                r["awaiting"] = None
                record(tx, r, "cancelled", "run.cancelled")
                audit(tx, r, "cancelled", principal.subject)
            return RunResult.model_validate(r)

        return await self.store_for(principal.tenant).atomic(principal.tenant, apply)

    async def work_once(self, tenant="local", batch=32):
        from .workers import Worker

        return await Worker(self, tenants=[tenant], slots=min(batch, self.concurrency)).run_once(
            batch
        )

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        await self.close()

    async def close(self):
        if self.tasks:
            await asyncio.gather(*list(self.tasks), return_exceptions=True)
        try:
            await self.registry.close()
        finally:
            stores = {id(s): s for s in [self.storage, *self.stores.values()]}
            for s in stores.values():
                await s.close()

    @asynccontextmanager
    async def override(self, *, providers=None, services=None, tenant="local"):
        child = copy.copy(self)
        child.routes = {**self.routes, tenant: {**self.routes.get(tenant, {}), **(providers or {})}}
        child.bindings = {
            **self.bindings,
            tenant: {**self.bindings.get(tenant, {}), **(services or {})},
        }
        child.tasks = set()
        try:
            yield child
        finally:
            if child.tasks:
                await asyncio.gather(*list(child.tasks), return_exceptions=True)
