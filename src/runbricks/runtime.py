"""Recoverable execution boundaries. No model, tool or webhook runs in a DB transaction."""

from __future__ import annotations

import asyncio
import time
import uuid
from contextlib import suppress
from dataclasses import replace

from pydantic import TypeAdapter
from pydantic_core import to_jsonable_python

from .components import AccessDenied, ConfigError, Conflict, invoke
from .types import Call, ModelRequest, Principal, RunContext, RunResult, Turn, digest

FINAL = {"completed", "cancelled", "failed"}


class LeaseLost(Exception):
    pass


def now():
    return time.time()


def clock(tx):
    return tx.clock() if hasattr(tx, "clock") else now()


def new_id():
    return uuid.uuid4().hex


def record(tx, r, status, event, **details):
    r["updated"] = now()
    r["status"] = status
    r["seq"] += 1
    item = dict(
        seq=r["seq"],
        run=r["id"],
        agent=r["agent"],
        release=r["release"],
        name=event,
        timestamp=r["updated"],
        step=r["step"],
        **details,
    )
    r["trace"].append(item)
    tx.put("run", r["id"], r)
    if status in FINAL and r["session_key"]:
        session = tx.get("session", r["session_key"])
        if session and session["active"] == r["id"]:
            if status == "completed":
                session["history"] = (
                    session["history"] + [dict(input=r["input"], output=r["output"])]
                )[-24:]
            session["active"] = None
            tx.put("session", r["session_key"], session)
    return item


def audit(tx, r, action, actor, **attrs):
    tx.put(
        "audit",
        new_id(),
        dict(run=r["id"], agent=r["agent"], at=now(), action=action, actor=actor, **attrs),
    )


def require(p, grant):
    if not p.permits(grant):
        raise AccessDenied(grant)


def visible(tx, id, p):
    r = tx.get("run", id)
    if not r or (p.subject != r["subject"] and not p.permits("runs:manage")):
        raise KeyError("run")
    return r


