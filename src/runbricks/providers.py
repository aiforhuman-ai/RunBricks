"""Provider adapters for client-executed tools. Unknown actions fail closed."""

from __future__ import annotations

import json
import os
from typing import Protocol

from .components import ConfigError, invoke
from .types import Call, ModelRequest, Turn


def encode(value):
    return (
        value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, allow_nan=False)
    )


class FunctionModel:
    def __init__(self, fn, *, capabilities=("tools",), version="1"):
        self.fn = fn
        self.capabilities = frozenset(capabilities)
        self.version = version

    async def generate(self, request):
        value = await invoke(self.fn, request)
        return Turn(text=value) if isinstance(value, str) else Turn.model_validate(value)


class Echo:
    capabilities = frozenset()

    async def generate(self, request):
        return Turn(text=encode(request.input))


class Contract(Protocol):
    def request(self, model: str, req: ModelRequest) -> dict: ...
    def parse(self, body: dict) -> Turn: ...


def history(req):
    return [
        {"role": "assistant" if k == "output" else "user", "content": encode(t[k])}
        for t in req.history
        for k in ("input", "output")
    ] + [{"role": "user", "content": encode(req.input)}]


def usage(body):
    usage = body.get("usage") or {}
    return dict(
        input_tokens=usage.get("input_tokens", 0), output_tokens=usage.get("output_tokens", 0)
    )


class Responses:
    url = "https://api.openai.com/v1/responses"
    env = "OPENAI_API_KEY"

    def headers(self, key):
        return {"Authorization": f"Bearer {key}"}

    def request(self, model, req):
        items = history(req)
        for t in req.turns:
            items.extend(t["continuation"])
            items.extend(
                {"type": "function_call_output", "call_id": r["id"], "output": encode(r["value"])}
                for r in t["results"]
            )
        return {
            "model": model,
            "store": False,
            "instructions": req.instructions,
            "input": items,
            "tools": [dict(type="function", strict=False, **t) for t in req.tools],
        }

    def parse(self, body):
        if body.get("status") != "completed":
            raise ValueError("response incomplete")
        text = []
        calls = []
        for item in body["output"]:
            if item["type"] == "message":
                for part in item["content"]:
                    if part["type"] != "output_text":
                        raise ValueError("provider refused")
                    text.append(part["text"])
            elif item["type"] == "function_call":
                if item.get("status", "completed") != "completed":
                    raise ValueError("tool call incomplete")
                calls.append(
                    Call(
                        id=item["call_id"],
                        name=item["name"],
                        arguments=json.loads(item["arguments"]),
                    )
                )
            elif item["type"] != "reasoning":
                raise ValueError("unsupported provider action")
        return Turn(
            text="".join(text),
            calls=calls,
            continuation=body["output"] if calls else None,
            **usage(body),
        )


class Messages:
    url = "https://api.anthropic.com/v1/messages"
    env = "ANTHROPIC_API_KEY"

    def headers(self, key):
        return {"x-api-key": key, "anthropic-version": "2023-06-01"}

    def request(self, model, req):
        messages = history(req)
        for t in req.turns:
            messages.extend(
                [
                    dict(role="assistant", content=t["continuation"]),
                    dict(
                        role="user",
                        content=[
                            dict(
                                type="tool_result", tool_use_id=r["id"], content=encode(r["value"])
                            )
                            for r in t["results"]
                        ],
                    ),
                ]
            )
        return dict(
            model=model,
            system=req.instructions,
            messages=messages,
            max_tokens=2048,
            tools=[
                dict(name=t["name"], description=t["description"], input_schema=t["parameters"])
                for t in req.tools
            ],
        )

    def parse(self, body):
        if body.get("stop_reason") not in ("end_turn", "tool_use", "stop_sequence"):
            raise ValueError("incomplete message")
        blocks = body["content"]
        if any(
            b["type"] not in ("text", "tool_use", "thinking", "redacted_thinking") for b in blocks
        ):
            raise ValueError("unsupported provider action")
        calls = [
            Call(id=b["id"], name=b["name"], arguments=b["input"])
            for b in blocks
            if b["type"] == "tool_use"
        ]
        if bool(calls) != (body["stop_reason"] == "tool_use"):
            raise ValueError("tool state mismatch")
        return Turn(
            text="".join(b["text"] for b in blocks if b["type"] == "text"),
            calls=calls,
            continuation=blocks if calls else None,
            **usage(body),
        )


