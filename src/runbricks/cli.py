"""The CLI runs trusted application code with local developer privileges."""

import argparse
import asyncio
import importlib
import json
import os
import signal
import sys
from pathlib import Path

from . import (
    LOCAL,
    Application,
    Fleets,
    Limits,
    Postgres,
    Principal,
    Registry,
    SQLite,
    Worker,
    Workers,
)
from .config import load_config
from .demo import build


def load(spec, db):
    store = Postgres(db) if db.startswith(("postgres://", "postgresql://")) else SQLite(db)
    if spec == "demo":
        return build(store)
    if spec.endswith((".json", ".yaml", ".yml")):
        return load_config(spec, storage=store)
    module, sep, name = spec.partition(":")
    if not sep:
        raise ValueError("use module:app")
    sys.path.insert(0, str(Path.cwd()))
    try:
        obj = getattr(importlib.import_module(module), name)
    finally:
        sys.path.pop(0)
    if isinstance(obj, Application):
        obj.storage = store
        return obj
    return obj(storage=store)


def show(data):
    print(
        json.dumps(data, default=lambda o: o.model_dump(mode="json"), indent=2, ensure_ascii=False)
    )


async def command(app, args):
    async with app:
        op = args.command
        actor = Principal(
            tenant=os.getenv("RUNBRICKS_TENANT", "local"),
            subject=LOCAL.subject,
            grants=LOCAL.grants,
        )
        if op in ("plan", "validate"):
            show(app.plan(actor.tenant))
        elif op == "plugins":
            show(Registry.discover())
        elif op == "fleets":
            show(await Fleets(app, actor).list())
        elif op == "runs":
            show(await app.runs(principal=actor))
        elif op == "run":
            result = await app.run(
                args.agent,
                args.input,
                principal=actor,
                key=args.key,
                session=args.session,
                fleet=args.fleet,
            )
            show(result)
            if result.status in ("failed", "review"):
                return 1
        elif op == "enqueue":
            show(
                {
                    "id": await app.enqueue(
                        args.agent,
                        args.input,
                        principal=actor,
                        key=args.key,
                        session=args.session,
                        fleet=args.fleet,
                    )
                }
            )
        elif op == "trace":
            show(await app.trace(args.id, principal=actor))
        elif op == "review":
            show(await app.review(args.id, principal=actor))
        elif op == "cancel":
            show(await app.cancel(args.id, principal=actor))
        elif op in ("approve", "deny"):
            show(await app.decide(args.id, args.digest, op == "approve", principal=actor))
        elif op == "worker":
            from .scheduling import Schedules

            tenants = args.tenant or [os.getenv("RUNBRICKS_TENANT", "local")]
            worker = Worker(
                app,
                tenants=tenants,
                slots=args.slots,
                agents=args.agent,
                fleets=args.fleet,
                schedules=True,
                poll_seconds=args.poll,
            )
            if args.once:
                for tenant in worker.tenants:
                    await Schedules(app, LOCAL.model_copy(update={"tenant": tenant})).tick()
                show(await worker.run_once())
                return
            loop = asyncio.get_running_loop()
            if sys.platform != "win32":
                loop.add_signal_handler(signal.SIGTERM, worker.stop)
            try:
                await worker.serve()
            finally:
                if sys.platform != "win32":
                    loop.remove_signal_handler(signal.SIGTERM)
        elif op in ("workers", "drain", "resume", "limits"):
            admin = Workers(
                app, Principal(tenant=args.tenant, subject=actor.subject, grants=actor.grants)
            )
            if op == "workers":
                show(await admin.snapshot())
            elif op == "limits":
                show(
                    await admin.configure(
                        Limits(max_running=args.max_running, revision=args.revision)
                    )
                )
            else:
                show(await admin.set_drain(args.id, op == "drain", expected=args.revision))
        elif op == "mcp":
            from .extras.mcp import server

            await server(app, actor).run_stdio_async()