class Execution:
    def __init__(self, app, r, store, owner):
        self.app, self.r, self.store, self.owner = app, r, store, owner
        self.agent = app.agents[r["agent"]]
        self.tenant = r["tenant"]

    async def change(self, fn):
        def apply(tx):
            current = tx.get("run", self.r["id"])
            at = clock(tx)
            if (
                current["status"] != "running"
                or current["owner"] != self.owner
                or current["lease"] <= at
            ):
                raise LeaseLost()
            self.r["lease"] = at + self.app.lease_seconds
            return fn(tx)

        return await self.store.atomic(self.tenant, apply)

    async def save(self, event, status="running", *, action=None, **details):
        def apply(tx):
            if action:
                audit(tx, self.r, action, self.r["subject"], operation=self.r.get("operation"))
            return record(tx, self.r, status, event, **details)

        item = await self.change(apply)
        await self.app.emit(self.tenant, item)

    async def heartbeat(self):
        while True:
            await asyncio.sleep(self.app.lease_seconds / 3)

            def beat(tx):
                current = tx.get("run", self.r["id"])
                at = clock(tx)
                if (
                    current["status"] != "running"
                    or current["owner"] != self.owner
                    or current["lease"] <= at
                ):
                    return False
                current["lease"] = at + self.app.lease_seconds
                tx.put("run", current["id"], current)
                return True

            if not await self.store.atomic(self.tenant, beat):
                return

    async def run(self):
        beat = asyncio.create_task(self.heartbeat())
        r = self.r
        try:
            async with self.app.registry.session(
                self.tenant, self.app.bindings.get(self.tenant)
            ) as services:
                p = Principal(tenant=self.tenant, subject=r["subject"], grants=r["grants"])
                ctx = RunContext(r["id"], r["agent"], p, r["session"], services)
                while r["status"] == "running":
                    if self.app.current_grants:
                        live = await invoke(self.app.current_grants, p.tenant, p.subject)
                        grants = frozenset(live)
                        if "*" in grants:
                            grants = p.grants
                        elif "*" not in p.grants:
                            grants = grants & p.grants
                        ctx = replace(ctx, principal=p.model_copy(update={"grants": grants}))
                        require(ctx.principal, "run")
                    if r["turns"] and len(r["turns"][-1]["calls"]) > len(r["turns"][-1]["results"]):
                        await self.execute_tool(ctx)
                    else:
                        await self.step(ctx)
        except LeaseLost:
            pass
        except asyncio.CancelledError:
            with suppress(LeaseLost):
                await self.interrupted("worker stopped")
            raise
        except Exception as e:
            with suppress(LeaseLost):
                if r.get("operation"):
                    await self.interrupted("unconfirmed write")
                else:
                    r["error"] = type(e).__name__
                    await self.save("run.failed", "failed", error=r["error"], action="failure")
        finally:
            beat.cancel()
            with suppress(asyncio.CancelledError):
                await beat

    async def interrupted(self, reason):
        r = self.r
        if r.get("operation"):
            r["error"] = "unknown_write_outcome"
            await self.save("tool.uncertain", "review", reason=reason, action="review")
        else:
            await self.save("run.requeued", "queued", reason=reason)

    async def step(self, ctx):
        r, a = self.r, self.agent
        if r["step"] >= a.max_steps:
            raise RuntimeError("step limit")
        req = ModelRequest(
            instructions=a.instructions,
            input=r["input"],
            history=r["history"],
            tools=[t.schema() for t in a.tools],
            turns=r["turns"],
            metadata=dict(run=ctx.run_id, agent=a.name, tenant=ctx.tenant, step=r["step"]),
        )
        if a.context:
            req = ModelRequest.model_validate(
                await invoke(a.context, ctx, req.model_copy(deep=True))
            )
        start = time.perf_counter()
        if a.steps:
            value = r["turns"][-1]["results"][0]["value"] if r["turns"] else r["input"]
            if r["step"] == len(a.steps):
                await self.finish(value)
                return
            turn = Turn(
                calls=[
                    Call(id=str(r["step"]), name=a.steps[r["step"]], arguments=dict(value=value))
                ]
            )
        elif a.loop:
            turn = Turn.model_validate(await invoke(a.loop, ctx, req))
        else:
            model = self.app.provider(r["model"], ctx.tenant)
            async with asyncio.timeout(self.app.model_timeout):
                turn = Turn.model_validate(
                    await self.app.intercept("model", ctx, req, model.generate)
                )
        elapsed = round((time.perf_counter() - start) * 1000, 2)
        r["step"] += 1
        r["tokens"] += turn.input_tokens + turn.output_tokens
        if a.max_tokens is not None and r["tokens"] > a.max_tokens:
            raise RuntimeError("token budget")
        if len(turn.calls) > 32:
            raise ValueError("too many tool calls")
        for call in turn.calls:
            if call.name not in a.tools_by_name:
                raise AccessDenied("unknown tool")
            a.tools_by_name[call.name].args.model_validate(call.arguments, strict=True)
        if turn.calls:
            r["turns"].append({**turn.model_dump(mode="json"), "results": []})
        elif not turn.text:
            raise ValueError("empty model output")
        if not turn.calls:
            value = TypeAdapter(a.output).validate_json(turn.text) if a.output else turn.text
            await self.finish(value, ms=elapsed, route=turn.route)
        else:
            await self.save(
                "workflow.step" if a.steps else "model.response",
                ms=elapsed,
                model=r["model"],
                tokens=r["tokens"],
                calls=len(turn.calls),
                route=turn.route,
            )

    async def finish(self, value, **attrs):
        r = self.r
        if self.agent.output:
            value = TypeAdapter(self.agent.output).validate_python(value)
        r["output"] = to_jsonable_python(value)
        r["history"] = []
        r["turns"] = []
        await self.save("run.completed", "completed", model=r["model"], tokens=r["tokens"], **attrs)

    async def execute_tool(self, ctx):
        r = self.r
        turn = r["turns"][-1]
        idx = len(turn["results"])
        call = Call.model_validate(turn["calls"][idx])
        op = digest([ctx.tenant, r["id"], r["step"], idx, call.model_dump()])
        ctx = replace(ctx, operation_id=op)
        t = self.agent.tools_by_name[call.name]
        for grant in t.permissions:
            require(ctx.principal, grant)
        for check in self.app.policies:
            if await invoke(check, ctx, t, call.model_copy(deep=True)) is not True:
                raise AccessDenied("tool policy")
        # A provider can regenerate the same mutation with a fresh call ID.
        # Match normalized arguments inside this run after policy revalidation.
        if t.effect == "write" and not self.agent.steps:
            signature = digest(t.args.model_validate(call.arguments).model_dump(mode="json"))
            for past in r["turns"]:
                for previous, receipt in zip(past["calls"], past["results"], strict=False):
                    if (
                        previous["name"] == t.name
                        and digest(
                            t.args.model_validate(previous["arguments"]).model_dump(mode="json")
                        )
                        == signature
                    ):
                        turn["results"].append(dict(receipt, id=call.id))
                        await self.save("tool.reused", tool=t.name)
                        return
        if t.approval and r["approved"] != op:
            r["awaiting"] = {"tool": t.name, "digest": op}
            await self.save(
                "approval.requested", "waiting", action="approval_required", tool=t.name
            )
            return
        r["approved"] = None
        if t.effect == "write":
            r["operation"] = op
        await self.save(
            "tool.started", action="write_started" if t.effect == "write" else None, tool=t.name
        )
        start = time.perf_counter()
        for attempt in range(t.retries + 1):
            try:
                value = await t.execute(ctx, call.arguments)
                break
            except (TimeoutError, ConnectionError):
                if attempt == t.retries:
                    raise
                await self.save("tool.retry", tool=t.name, attempt=attempt + 1)
                await asyncio.sleep(min(0.1 * 2**attempt, 2))
        if t.effect == "write":
            # Publish the receipt and the next checkpoint in the same commit.
            digest(value)
        turn["results"].append(dict(id=call.id, name=t.name, value=value))

        def receipt(tx):
            if t.effect == "write":
                audit(tx, r, "write_confirmed", r["subject"], operation=op, receipt=digest(value))
                r["operation"] = None
            return record(
                tx,
                r,
                "running",
                "tool.completed",
                tool=t.name,
                ms=round((time.perf_counter() - start) * 1000, 2),
            )

        try:
            item = await self.change(receipt)
        except Exception:
            if t.effect == "write":
                r["operation"] = op
                turn["results"].pop()
            raise
        await self.app.emit(self.tenant, item)


