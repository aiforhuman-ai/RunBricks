import asyncio
import os
import sys

import pytest

from runbricks import (
    LOCAL,
    AccessDenied,
    Agent,
    Application,
    Conflict,
    Fleet,
    Fleets,
    FunctionModel,
    Limits,
    Postgres,
    Principal,
    SQLite,
    Worker,
    Workers,
)
from runbricks.demo import build

ACME = LOCAL.model_copy(update={"tenant": "acme"})


async def test_rolling_upgrade_skips_whole_pages(tmp_path):
    path = tmp_path / "rolling.db"
    async with build(SQLite(path)) as old, build(SQLite(path)) as new:
        new.version = "2"
        for _ in range(70):
            first = await old.enqueue("tracking", "1042")
        current = await new.enqueue("tracking", "1089")
        assert [r.id for r in await new.work_once(batch=1)] == [current]
        assert (await Workers(new).snapshot())["queued"] == 70
        with pytest.raises(Conflict):
            await new.execute(first)
        assert (await old.get(first)).status == "queued"
        assert (await old.execute(first)).success


async def test_rotating_tenants_fleet_and_agent_routing():
    async with build() as app:
        for p in (LOCAL, ACME):
            for name in ("east", "west"):
                await Fleets(app, p).apply(Fleet(name=name, agent="support", model="standard"))
            await app.enqueue("tracking", "1042", principal=p)
            await app.enqueue("support", "1042", principal=p, fleet="east")
        local = [await app.enqueue("support", "1042", fleet="west") for _ in range(3)]
        acme = await app.enqueue("support", "1042", principal=ACME, fleet="west")
        worker = Worker(
            app, slots=1, tenants=["local", "acme"], agents=["support"], fleets=["west"]
        )
        assert [r.id for r in await worker.run_once()] == [local[0], acme, *local[1:]]
        assert (await Workers(app).snapshot())["queued"] == 2
        assert (await Workers(app, ACME).snapshot())["queued"] == 2
        assert len(await Worker(app, agents=["tracking"]).run_once()) == 1


@pytest.mark.parametrize("postgres", [False, True])
async def test_capacity_across_replicas_and_inline_runs(tmp_path, postgres):
    if postgres and not os.environ.get("RUNBRICKS_TEST_POSTGRES"):
        pytest.skip("local pgserver integration")
    if postgres:
        import pgserver

        server = pgserver.get_server(tmp_path)

    entered, finish = asyncio.Event(), asyncio.Event()
    seen = []

    async def model(request):
        seen.append(request.input)
        entered.set()
        if request.input != "another tenant":
            await finish.wait()
        return request.input

    def replica():
        store = Postgres(server.get_uri(), pool_size=2) if postgres else SQLite(tmp_path / "cap.db")
        return Application(storage=store).add(Agent("echo", FunctionModel(model)))

    try:
        async with asyncio.timeout(12), replica() as a, replica() as b, replica() as client:
            client.queue_only = True
            admin = Workers(client)
            await admin.configure(Limits(max_running=1))
            with pytest.raises(Conflict):
                await Workers(b).configure(Limits(max_running=3))
            one = await client.submit("echo", "first")
            two = await client.submit("echo", "second")
            assert (await one.get()).status == "queued"
            async with (
                Worker(a, slots=2, poll_seconds=0.02) as w1,
                Worker(b, slots=2, poll_seconds=0.02) as w2,
            ):
                try:
                    await entered.wait()
                    direct = await a.submit("echo", "inline")
                    assert (await b.run("echo", "another tenant", principal=ACME)).success
                    await asyncio.sleep(0.1)
                    stats = await admin.snapshot()
                    assert (stats["active"], stats["queued"]) == (1, 2)
                    assert {w["id"] for w in stats["workers"]} == {w1.id, w2.id}
                    assert sum(w["active"] for w in stats["workers"]) == 1
                    assert seen == ["first", "another tenant"]
                finally:
                    finish.set()
                for h in (one, two, direct):
                    assert (await h.wait()).success
                assert sorted(seen) == ["another tenant", "first", "inline", "second"]
                assert (await admin.snapshot())["active"] == 0
    finally:
        if postgres:
            server.cleanup()


async def test_drain_is_scoped_and_stop_waits_for_completion():
    entered, finish = asyncio.Event(), asyncio.Event()

    async def slow(request):
        if request.input == "hold":
            entered.set()
            await finish.wait()
        return request.input

    async with (
        asyncio.timeout(8),
        Application(queue_only=True).add(Agent("echo", FunctionModel(slow))) as app,
    ):
        admin = Workers(app)
        other = Workers(app, ACME)
        reader = Workers(app, Principal(tenant="local", subject="viewer", grants={"workers:read"}))
        async with Worker(
            app, tenants=["local", "acme"], slots=2, heartbeat_seconds=0.05, poll_seconds=0.01
        ) as w:
            try:
                await app.submit("echo", "hold")
                await entered.wait()
                with pytest.raises(AccessDenied):
                    await reader.set_drain(w.id, True, expected=0)
                await admin.set_drain(w.id, True, expected=0)
                with pytest.raises(Conflict):
                    await admin.set_drain(w.id, False, expected=0)
                pending = await app.submit("echo", "should wait")
                assert (await app.run("echo", "work", principal=ACME)).success
                assert (await pending.get()).status == "queued"
                assert (await reader.snapshot())["workers"][0]["state"] == "draining"
                assert (await other.snapshot())["workers"][0]["state"] == "ready"
                await admin.set_drain(w.id, False, expected=1)
                assert (await pending.wait()).success
                w.stop()
                await asyncio.sleep(0.2)
                assert (await admin.snapshot())["workers"][0]["state"] == "draining"
                later = await app.submit("echo", "later")
            finally:
                finish.set()
        assert (await later.get()).status == "queued"
        assert (await admin.snapshot())["workers"][0]["state"] == "offline"
        with pytest.raises(Conflict):
            await admin.set_drain(w.id, False, expected=2)
        assert {row["action"] for row in await app.audit()} >= {"worker.drain", "worker.resume"}


