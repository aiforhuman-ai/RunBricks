import hashlib
import json
import os

import httpx
import pytest

from runbricks import (
    LOCAL,
    Agent,
    Application,
    CallAssembler,
    HTTPModel,
    Interactions,
    Messages,
    Responses,
    Workflow,
)
from runbricks.demo import build, order_status


@pytest.mark.parametrize(
    "codec,reply,final,field",
    [
        (
            Responses(),
            dict(
                status="completed",
                output=[
                    dict(
                        type="function_call",
                        name="order_status",
                        arguments='{"order":"1042"}',
                        call_id="tool_a",
                    )
                ],
            ),
            dict(
                status="completed",
                output=[dict(type="message", content=[dict(type="output_text", text="ok")])],
            ),
            "function_call_output",
        ),
        (
            Messages(),
            dict(
                stop_reason="tool_use",
                content=[
                    dict(type="tool_use", name="order_status", input={"order": "1042"}, id="tool_a")
                ],
            ),
            dict(stop_reason="end_turn", content=[dict(type="text", text="ok")]),
            "tool_result",
        ),
        (
            Interactions(),
            dict(
                status="requires_action",
                id="int1",
                steps=[
                    dict(
                        type="function_call",
                        name="order_status",
                        arguments={"order": "1042"},
                        id="tool_a",
                    )
                ],
            ),
            dict(
                status="completed",
                steps=[dict(type="model_output", content=[dict(type="text", text="ok")])],
            ),
            "function_result",
        ),
    ],
)
async def test_provider_transcripts(codec, reply, final, field, monkeypatch):
    seen = []

    def send(request):
        seen.append(json.loads(request.content))
        return httpx.Response(200, json=reply if len(seen) == 1 else final)

    monkeypatch.setenv(codec.env, "fake")
    async with httpx.AsyncClient(transport=httpx.MockTransport(send)) as client:
        provider = HTTPModel("demo", codec, client=client)
        async with Application().add(Agent("orders", provider, tools=[order_status])) as app:
            result = await app.run("orders", "hello")
            assert result.output == "ok"
            assert all(w in str(seen[1]) for w in ("Shipped", "tool_a", field))
            assert "fake" not in str(await app.trace(result.id))


def test_interleaving_partial_calls():
    c = CallAssembler()
    c.add(1, call_id="second", name="foo", delta='{"qty":')
    c.add(0, call_id="first", name="bar", delta="{}")
    c.add(1, delta="3}")
    assert [a.arguments for a in c.finish(completed=True).calls] == [{}, {"qty": 3}]
    with pytest.raises(ValueError):
        c.finish(completed=True)
    with pytest.raises(ValueError):
        CallAssembler().finish(completed=False)


async def test_sandbox():
    w = pytest.importorskip("wasmtime")
    from runbricks.extras.sandbox import wasm_tool

    def make(body):
        code = bytes(w.wat2wasm(body))
        return wasm_tool("calc", code, sha256=hashlib.sha256(code).hexdigest())

    calc = make(
        '(module (func (export "run") (param i64) (result i64) local.get 0 i64.const 2 i64.mul))'
    )
    with pytest.raises(ValueError):
        make('(module (import "os" "write" (func)))')
    loop = make('(module (func (export "run") (param i64) (result i64) (loop br 0) i64.const 0))')
    async with (
        Application().add(Workflow("double", [calc])).add(Workflow("infinite", [loop])) as app
    ):
        assert (await app.run("double", 7)).output == 14
        assert (await app.run("infinite", 7)).status == "failed"


async def test_otel_export():
    pytest.importorskip("opentelemetry.sdk")
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    from runbricks.extras.telemetry import install

    provider = TracerProvider()
    out = InMemorySpanExporter()
    provider.add_span_processor(SimpleSpanProcessor(out))
    async with build() as app:
        install(app, provider)
        r = await app.run("support", "1042")
        spans = out.get_finished_spans()
        assert {s.name for s in spans} == {"model.response", "tool.completed", "run.completed"}
        assert all(s.attributes["runbricks.run"] == r.id for s in spans)


async def test_mcp():
    pytest.importorskip("mcp")
    from runbricks.extras.mcp import server

    async with build() as app:
        read = server(app, LOCAL)
        assert not any(t.name == "invoke_agent" for t in await read.list_tools())
        assert "queued" in str(await read.call_tool("list_workers", {}))
        enabled = server(app, LOCAL, expose=["tracking"])
        result = await enabled.call_tool(
            "invoke_agent", dict(agent="tracking", message="1042", key="one")
        )
        assert "Shipped" in str(result)
        assert "Shipped" not in str(await read.call_tool("list_runs", {}))


@pytest.mark.skipif(not os.getenv("TEMPORAL_CLI"), reason="requires temporal dev server")
async def test_temporal():
    from temporalio.testing import WorkflowEnvironment

    from runbricks.extras.engines import TemporalExecutor

    async with await WorkflowEnvironment.start_local(
        dev_server_existing_path=os.environ["TEMPORAL_CLI"]
    ) as env:
        async with build() as app:
            runner = TemporalExecutor(env.client)
            app.executor = runner
            async with runner.worker(app):
                r = await app.run("support", "refund 1042")
                assert r.status == "waiting"
                assert (await app.decide(r.id, r.awaiting["digest"], True)).success
