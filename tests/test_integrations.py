import asyncio
import subprocess
import sys

import pytest

from runbricks import LOCAL, Application, Conflict, FunctionModel, Memory, RetrievalStarter, Team
from runbricks.demo import build


async def test_long_lived_instances_and_teams():
    async with build() as app:
        obj = app.instance("tracking", "user-1")
        await obj.send("track 1042")
        await obj.pause()
        with pytest.raises(Conflict):
            await obj.send("1089")
        await obj.resume()
        assert (await obj.send("1089")).success
        assert len(await obj.history()) == 2
        await obj.archive()
        with pytest.raises(Conflict):
            await obj.resume()
        team = Team(app, ["support", "triage"])
        first = await team.run("refund 1089", key="one")
        assert len(first) == 1
        pending = first[0]
        await app.decide(pending.id, pending.awaiting["digest"], True)
        results = await team.run("refund 1089", key="one")
        assert results[-1].output == "billing"
        parallel = Team(app, ["tracking", "triage"], parallel=True)
        assert len(await parallel.run("1042", key="test")) == 2


async def test_context_and_memory():
    async with Application().use(
        RetrievalStarter(
            "faq",
            FunctionModel(lambda r: r.input["references"][0]["id"]),
            {"shipping": "delivery returns", "funds": "refund payments"},
        )
    ) as app:
        assert (await app.run("faq", "refund")).output == "funds"
        store = Memory(app.storage, LOCAL)
        await store.set("topic", "order")
        assert await store.get("topic") == "order"
        assert (
            await Memory(app.storage, LOCAL.model_copy(update={"subject": "user2"})).get("topic")
            is None
        )
        await store.delete("topic")
        assert await store.get("topic") is None


async def test_grant_revocation():
    async with build() as app:
        pending = await app.run("support", "refund 1042")
        app.current_grants = lambda tenant, subject: {"run"}
        assert (
            await app.decide(pending.id, pending.awaiting["digest"], True)
        ).error == "AccessDenied"


def test_cli(tmp_path):
    import json

    def cli(*args):
        return subprocess.check_output(
            [sys.executable, "-m", "runbricks.cli", *args], cwd=tmp_path, text=True
        )

    cli("init", "hello")
    assert (
        json.loads(cli("--app", "hello.main:app", "run", "hello", "Ada"))["output"] == "Hello, Ada!"
    )
    (tmp_path / "agents.yml").write_text("name: local\nagents:\n  echo:\n    model: local\n")
    assert json.loads(cli("--app", "agents.yml", "run", "echo", "hello"))["output"] == "hello"
    assert "fingerprint" in json.loads(cli("plan"))


def test_auth_websocket_and_approval():
    pytest.importorskip("fastapi")
    import time

    from fastapi.testclient import TestClient

    from runbricks.extras.web import bearer, server

    token = "this-is-only-a-test-token"
    with TestClient(server(build(), bearer(token, LOCAL))) as c:
        assert c.get("/v1/plan").status_code == 401
        c.headers["authorization"] = "Bearer " + token
        assert (
            c.post(
                "/v1/runs", json={"agent": "support", "input": "1042", "tenant": "someone"}
            ).status_code
            == 422
        )
        res = c.post("/v1/runs", json={"agent": "support", "input": "refund 1042"})
        url = "/v1/runs/" + res.json()["id"]
        with c.websocket_connect(url + "/ws") as sock:
            assert sock.receive_json()["name"] == "run.queued"
        for _ in range(50):
            if c.get(url).json()["status"] == "waiting":
                break
            time.sleep(0.01)
        assert "approval.requested" in c.get(url + "/events").text
        assert "1042" not in c.get(url + "/trace").text
        review = c.get(url + "/review").json()
        assert review["arguments"] == {"order": "1042"}
        assert (
            c.post(url + "/decision", json={"approve": False, "digest": review["digest"]}).json()[
                "status"
            ]
            == "cancelled"
        )


async def test_grpc():
    grpc = pytest.importorskip("grpc")
    from runbricks.extras.grpc import client, register

    async with build() as app:
        server = grpc.aio.server()
        register(
            server, app, lambda meta: LOCAL if meta.get("authorization") == "fixture" else None
        )
        port = server.add_insecure_port("127.0.0.1:0")
        await server.start()
        try:
            async with grpc.aio.insecure_channel(f"127.0.0.1:{port}") as channel:
                meta = (("authorization", "fixture"),)
                with pytest.raises(grpc.aio.AioRpcError):
                    await client(channel, "Submit")({"agent": "tracking", "input": "1042"})
                handle = await client(channel, "Submit")(
                    {"agent": "tracking", "input": "1042"}, metadata=meta
                )
                for _ in range(50):
                    result = await client(channel, "Get")(handle, metadata=meta)
                    if result["status"] == "completed":
                        break
                    await asyncio.sleep(0.01)
                assert "Shipped" in result["output"]
        finally:
            await server.stop(0)


async def test_frameworks(monkeypatch):
    pytest.importorskip("google.adk")
    pytest.importorskip("agents")
    pytest.importorskip("pydantic_ai")
    monkeypatch.setenv("PYDANTIC_AI_NO_VERSION_CHECK", "1")
    import agents
    from agents.usage import Usage
    from google.adk.agents import Agent as GAgent
    from google.adk.models.base_llm import BaseLlm
    from google.adk.models.llm_response import LlmResponse
    from google.genai import types
    from openai.types.responses import ResponseOutputMessage, ResponseOutputText
    from pydantic_ai import Agent as PAgent
    from pydantic_ai.messages import ModelResponse, TextPart
    from pydantic_ai.models.function import FunctionModel as PModel

    from runbricks import Agent
    from runbricks.extras.frameworks import GoogleADK, OpenAIAgents, PydanticAI

    agents.set_tracing_disabled(True)

    def pfn(msgs, info):
        return ModelResponse(parts=[TextPart("works")])

    class OModel(agents.Model):
        async def get_response(self, *args, **kwargs):
            out = ResponseOutputMessage(
                id="msg",
                role="assistant",
                type="message",
                status="completed",
                content=[ResponseOutputText(type="output_text", text="works", annotations=[])],
            )
            return agents.ModelResponse(output=[out], usage=Usage(), response_id=None)

        async def stream_response(self, *args, **kwargs):
            raise NotImplementedError

    class GModel(BaseLlm):
        async def generate_content_async(self, llm_request, stream=False):
            yield LlmResponse(content=types.Content(role="model", parts=[types.Part(text="works")]))

    async with Application() as app:
        for i, adapter in enumerate(
            [
                PydanticAI(PAgent(PModel(pfn))),
                OpenAIAgents(agents.Agent(name="test", model=OModel())),
                GoogleADK(GAgent(name="test", model=GModel(model="fake"))),
            ]
        ):
            name = f"adapter{i}"
            app.add(Agent(name, adapter))
            assert (await app.run(name, "hello")).output == "works", name