class Interactions:
    url = "https://generativelanguage.googleapis.com/v1beta/interactions"
    env = "GEMINI_API_KEY"

    def headers(self, key):
        return {"x-goog-api-key": key}

    def request(self, model, req):
        opts = dict(model=model, tools=[dict(type="function", **t) for t in req.tools])
        if req.instructions:
            opts["system_instruction"] = req.instructions
        if req.turns:
            t = req.turns[-1]
            opts["previous_interaction_id"] = t["continuation"]
            opts["input"] = [
                dict(
                    type="function_result",
                    name=r["name"],
                    call_id=r["id"],
                    result=[dict(type="text", text=encode(r["value"]))],
                )
                for r in t["results"]
            ]
        elif req.history:
            opts["input"] = [
                dict(role="model" if x["role"] == "assistant" else "user", content=x["content"])
                for x in history(req)
            ]
        else:
            opts["input"] = encode(req.input)
        return opts

    def parse(self, body):
        if body.get("status") not in ("completed", "requires_action", "requires_input"):
            raise ValueError("incomplete interaction")
        steps = body.get("steps", body.get("outputs", []))
        calls = []
        text = []
        for b in steps:
            if b["type"] == "function_call":
                calls.append(Call(id=b["id"], name=b["name"], arguments=b.get("arguments", {})))
            elif b["type"] == "text":
                text.append(b["text"])
            elif b["type"] == "model_output":
                text.extend(p["text"] for p in b["content"] if p["type"] == "text")
            elif b["type"] not in ("thought", "user_input", "function_result"):
                raise ValueError("unsupported step")
        u = body.get("usage") or {}
        return Turn(
            text="".join(text),
            calls=calls,
            continuation=body["id"] if calls else None,
            input_tokens=u.get("total_input_tokens", 0),
            output_tokens=u.get("total_output_tokens", 0),
        )


class HTTPModel:
    """Supply a custom codec or override only the methods that differ."""

    def __init__(
        self,
        model,
        contract,
        *,
        url=None,
        key_env=None,
        client=None,
        options=None,
        capabilities=("tools",),
        version="1",
    ):
        self.model = model
        self.contract = contract
        self.url = url or contract.url
        self.key_env = key_env or contract.env
        self.options = options or {}
        self.client = client
        self.capabilities = frozenset(capabilities)
        self.version = version

    async def generate(self, request: ModelRequest):
        import httpx

        key = os.getenv(self.key_env)
        if not key:
            raise ConfigError("missing model credential")
        payload = self.contract.request(self.model, request)
        if self.options.keys() & (payload.keys() - {"max_tokens"}):
            raise ConfigError("options cannot replace the request contract")

        async def send(client):
            res = await client.post(
                self.url, json={**payload, **self.options}, headers=self.contract.headers(key)
            )
            res.raise_for_status()
            return self.contract.parse(res.json())

        if self.client:
            return await send(self.client)
        async with httpx.AsyncClient(timeout=60) as c:
            return await send(c)


def resolve(model):
    provider, _, name = model.partition("/")
    contracts = {"openai": Responses, "anthropic": Messages, "gemini": Interactions}
    if not name or provider not in contracts:
        raise ConfigError(f"unregistered provider {model}")
    return HTTPModel(name, contracts[provider]())


class CallAssembler:
    """A codec may use this to collect interleaved streaming argument fragments."""

    def __init__(self, limit=1_048_576):
        self.items = {}
        self.size = 0
        self.limit = limit
        self.closed = False

    def add(self, index, *, call_id=None, name=None, delta=""):
        if self.closed:
            raise ValueError("stream ended")
        self.size += len(delta.encode())
        if self.size > self.limit:
            raise ValueError("tool arguments too large")
        b = self.items.setdefault(index, {"id": None, "name": None, "args": []})
        for k, v in (("id", call_id), ("name", name)):
            if v is not None:
                if b[k] is not None and v != b[k]:
                    raise ValueError("inconsistent stream")
                b[k] = v
        b["args"].append(delta)

    def finish(self, *, completed: bool):
        if self.closed or not completed:
            raise ValueError("incomplete or consumed stream")
        self.closed = True
        return Turn(
            calls=[
                Call(id=b["id"], name=b["name"], arguments=json.loads("".join(b["args"])))
                for _, b in sorted(self.items.items())
            ]
        )


class FallbackModel:
    """Choose among approved models on a first-turn transport failure. Pin subsequent turns."""

    def __init__(self, bindings, *, version="1"):
        from .types import digest, identifier

        if not bindings:
            raise ConfigError("no providers")
        self.bindings = dict(bindings)
        self.capabilities = frozenset.intersection(
            *(frozenset(p.capabilities) for p in bindings.values())
        )
        self.version = digest(
            [
                version,
                [
                    (
                        identifier(k),
                        type(p).__name__,
                        getattr(p, "version", "1"),
                        str(getattr(p, "model", "")),
                        getattr(p, "url", ""),
                        getattr(p, "options", {}),
                    )
                    for k, p in bindings.items()
                ],
            ]
        )

    async def generate(self, request):
        import httpx

        routes = [request.turns[-1]["route"]] if request.turns else list(self.bindings)
        for i, name in enumerate(routes):
            try:
                turn = Turn.model_validate(
                    await self.bindings[name].generate(request.model_copy(deep=True))
                )
                return turn.model_copy(update={"route": name})
            except (
                TimeoutError,
                ConnectionError,
                httpx.TransportError,
                httpx.HTTPStatusError,
            ) as exc:
                if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code not in (
                    429,
                    502,
                    503,
                    504,
                ):
                    raise
                if i == len(routes) - 1:
                    raise
