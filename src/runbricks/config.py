"""Declarative files bind only to explicitly supplied tools and supported providers."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field

from .app import Application
from .providers import HTTPModel, Interactions, Messages, Responses
from .types import Agent


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Binding(Settings):
    api: Literal["openai", "anthropic", "gemini"]
    model: str
    url: str | None = None
    key_env: str | None = None
    options: dict = Field(default_factory=dict)
    version: str = "1"


class Definition(Settings):
    model: str = "local"
    instructions: str = ""
    tools: list[str] = Field(default_factory=list)
    max_steps: int = Field(default=12, gt=0)
    max_tokens: int | None = Field(default=None, gt=0)
    version: str = "1"


class Manifest(Settings):
    name: str
    version: str = "1"
    providers: dict[str, Binding] = Field(default_factory=dict)
    agents: dict[str, Definition]


def load_config(path, *, tools=None, storage=None):
    raw = Path(path).read_text()
    cfg = Manifest.model_validate(
        json.loads(raw) if str(path).endswith(".json") else yaml.safe_load(raw)
    )
    app = Application(cfg.name, version=cfg.version, storage=storage)
    codecs = {"openai": Responses, "anthropic": Messages, "gemini": Interactions}
    for name, b in cfg.providers.items():
        app.register_provider(
            name, HTTPModel(contract=codecs[b.api](), **b.model_dump(exclude={"api"}))
        )
    for name, a in cfg.agents.items():
        app.add(
            Agent(
                name, tools=[(tools or {})[t] for t in a.tools], **a.model_dump(exclude={"tools"})
            )
        )
    app.plan()
    return app
