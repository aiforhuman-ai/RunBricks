"""Public component registry. Discovery never imports an installed plugin."""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from importlib import metadata


async def invoke(fn, *args, **kwargs):
    result = fn(*args, **kwargs)
    return await result if inspect.isawaitable(result) else result


class ConfigError(ValueError):
    pass


class AccessDenied(PermissionError):
    pass


class Conflict(RuntimeError):
    pass


@dataclass(frozen=True)
class Inject:
    name: str


@dataclass(frozen=True)
class Component:
    name: str
    factory: Callable
    scope: str = "application"
    requires: dict[str, str] = field(default_factory=dict)
    version: str = "1"
    capabilities: frozenset[str] = frozenset()


def component(name, *, scope="application", requires=None, version="1", capabilities=()):
    def wrap(factory):
        factory.__component__ = Component(
            name, factory, scope, requires or {}, version, frozenset(capabilities)
        )
        return factory

    return wrap


class Registry:
    """Owns factory products. Instances supplied directly are borrowed from the caller."""

    scopes = {"application": 0, "tenant": 1, "run": 2, "transient": 3}

    def __init__(self):
        self.specs = {}
        self.cache = {}
        self.gates = {}

    def register(self, name, value, **opts):
        if name in self.specs:
            raise ConfigError(f"duplicate component {name}")
        if not isinstance(value, Component):
            spec = getattr(value, "__component__", None)
            if spec is None:
                spec = Component(name, value if opts else (lambda: value), **opts)
                if not opts:
                    self.cache[("borrowed", name)] = value
            value = spec
        if value.scope not in self.scopes or value.name != name:
            raise ConfigError(f"invalid component {name} / {value.scope}")
        self.specs[name] = value
        return self

    def validate(self):
        done = []

        def visit(name, parents):
            if name in parents:
                raise ConfigError("dependency cycle " + " -> ".join([*parents, name]))
            if name not in self.specs:
                raise ConfigError(f"unknown dependency {name}")
            if name in done:
                return
            spec = self.specs[name]
            for ref in spec.requires.values():
                visit(ref, parents + [name])
                if self.scopes[self.specs[ref].scope] > self.scopes[spec.scope] and not (
                    spec.scope == "run" and self.specs[ref].scope == "transient"
                ):
                    raise ConfigError(f"{name} outlives {ref}")
            done.append(name)

        for name in self.specs:
            visit(name, [])
        return done

    def plan(self):
        return [
            {
                "name": name,
                "scope": s.scope,
                "requires": s.requires,
                "version": s.version,
                "capabilities": sorted(s.capabilities),
            }
            for name in self.validate()
            for s in [self.specs[name]]
        ]

    @staticmethod
    def discover():
        return {e.name: e.value for e in metadata.entry_points(group="runbricks.components")}

    def load_trusted(self, name):
        entry = metadata.entry_points(group="runbricks.components", name=name)
        if len(entry) != 1:
            raise ConfigError(f"missing or ambiguous plugin {name}")
        self.register(name, next(iter(entry)).load())

    @asynccontextmanager
    async def session(self, tenant, bindings=None):
        self.validate()
        scope = Services(self, tenant, bindings or {})
        try:
            yield scope
        finally:
            await _close(scope.local.values())

    async def close(self):
        owned = [v for k, v in self.cache.items() if k[0] != "borrowed"]
        self.cache = {k: v for k, v in self.cache.items() if k[0] == "borrowed"}
        self.gates.clear()
        await _close(owned)


async def _close(items):
    errors = []
    for obj in reversed(list(items)):
        for method in ("stop", "dispose", "aclose"):
            if hasattr(obj, method):
                try:
                    await invoke(getattr(obj, method))
                except Exception as exc:
                    errors.append(exc)
    if errors:
        raise ExceptionGroup("component shutdown failed", errors)


class Services:
    def __init__(self, registry, tenant, bindings):
        self.registry = registry
        self.tenant = tenant
        self.bindings = bindings
        self.local = {}
        self.gates = {}

    async def get(self, name):
        r = self.registry
        if name in self.bindings:
            return self.bindings[name]
        if ("borrowed", name) in r.cache:
            return r.cache["borrowed", name]
        if name not in r.specs:
            raise ConfigError(f"unknown service {name}")
        spec = r.specs[name]
        local = spec.scope in ("run", "transient") or (
            spec.scope == "tenant" and bool(self.bindings)
        )
        cache = self.local if local else r.cache
        key = (spec.scope, name, self.tenant if spec.scope == "tenant" else None)
        if spec.scope == "transient":
            key = (*key, object())
        if key in cache:
            return cache[key]
        # Shared factories may not capture an override from a single run.
        if not local and self.bindings:
            return await Services(r, self.tenant, {}).get(name)
        gate = (self.gates if local else r.gates).setdefault(key, asyncio.Lock())
        async with gate:
            if key in cache:
                return cache[key]
            params = {k: await self.get(v) for k, v in spec.requires.items()}
            if (
                spec.scope != "application"
                and "tenant" in inspect.signature(spec.factory).parameters
            ):
                params["tenant"] = self.tenant
            obj = await invoke(spec.factory, **params)
            try:
                for method in ("initialize", "start"):
                    if hasattr(obj, method):
                        await invoke(getattr(obj, method))
            except BaseException:
                await _close([obj])
                raise
            cache[key] = obj
            return obj
