"""FastAPI integration. Authentication must be supplied by the host."""

import asyncio
import hmac
from collections.abc import Callable
from contextlib import asynccontextmanager
from importlib.resources import files
from typing import Any

from fastapi import APIRouter, Depends, FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from starlette.requests import HTTPConnection

from .. import LOCAL, AccessDenied, Conflict, Fleet, Fleets, Principal, RunHandle, evaluate
from ..components import invoke
from ..workers import Limits, Worker, Workers


class RunInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    agent: str
    input: Any
    key: str | None = Field(default=None, max_length=180)
    session: str | None = None
    fleet: str | None = None


class Drain(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    drain: bool
    revision: int = Field(ge=0)


class Decision(BaseModel):
    digest: str
    approve: bool = Field(strict=True)


def bearer(token: str, principal: Principal):
    if len(token) < 20:
        raise ValueError("provide a strong token")

    def auth(conn):
        if not hmac.compare_digest(
            conn.headers.get("authorization", "").encode(), ("Bearer " + token).encode()
        ):
            raise AccessDenied()
        return principal

    return auth


def jwt_auth(public_key, issuer, audience):
    import jwt

    def auth(conn):
        try:
            header = conn.headers.get("authorization", "")
            if not header.startswith("Bearer "):
                raise AccessDenied()
            claims = jwt.decode(
                header[7:],
                public_key,
                algorithms=["RS256"],
                audience=audience,
                issuer=issuer,
                options={"require": ["exp", "sub", "tenant", "iss", "aud"]},
            )
            return Principal(
                tenant=claims["tenant"],
                subject=claims["sub"],
                grants=claims.get("scope", "").split(),
            )
        except (ValueError, AttributeError, jwt.PyJWTError) as exc:
            raise AccessDenied() from exc

    return auth


def translate(exc):
    for cls, code, text in [
        (AccessDenied, 403, "permission denied"),
        (KeyError, 404, "resource not found"),
        (Conflict, 409, "state changed or resource busy"),
        (ValueError, 422, "invalid configuration or input"),
    ]:
        if isinstance(exc, cls):
            return HTTPException(code, text)
    raise exc


def router(app, authenticate: Callable, *, demo=False):
    api = APIRouter()

    async def identity(conn: HTTPConnection):
        try:
            p = await invoke(authenticate, conn)
            if not isinstance(p, Principal):
                raise AccessDenied()
            return p
        except AccessDenied:
            raise HTTPException(401, "authentication required") from None

    actor = Depends(identity)

    async def guarded(awaitable):
        try:
            return await awaitable
        except (KeyError, ValueError, Conflict, AccessDenied) as exc:
            raise translate(exc) from exc

    @api.get("/health")
    async def health():
        return {"status": "ok"}

    @api.get("/ready")
    async def ready():
        try:
            await app.storage.atomic("health", lambda tx: tx.get("health", "check"))
        except Exception as exc:
            raise HTTPException(503, "store unavailable") from exc
        return {"status": "ready"}

    @api.get("/plan")
    async def plan(p=actor):
        if not p.permits("plan:read"):
            raise HTTPException(403)
        return {
            **app.plan(p.tenant).export(),
            "demo": demo,
            "workers_read": p.permits("workers:read"),
            "queue_only": app.queue_only,
        }

    @api.post("/runs", status_code=202)
    async def submit(body: RunInput, p=actor):
        h = await guarded(app.submit(**body.model_dump(), principal=p))
        return {"id": h.id}

    @api.get("/runs")
    async def runs(p=actor):
        data = await guarded(app.runs(principal=p))
        return [r.model_dump(exclude={"output", "awaiting"}) for r in data]

    @api.get("/runs/{id}")
    async def get(id: str, p=actor):
        return await guarded(app.get(id, principal=p))

    @api.get("/runs/{id}/trace")
    async def trace(id: str, p=actor):
        return await guarded(app.trace(id, principal=p))

    @api.get("/runs/{id}/review")
    async def review(id: str, p=actor):
        return await guarded(app.review(id, principal=p))

    @api.post("/runs/{id}/decision")
    async def decide(id: str, body: Decision, p=actor):
        return await guarded(app.decide(id, body.digest, body.approve, principal=p))

    @api.post("/runs/{id}/cancel")
    async def cancel(id: str, p=actor):
        return await guarded(app.cancel(id, principal=p))

    @api.get("/runs/{id}/events")
    async def events(id: str, after: int = 0, p=actor):
        import json

        await guarded(app.trace(id, principal=p))

        async def stream():
            async for item in RunHandle(app, id, p).events(after):
                yield f"id: {item['seq']}\ndata: {json.dumps(item)}\n\n"

        return StreamingResponse(stream(), media_type="text/event-stream")

    @api.websocket("/runs/{id}/ws")
    async def socket(ws: WebSocket, id: str, after: int = 0):
        try:
            p = await identity(ws)
            await app.trace(id, principal=p)
            await ws.accept()
            async for event in RunHandle(app, id, p).events(after):
                if p != await identity(ws):
                    raise AccessDenied()
                await ws.send_json(event)
            await ws.close()
        except WebSocketDisconnect:
            return
        except (KeyError, AccessDenied, HTTPException):
            await ws.close(code=1008)

    @api.get("/workers")
    async def workers(p=actor):
        stats = await guarded(Workers(app, p).snapshot())
        return {**stats, "can_manage": p.permits("workers:manage")}

    @api.put("/workers/limits")
    async def limits(body: Limits, p=actor):
        return await guarded(Workers(app, p).configure(body))

    @api.post("/workers/{id}/drain")
    async def drain(id: str, body: Drain, p=actor):
        return await guarded(Workers(app, p).set_drain(id, body.drain, expected=body.revision))

    @api.get("/fleets")
    async def fleets(p=actor):
        return await guarded(Fleets(app, p).list())

    @api.get("/fleets/{name}")
    async def get_fleet(name: str, p=actor):
        return await guarded(Fleets(app, p).get(name))

    @api.delete("/fleets/{name}")
    async def remove(name: str, expected: int, p=actor):
        if demo:
            raise HTTPException(403)
        return await guarded(Fleets(app, p).remove(name, expected))

    @api.put("/fleets/{name}")
    async def change(name: str, body: Fleet, p=actor):
        if name != body.name:
            raise HTTPException(422)
        if demo and (
            name not in ("support-us", "support-eu")
            or body.model != "standard"
            or body.candidate not in (None, "brief")
        ):
            raise HTTPException(422)
        return await guarded(Fleets(app, p).apply(body))

    @api.post("/fleets/{name}/rollback")
    async def rollback(name: str, revision: int, expected: int, p=actor):
        return await guarded(Fleets(app, p).rollback(name, revision, expected=expected))

    @api.get("/audit")
    async def audit(p=actor):
        return await guarded(app.audit(principal=p))

    if demo:

        @api.post("/evaluate")
        async def evaluate_demo(p=actor):
            from ..demo import CASES

            snapshot = await guarded(Workers(app, p).snapshot())
            if not any(w["state"] == "ready" for w in snapshot["workers"]):
                raise HTTPException(409, "Resume a worker before evaluating.")
            try:
                async with asyncio.timeout(15):
                    return {
                        name: await guarded(
                            evaluate(app, "tracking", CASES, model=name, principal=p)
                        )
                        for name in ("standard", "brief")
                    }
            except TimeoutError as exc:
                raise HTTPException(503, "Evaluation timed out. Check worker capacity.") from exc

    return api


def server(app, authenticate, *, demo=False):
    @asynccontextmanager
    async def life(web):
        async with app:
            if demo and not await Fleets(app).list():
                for name in ("support-us", "support-eu"):
                    await Fleets(app).apply(
                        Fleet(name=name, agent="support", model="standard", candidate="brief")
                    )
                for agent, message, fleet in [
                    ("tracking", "Track 1089", None),
                    ("triage", "Need invoice", None),
                    ("support", "Order 1042", "support-eu"),
                    ("support", "refund 1089", "support-us"),
                    ("support", "Track 1042", "support-us"),
                ]:
                    await app.run(agent, message, fleet=fleet)
            if demo:
                app.queue_only = True
                async with (
                    Worker(app, slots=2, poll_seconds=0.1, heartbeat_seconds=2),
                    Worker(app, slots=2, poll_seconds=0.1, heartbeat_seconds=2),
                ):
                    yield
            else:
                yield

    web = FastAPI(title="RunBricks", lifespan=life)
    web.include_router(router(app, authenticate, demo=demo), prefix="/v1")
    static = files("runbricks") / "static"
    web.mount("/static", StaticFiles(directory=str(static)), name="static")

    @web.get("/", response_class=HTMLResponse)
    async def home():
        return (static / "index.html").read_text()

    return web


def demo_server():
    from ..demo import build

    def demo_actor(conn):
        if conn.headers.get("x-runbricks-demo") != "1":
            raise AccessDenied()
        return LOCAL

    return server(build(), demo_actor, demo=True)
