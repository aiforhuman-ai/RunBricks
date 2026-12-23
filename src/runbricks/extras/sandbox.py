"""A deliberately narrow WebAssembly tool ABI, no host imports or WASI."""

from __future__ import annotations

import hashlib

from ..types import tool


def wasm_tool(name, module: bytes, *, sha256: str, export="run", fuel=100_000, memory_bytes=2**20):
    import wasmtime as w

    if len(module) > 1024 * 1024 or hashlib.sha256(module).hexdigest() != sha256:
        raise ValueError("unapproved module")
    config = w.Config()
    config.consume_fuel = True
    engine = w.Engine(config)
    code = w.Module(engine, module)
    if code.imports:
        raise ValueError("no imports permitted")

    def execute(value: int) -> int:
        store = w.Store(engine)
        store.set_limits(
            memory_size=memory_bytes, instances=1, memories=1, tables=1, table_elements=256
        )
        store.set_fuel(fuel)
        instance = w.Instance(store, code, [])
        fn = instance.exports(store)[export]
        if (
            not isinstance(fn, w.Func)
            or list(map(str, fn.type(store).params)) != ["i64"]
            or list(map(str, fn.type(store).results)) != ["i64"]
        ):
            raise ValueError("expected (i64) -> i64")
        if not -(2**63) <= value < 2**63:
            raise ValueError("integer out of range")
        return fn(store, value)

    return tool(execute, name=name, version=sha256)
