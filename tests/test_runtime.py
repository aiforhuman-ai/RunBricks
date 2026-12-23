import asyncio
import os
import subprocess
import sys

import pytest

from runbricks import (
    LOCAL,
    AccessDenied,
    Agent,
    Application,
    Call,
    Component,
    ConfigError,
    Conflict,
    Fleet,
    Fleets,
    FunctionModel,
    Inject,
    Postgres,
    Principal,
    SQLite,
    Turn,
    Workflow,
    component,
    evaluate,
    tool,
)
from runbricks.demo import CASES, build


async def test_restart_approval_and_duplicate_decision(tmp_path):
    db = tmp_path / "state.db"
    async with build(SQLite(db)) as app:
        r = await app.run("support", "refund 1042", session="d", key="retry")
        assert r.status == "waiting"
        with pytest.raises(Conflict):
            await app.run("support", "track 1042", session="d")
        with pytest.raises(AccessDenied):
            await app.decide(
                r.id, r.awaiting["digest"], True, principal=Principal(tenant="local", subject="ops")
            )
    async with build(SQLite(db)) as app:
        with pytest.raises(Conflict):
            await app.decide(r.id, "bad", True)
        done = await app.decide(r.id, r.awaiting["digest"], True)
        assert done.success and "receipt" in done.output
        assert (await app.run("support", "refund 1042", session="d", key="retry")).id == r.id
        with pytest.raises(Conflict):
            await app.decide(r.id, r.awaiting["digest"], True)
        with pytest.raises(Conflict):
            await app.run("support", "track 1042", key="retry")
        assert sum(e["action"] == "write_confirmed" for e in await app.audit()) == 1
        assert "1042" not in str(await app.trace(r.id))


async def test_review_and_external_reconciliation():
    effects = []

    @tool(effect="write")
    async def write(value, ctx):
        effects.append(ctx.operation_id)
        raise TimeoutError("external receipt lost")

    async with Application().add(Workflow("job", [write])) as app:
        r = await app.run("job", 1, key="key")
        assert r.status == "review"
        with pytest.raises(Conflict):
            await app.cancel(r.id)
        assert (await app.run("job", 1, key="key")).status == "review"
        assert (await app.reconcile(r.id, "confirmed")).output == "confirmed"
        with pytest.raises(Conflict):
            await app.reconcile(r.id, "stale")
        assert len(effects) == 1


async def test_worker_process_killed_during_write(tmp_path):
    db = tmp_path / "work.db"
    common = """import os, asyncio
from runbricks import Application,Workflow,tool,SQLite
@tool(effect='write')
def post(value,ctx):
    with open('ledger','a') as f:f.write('x')
    os._exit(27)
app=Application(storage=SQLite('work.db'),lease_seconds=.1).add(Workflow('billing',[post]))
"""
    proc = subprocess.run(
        [sys.executable, "-c", common + "asyncio.run(app.run('billing','pay'))"],
        cwd=tmp_path,
        timeout=10,
    )
    assert proc.returncode == 27

    @tool(effect="write")
    def post(value, ctx):
        raise AssertionError("duplicate")

    async with Application(storage=SQLite(db)).add(Workflow("billing", [post])) as app:
        await asyncio.sleep(0.12)
        result = await app.work_once()
        assert result[0].status == "review" and (tmp_path / "ledger").read_text() == "x"
        assert (await app.reconcile(result[0].id, "settled")).success


async def test_parallel_claims(tmp_path):
    await concurrent(SQLite(tmp_path / "pool.db"), SQLite(tmp_path / "pool.db"))


@pytest.mark.skipif(not os.getenv("RUNBRICKS_TEST_POSTGRES"), reason="local pgserver integration")
async def test_postgres(tmp_path):
    import pgserver

    server = pgserver.get_server(tmp_path)
    try:
        await concurrent(Postgres(server.get_uri()), Postgres(server.get_uri()))
    finally:
        server.cleanup()


async def concurrent(first, second):
    writes = []

    @tool(effect="write")
    async def insert(value):
        writes.append(value)
        await asyncio.sleep(0.06)
        return value

    def make(s):
        return Application(storage=s, lease_seconds=0.5).add(Workflow("once", [insert]))

    async with make(first) as app, make(second) as other:
        ids = await asyncio.gather(
            *(client.enqueue("once", 9, key="order") for client in (app, other, app, other))
        )
        assert len(set(ids)) == 1
        await asyncio.gather(*(client.work_once() for client in (app, other)))
        assert writes == [9] and (await app.get(ids[0])).success