def main():
    parser = argparse.ArgumentParser(prog="runbricks")
    parser.add_argument(
        "--app",
        default=os.getenv("RUNBRICKS_APP", "demo"),
        help="demo, module:app or a YAML/JSON manifest",
    )
    parser.add_argument(
        "--db",
        default=os.getenv("RUNBRICKS_DB", "runbricks.sqlite3"),
        help="SQLite path (use RUNBRICKS_DB for a Postgres DSN)",
    )
    parsers = parser.add_subparsers(dest="command", required=True)
    for name in ("plan", "validate", "plugins", "runs", "fleets", "mcp"):
        parsers.add_parser(name)
    for name in ("run", "enqueue"):
        run = parsers.add_parser(name)
        run.add_argument("agent")
        run.add_argument("input")
        for opt in ("key", "session", "fleet"):
            run.add_argument("--" + opt)
    for name in ("trace", "cancel", "approve", "deny", "review"):
        p = parsers.add_parser(name)
        p.add_argument("id")
        if name in ("approve", "deny"):
            p.add_argument("digest")
    wrk = parsers.add_parser("worker")
    for option in ("tenant", "agent", "fleet"):
        wrk.add_argument("--" + option, action="append")
    wrk.add_argument("--slots", type=int)
    wrk.add_argument("--poll", type=float, default=0.25)
    for name in ("workers", "drain", "resume", "limits"):
        p = parsers.add_parser(name)
        p.add_argument("--tenant", default=os.getenv("RUNBRICKS_TENANT", "local"))
        if name != "workers":
            p.add_argument("--revision", required=True, type=int)
        if name in ("drain", "resume"):
            p.add_argument("id")
        if name == "limits":
            group = p.add_mutually_exclusive_group(required=True)
            group.add_argument("--max-running", type=int)
            group.add_argument("--unlimited", action="store_true")
    wrk.add_argument("--once", action="store_true")
    init = parsers.add_parser("init")
    init.add_argument("path", type=Path)
    for name in ("dev", "serve"):
        web = parsers.add_parser(name)
        web.add_argument("--port", type=int, default=8790)
        if name == "serve":
            web.add_argument("--queued", action="store_true")
            web.add_argument("--host", default="127.0.0.1")
    args = parser.parse_args()
    try:
        if args.command == "init":
            args.path.mkdir(parents=True, exist_ok=False)
            (args.path / "main.py").write_text(
                'from runbricks import Agent, Application, FunctionModel\n\ndef greet(request):\n    return f"Hello, {request.input}!"\n\napp = Application("greeting")\napp.add(Agent("hello", model=FunctionModel(greet)))\n'
            )
            (args.path / ".gitignore").write_text("*.sqlite3*\n.env\n")
            print(f"cd {args.path} && runbricks --app main:app run hello Ada")
            return
        if args.command in ("dev", "serve"):
            import uvicorn

            from .extras.web import bearer, demo_server, server

            if args.command == "dev":
                if args.app != "demo":
                    parser.error("dev runs the offline demo. Use serve for your application")
                site = demo_server()
            else:
                actor = Principal(
                    tenant=os.getenv("RUNBRICKS_TENANT", "local"),
                    subject="operator",
                    grants=os.getenv(
                        "RUNBRICKS_GRANTS",
                        "run traces:read plan:read runs:manage fleets:read audit:read workers:read",
                    ).split(),
                )
                app = load(args.app, args.db)
                if args.queued:
                    app.queue_only = True
                site = server(app, bearer(os.environ["RUNBRICKS_TOKEN"], actor))
            uvicorn.run(site, host=getattr(args, "host", "127.0.0.1"), port=args.port)
        else:
            return asyncio.run(command(load(args.app, args.db), args))
    except KeyboardInterrupt:
        return 130
    except (ValueError, KeyError, ImportError, RuntimeError, PermissionError, FileExistsError) as e:
        print(f"{type(e).__name__}: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