def capacity(tx, at):
    limit = tx.get("limits", "execution", {}).get("max_running")
    if limit is None:
        return True
    if hasattr(tx, "live_count"):
        return tx.live_count(at) < limit
    running = tx.scan("run", state="running", limit=tx.count("run", state="running"))
    return sum(r["lease"] > at for r in running) < limit


def candidates(tx, at):
    if hasattr(tx, "ready"):
        yield from tx.ready(at)
        return
    for state in ("running", "queued"):
        for r in tx.scan("run", state=state, limit=tx.count("run", state=state), oldest=True):
            if state == "queued" or r["lease"] <= at:
                yield r


def _compatible(app, tenant, r, cache):
    key = (r["agent"], r["model"])
    if key not in cache:
        try:
            cache[key] = app.release(*key, tenant) if r["agent"] in app.agents else None
        except (ConfigError, KeyError):
            cache[key] = None
    return cache[key] == r["release"]


def _claim(tx, app, tenant, worker, run_id, eligible):
    """Claim in one tenant transaction. Return (state, record) for an explicit or next run."""
    at = clock(tx)
    if eligible is not None and tx.get("worker", worker, {}).get("drain"):
        return "idle", None
    if run_id is not None:
        current = tx.get("run", run_id)
        if not current:
            raise KeyError("run")
        if current["status"] != "queued" and not (
            current["status"] == "running" and current["lease"] <= at
        ):
            return "existing", current
        choices = (current,)
    else:
        choices = candidates(tx, at)
    allowed = capacity(tx, at)
    cache = {}
    for header in choices:
        if eligible is not None and not eligible(header):
            continue
        if not _compatible(app, tenant, header, cache):
            if run_id is not None:
                raise Conflict("worker release does not match the pinned run")
            continue
        r = header if run_id is not None else tx.get("run", header["id"])
        if r["status"] == "running" and r.get("operation"):
            # Expiry never authorizes repetition of an unconfirmed external effect.
            r["error"] = "unknown_write_outcome"
            audit(tx, r, "review", "worker", operation=r["operation"])
            record(tx, r, "review", "tool.uncertain")
            return "review", r
        if not allowed:
            return "limited", None
        r["owner"] = new_id()
        r["lease"] = clock(tx) + app.lease_seconds
        r["worker"] = worker
        record(tx, r, "running", "run.claimed", worker=worker)
        return "claimed", r
    return "idle", None


async def claim(app, run_id, tenant, *, worker_id=None, eligible=None):
    return await app.store_for(tenant).atomic(
        tenant, lambda tx: _claim(tx, app, tenant, worker_id or app.worker_id, run_id, eligible)
    )


async def drive(app, run_id, tenant):
    return await resolve_claim(app, tenant, *await claim(app, run_id, tenant))


async def resolve_claim(app, tenant, state, r):
    if state == "claimed":
        store = app.store_for(tenant)
        await Execution(app, r, store, r["owner"]).run()
        return await store.atomic(
            tenant, lambda tx: RunResult.model_validate(tx.get("run", r["id"]))
        )
    if state == "review":
        await app.emit(tenant, r["trace"][-1])
    return RunResult.model_validate(r) if r else None