async def test_tenant_subject_and_role():
    def p(t, s):
        return Principal(tenant=t, subject=s, grants={"run", "traces:read"})

    async with build() as app:
        a, b = p("a", "user"), p("b", "user")
        x = await app.run("support", "track 1042", principal=a, session="same", key="same")
        y = await app.run("support", "refund 1042", principal=b, session="same", key="same")
        assert x.success and y.error == "AccessDenied"
        for actor in (b, p("a", "other")):
            with pytest.raises(KeyError):
                await app.get(x.id, principal=actor)
            with pytest.raises(KeyError):
                await app.trace(x.id, principal=actor)
        assert not await app.runs()
        with pytest.raises(AccessDenied):
            await app.run("support", "hello", principal=a, model="brief")
        with pytest.raises(AccessDenied):
            await app.trace(x.id, principal=Principal(tenant="a", subject="user"))


async def test_policy_rechecked_after_wait():
    async with build() as app:
        r = await app.run("support", "refund 1042")
        app.policy(lambda *args: False)
        result = await app.decide(r.id, r.awaiting["digest"], True)
        assert result.error == "AccessDenied"
        assert all(x["action"] != "write_started" for x in await app.audit())


async def test_component_injection_lifetimes_and_shutdown():
    created = []

    @component("version", scope="tenant")
    class Info:
        def __init__(self, tenant):
            self.name = tenant

        def start(self):
            created.append(self.name)

        async def dispose(self):
            created.append("closed")

    def identify(value, info=Inject("version")):
        return info.name

    async with Application().use(Info).add(Workflow("who", [identify])) as app:
        assert (await app.run("who", 42)).output == "local"
        await app.run("who", 43)
        assert (
            await app.run("who", 42, principal=LOCAL.model_copy(update={"tenant": "other"}))
        ).output == "other"
        assert created == ["local", "other"]
    assert created == ["local", "other", "closed", "closed"]


def test_registry_rejects_cycle_and_lifetime():
    a = Application()
    a.register("a", Component("a", object, requires={"b": "b"}))
    with pytest.raises(ConfigError):
        a.plan()
    a.register("b", Component("b", object, requires={"a": "a"}))
    with pytest.raises(ConfigError, match="cycle"):
        a.plan()
    b = Application().register("a", object, scope="run").register("b", object, requires={"a": "a"})
    with pytest.raises(ConfigError, match="outlives"):
        b.plan()
    with pytest.raises(ConfigError):
        Application().add(Agent("a", tools=[lambda: 1]))


async def test_canary_rollbacks_and_sessions():
    async with build() as app:
        fleets = Fleets(app)
        f = await fleets.apply(Fleet(name="us", agent="support", model="standard"))
        assert (await app.run("support", "1042", fleet="us", session="stable")).model == "standard"
        await fleets.apply(Fleet(**{**f, "candidate": "brief", "percent": 100}))
        assert (await app.run("support", "1042", fleet="us")).model == "brief"
        assert (await app.run("support", "1042", fleet="us", session="stable")).model == "standard"
        with pytest.raises(Conflict):
            await fleets.rollback("us", 1, expected=1)
        await fleets.rollback("us", 1, expected=2)
        assert (await app.run("support", "1042", fleet="us")).model == "standard"


async def test_evals_and_stream():
    async with build() as app:
        assert (await evaluate(app, "tracking", CASES))["pass_rate"] == 1
        assert (await evaluate(app, "tracking", CASES, model="brief"))["pass_rate"] == 0
        with pytest.raises(ConfigError):
            await evaluate(app, "support", CASES)
        names = [e["name"] async for e in app.stream("support", "1042")]
        assert names[-1] == "run.completed" and names.count("tool.completed") == 1


async def test_release_fencing_and_cancel():
    async with build() as app:
        rid = await app.enqueue("triage", "refund")
        app.version = "2"
        with pytest.raises(Conflict):
            await app.execute(rid)
        assert (await app.cancel(rid)).status == "cancelled"
        assert (await app.execute(rid)).status == "cancelled"


async def test_typed_output_and_strict_args():
    def inc(value: int):
        return value + 1

    app = Application().add(
        Agent("typed", model=FunctionModel(lambda q: "[1,2]"), output=list[int])
    )
    app.add(
        Agent(
            "malformed",
            model=FunctionModel(
                lambda q: Turn(calls=[Call(id="1", name="inc", arguments={"value": "3"})])
            ),
            tools=[inc],
        )
    )
    async with app:
        assert (await app.run("typed", "text")).output == [1, 2]
        assert (await app.run("malformed", 1)).error == "ValidationError"


async def test_simultaneous_wal_bootstrap(tmp_path):
    for n in range(12):
        stores = [SQLite(tmp_path / f"fresh{n}.db") for _ in range(6)]
        visits = []

        def increment(tx, visits=visits):
            visits.append(1)
            cur = tx.get("count", "k", {"value": 0})
            tx.put("count", "k", {"value": cur["value"] + 1})

        try:
            await asyncio.gather(*(s.atomic("local", increment) for s in stores))
            assert len(visits) == 6
            assert await stores[0].atomic("local", lambda tx: tx.get("count", "k")) == {"value": 6}
        finally:
            await asyncio.gather(*(s.close() for s in stores))
