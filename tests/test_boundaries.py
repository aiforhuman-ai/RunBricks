import pytest

from runbricks import Agent, Application, Call, Conflict, FunctionModel, Turn, tool
from runbricks.demo import build


async def test_repeated_mutation_reuses_receipt():
    writes = []

    @tool(effect="write")
    async def refund(order: int) -> str:
        writes.append(order)
        return "issued"

    def model(request):
        if len(request.turns) < 2:
            return Turn(
                calls=[Call(name="refund", arguments={"order": 7}, id=str(len(request.turns)))]
            )
        return request.turns[-1]["results"][0]["value"]

    async with Application().add(Agent("support", FunctionModel(model), tools=[refund])) as app:
        r = await app.run("support", "hello")
        assert r.output == "issued" and writes == [7]
        assert any(t["name"] == "tool.reused" for t in await app.trace(r.id))


async def test_backpressure():
    async with Application(max_queued=1).add(Agent("a")) as app:
        i = await app.enqueue("a", "1", key="a")
        assert i == await app.enqueue("a", "1", key="a")
        with pytest.raises(Conflict):
            await app.enqueue("a", "2")
        await app.work_once()
        assert (await app.run("a", "3")).success


async def test_k8_reconciliation():
    pytest.importorskip("fastapi")
    import httpx

    from runbricks import LOCAL
    from runbricks.extras.operator import reconcile
    from runbricks.extras.web import server

    async with build() as app:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=server(app, lambda conn: LOCAL)),
            base_url="http://test",
        ) as api:
            obj = {
                "metadata": {"name": "canary", "generation": 1},
                "spec": {
                    "agent": "support",
                    "model": "standard",
                    "candidate": "brief",
                    "percent": 5,
                },
            }
            obj["status"] = await reconcile(api, obj)
            assert obj["status"]["revision"] == 1
            assert (await reconcile(api, obj)) == obj["status"]
            obj["spec"]["percent"] = 20
            new = await reconcile(api, obj)
            assert new["revision"] == 2
            obj["spec"]["percent"] = 25
            assert (await reconcile(api, obj))["phase"] == "Conflict"


async def test_alerts_and_cooldown():
    from runbricks import AlertRule, Alerts

    out = []
    async with build() as app:
        monitor = Alerts(
            app, AlertRule("refund", lambda e: e["name"] == "approval.requested"), notify=out.append
        )
        for _ in range(2):
            await app.run("support", "refund 1089")
        assert len(out) == 1 and (await monitor.list())[0]["count"] == 2
        await monitor.resolve(out[0]["id"])
        assert (await monitor.list())[0]["status"] == "resolved"


async def test_provider_fallback_preserves_continuation():
    from runbricks import FallbackModel
    from runbricks.demo import order_status, respond

    attempts = []

    def primary(request):
        attempts.append(1)
        raise TimeoutError("first route down")

    async with Application().add(
        Agent(
            "a",
            FallbackModel({"primary": FunctionModel(primary), "second": FunctionModel(respond)}),
            tools=[order_status],
        )
    ) as app:
        r = await app.run("a", "1042")
        assert r.success and len(attempts) == 1
        assert (await app.trace(r.id))[-1]["route"] == "second"


async def test_per_tenant_injection_and_override():
    from runbricks import LOCAL, Inject, Workflow

    def value_for(value, store=Inject("store")):
        return store[value]

    app = (
        Application()
        .register("store", {"hello": "default"})
        .add(Workflow("translate", [value_for]))
    )
    p = LOCAL.model_copy(update={"tenant": "es"})
    app.bind("es", services={"store": {"hello": "hola"}})
    async with app:
        async with app.override(services={"store": {"hello": "bonjour"}}) as alternate:
            assert (await alternate.run("translate", "hello")).output == "bonjour"
        assert (await app.run("translate", "hello", principal=p)).output == "hola"
        assert (await app.run("translate", "hello")).output == "default"


async def test_durable_schedule_and_concurrent_tick():
    import asyncio

    from runbricks import Schedules

    async with build() as app:
        timer = Schedules(app)
        await timer.create("weekly", "tracking", "1042", at=10, every=60)
        assert await timer.tick(timestamp=5) == []
        first, second = await asyncio.gather(timer.tick(timestamp=130), timer.tick(timestamp=130))
        assert len(first + second) == 1
        assert len(await app.work_once()) == 1
        assert not await timer.tick(timestamp=185)
        assert len(await timer.tick(timestamp=191)) == 1
        await timer.remove("weekly")
        assert not await timer.tick(timestamp=300)
