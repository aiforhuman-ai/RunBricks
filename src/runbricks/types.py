"""Provider and tool contracts. All execution state crossing a checkpoint is JSON."""

from __future__ import annotations

import asyncio
import hashlib
import inspect
import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol, get_type_hints

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, create_model, model_validator
from pydantic_core import to_jsonable_python

from .components import ConfigError, Inject, Services


def digest(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()


def identifier(name):
    if not isinstance(name, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,95}", name):
        raise ConfigError(f"invalid identifier {name!r}")
    return name


class Principal(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    tenant: str = Field(min_length=1, max_length=128)
    subject: str = Field(min_length=1, max_length=200)
    grants: frozenset[str] = frozenset()

    def permits(self, action):
        return "*" in self.grants or action in self.grants


LOCAL = Principal(tenant="local", subject="developer", grants={"*"})


class Call(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=1, max_length=256)
    name: str
    arguments: dict[str, Any]


class Turn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = ""
    calls: list[Call] = Field(default_factory=list)
    continuation: Any = None
    route: str | None = None
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def unique_calls(self):
        if len({c.id for c in self.calls}) != len(self.calls):
            raise ValueError("duplicate tool call id")
        return self


class ModelRequest(BaseModel):
    instructions: str
    input: Any
    history: list[dict]
    tools: list[dict]
    turns: list[dict]
    metadata: dict = Field(default_factory=dict)


class ModelProvider(Protocol):
    capabilities: frozenset[str]

    async def generate(self, request: ModelRequest) -> Turn: ...


class RunResult(BaseModel):
    id: str
    agent: str
    status: str
    output: Any = None
    error: str | None = None
    model: str
    release: str
    step: int
    created: float
    updated: float
    tokens: int
    awaiting: dict | None = None
    session: str | None = None
    fleet: str | None = None

    @property
    def success(self):
        return self.status == "completed"


@dataclass(frozen=True)
class RunContext:
    run_id: str
    agent: str
    principal: Principal
    session: str | None
    services: Services
    operation_id: str = ""

    @property
    def tenant(self):
        return self.principal.tenant


@dataclass
class Tool:
    fn: Callable
    name: str
    description: str = ""
    permissions: tuple[str, ...] = ()
    effect: Literal["read", "write"] = "read"
    approval: bool = False
    timeout: float = 30
    retries: int = 0
    version: str = "1"

    def __post_init__(self):
        identifier(self.name)
        if self.effect not in ("read", "write") or (self.effect == "write" and self.retries):
            raise ConfigError("only read tools support automatic retries")
        if self.timeout <= 0 or self.retries < 0:
            raise ConfigError("invalid timeout or retries")
        hints = get_type_hints(self.fn)
        fields = {}
        self.inject = {}
        self.context = False
        for k, p in inspect.signature(self.fn).parameters.items():
            if k == "ctx":
                self.context = True
            elif isinstance(p.default, Inject):
                self.inject[k] = p.default.name
            elif p.kind in (p.VAR_KEYWORD, p.VAR_POSITIONAL, p.POSITIONAL_ONLY):
                raise ConfigError("use named parameters for tools")
            else:
                fields[k] = (hints.get(k, Any), ... if p.default is p.empty else p.default)
        self.args = create_model(
            self.name + "Input", __config__=ConfigDict(extra="forbid", strict=True), **fields
        )
        self.result = TypeAdapter(hints.get("return", Any))

    def schema(self):
        return dict(
            name=self.name, description=self.description, parameters=self.args.model_json_schema()
        )

    async def execute(self, ctx, arguments):
        data = self.args.model_validate(arguments, strict=True)
        kwargs = {k: getattr(data, k) for k in type(data).model_fields}
        if self.context:
            kwargs["ctx"] = ctx
        for k, v in self.inject.items():
            kwargs[k] = await ctx.services.get(v)
        async with asyncio.timeout(self.timeout):
            if inspect.iscoroutinefunction(self.fn):
                value = await self.fn(**kwargs)
            else:
                value = await asyncio.to_thread(self.fn, **kwargs)
                if inspect.isawaitable(value):
                    value = await value
        return to_jsonable_python(self.result.validate_python(value, strict=True))


def tool(fn=None, *, name=None, description=None, **options):
    def wrap(func):
        return Tool(
            func, name or func.__name__, description or inspect.getdoc(func) or "", **options
        )

    return wrap(fn) if fn else wrap


@dataclass
class Agent:
    name: str
    model: Any = "local"
    instructions: str = ""
    tools: list = field(default_factory=list)
    max_steps: int = 12
    max_tokens: int | None = None
    output: Any = None
    requirements: set = field(default_factory=set)
    version: str = "1"
    context: Callable | None = None
    loop: Callable | None = None
    tools_by_name: dict = field(init=False, repr=False)
    steps: list = field(default_factory=list)

    def __post_init__(self):
        identifier(self.name)
        if self.max_steps < 1:
            raise ConfigError("max_steps must be positive")
        self.tools = [t if isinstance(t, Tool) else tool(t) for t in self.tools]
        self.tools_by_name = {t.name: t for t in self.tools}
        if len(self.tools_by_name) != len(self.tools):
            raise ConfigError("duplicate tool name")

    async def run(self, input, **opts):
        from .app import Application

        async with Application().add(self) as app:
            return await app.run(self.name, input, **opts)


class Workflow(Agent):
    """A deterministic sequence. Step functions receive the previous value as 'value'."""

    def __init__(self, name, steps, **kw):
        seq = [t if isinstance(t, Tool) else tool(t) for t in steps]
        if len({t.name for t in seq}) < len(seq):
            raise ConfigError("workflow step names must be unique")
        if not seq:
            raise ConfigError("workflow needs at least one step")
        super().__init__(
            name,
            model="workflow",
            tools=list({t.name: t for t in seq}.values()),
            steps=[s.name for s in seq],
            max_steps=len(seq) + 1,
            **kw,
        )