async def test_queue_only_approval_resumes_via_pull():
    async with build() as app:
        app.queue_only = True
        h = await app.submit("support", "refund 1042")
        (result,) = await app.work_once(batch=1)
        assert result.status == "waiting"
        decided = await app.decide(h.id, result.awaiting["digest"], True)
        assert decided.status == "queued"
        assert (await Workers(app).snapshot())["queued"] == 1
        await app.work_once(batch=1)
        assert (await h.wait()).success


async def test_cli_worker_in_separate_process(tmp_path):
    db = tmp_path / "shared.db"
    async with build(SQLite(db)) as app:
        app.queue_only = True
        first = await app.submit("tracking", "1042", principal=ACME)
        blocked = await app.submit("support", "1042")
        second = await app.submit("tracking", "1089")
        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "runbricks.cli",
            "--db",
            str(db),
            "worker",
            "--tenant",
            "acme",
            "--tenant",
            "local",
            "--slots",
            "2",
            "--agent",
            "tracking",
        )
        try:
            async with asyncio.timeout(10):
                assert (await first.wait()).success
                assert (await second.wait()).success
                assert (await blocked.get()).status == "queued"
                (row,) = (await Workers(app).snapshot())["workers"]
                assert row["slots"] == 2 and row["agents"] == ["tracking"]
                assert row["id"] in str(await first.trace())
        finally:
            if proc.returncode is None:
                proc.terminate()
            await asyncio.wait_for(proc.wait(), 5)
        if sys.platform != "win32":
            assert proc.returncode == 0
            assert (await Workers(app).snapshot())["workers"][0]["state"] == "offline"


async def test_worker_management_api():
    pytest.importorskip("fastapi")
    import httpx

    from runbricks.extras.web import server

    reader = Principal(tenant="local", subject="observer", grants={"workers:read"})
    actors = {"admin": LOCAL, "other": ACME, "read": reader}
    async with build() as app, Worker(app, slots=1) as worker:
        site = server(app, lambda conn: actors[conn.headers["test-user"]])
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=site), base_url="http://test"
        ) as client:
            path = "/v1/workers/" + worker.id + "/drain"
            body = dict(drain=True, revision=0)
            client.headers["test-user"] = "read"
            assert not (await client.get("/v1/workers")).json()["can_manage"]
            assert (await client.post(path, json=body)).status_code == 403
            client.headers["test-user"] = "other"
            assert (await client.post(path, json=body)).status_code == 404
            client.headers["test-user"] = "admin"
            assert (await client.post(path, json=body)).status_code == 200
            assert (await client.post(path, json=body)).status_code == 409
            assert (await client.get("/v1/workers")).json()["workers"][0]["state"] == "drained"
            for bad in (
                dict(max_running=0),
                dict(max_running=True),
                dict(max_running=2, tenant="other"),
            ):
                assert (await client.put("/v1/workers/limits", json=bad)).status_code == 422
            assert (
                await client.put("/v1/workers/limits", json=dict(max_running=2))
            ).status_code == 200


async def test_recover_read_after_process_loss(tmp_path):
    # A worker dies during a read, before a model response is committed.
    script = """import os, asyncio, sys
from runbricks import Application, SQLite, Agent, Worker, FunctionModel
def exit_early(request):
    os._exit(37)
async def main():
    app=Application(storage=SQLite(sys.argv[1]),lease_seconds=.2)
    app.add(Agent("echo",FunctionModel(exit_early)))
    async with Worker(app,heartbeat_seconds=.05,slots=1):
        await asyncio.sleep(10)
asyncio.run(main())
"""
    db = tmp_path / "restart.db"
    async with Application(storage=SQLite(db), queue_only=True).add(
        Agent("echo", FunctionModel(lambda request: request.input))
    ) as app:
        h = await app.submit("echo", "ok")
        proc = await asyncio.create_subprocess_exec(sys.executable, "-c", script, str(db))
        try:
            assert await asyncio.wait_for(proc.wait(), 8) == 37
        finally:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
        await asyncio.sleep(0.25)
        stats = await Workers(app).snapshot()
        assert stats["expired"] == 1 and stats["active"] == 0
        assert stats["workers"][0]["state"] == "offline"
        assert (await Worker(app, slots=1).run_once())[0].output == "ok"
        trace = await h.trace()
        assert len({e["worker"] for e in trace if e["name"] == "run.claimed"}) == 2


async def test_expired_holder_cannot_publish_result():
    called = asyncio.Event()
    resume = asyncio.Event()

    async def block(request):
        called.set()
        await resume.wait()
        return "late result"

    async with asyncio.timeout(5), Application().add(Agent("echo", FunctionModel(block))) as app:
        h = await app.submit("echo", "hold")

        def expire(tx):
            value = tx.get("run", h.id)
            value["lease"] = 0
            tx.put("run", h.id, value)

        try:
            await called.wait()
            await app.storage.atomic("local", expire)
        finally:
            resume.set()
        await h.task
        assert (await h.get()).status == "running"
        assert (await Workers(app).snapshot())["expired"] == 1
        await h.cancel()
