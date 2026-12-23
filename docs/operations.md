# Operations and trust boundaries

## Run state

SQLite supports one host. Use a persistent file for recovery. Point RUNBRICKS_DB at a PostgreSQL DSN to share state across machines with the postgres extra. The reference Postgres adapter serializes transactions within each tenant using advisory locks and uses a bounded pool per store. Set `Postgres(dsn, pool_size=8)` to tune the connection budget. Plan data migrations and measure contention before scaling it. Use a separate database per application. A tenant selector is resolved by the authenticated host. Within a database the SDK enforces tenant keys at the storage API layer. PostgreSQL row-level security is not installed automatically.

Each run acquires a renewable lease. The owner token fences checkpoint updates from an old worker. `runbricks worker --tenant local` polls for queued runs, schedules and expired leases. Start it independently when using the local executor and persistent database for recovery after server loss. The queue limit is per tenant. The in-process concurrency limit is per Application object. Use the [worker pool guide](workers.md) to set shared tenant limits, monitor queue age and drain a replica. Keep an eligible worker for every pinned release.

Client retries should supply a unique key per business request. A reused key with another input conflicts. Empty keys disable deduplication. The SDK can repeat interrupted reads and model calls. A write with a missing receipt enters review. Check the external system first, then call `await app.reconcile(run_id, verified_receipt, principal=operator)` to record a confirmed outcome. The SDK cannot infer that a remote mutation did or did not happen. Cancellation fences future checkpoints, but cannot undo a remote effect or stop blocking Python code. An outstanding write prevents cancellation. Maintain a separate incident process for ambiguous effects.

Approvals bind the exact run, step, call and arguments. Inspect the pending action with `app.review`. Submit its digest to `app.decide`. The same action is rechecked against registered policies. A caller may only read its own runs unless granted runs:manage. Grant approve only to trusted reviewers. Independent approver enforcement, time-limited consent and revocation are deployment-specific controls.

## Identity

Use `runbricks serve` with RUNBRICKS_TOKEN set to a strong random value of at least 20 characters. The CLI binds a single operator identity to RUNBRICKS_TENANT. RUNBRICKS_GRANTS takes space-separated permissions. This mode is for private environments with a single trusted operator. Never expose the dev demo or local MCP process as an unauthenticated shared control plane.

For a multi-user application mount the router through FastAPI. Configure the trusted key, expected issuer, audience and token lifetime at your identity provider.

```python
from fastapi import FastAPI
from runbricks.extras.web import jwt_auth, router

def mount(app, public_key):
    api = FastAPI()
    auth = jwt_auth(public_key, issuer="https://id.example.org", audience="support")
    api.include_router(router(app, auth), prefix="/v1")
    return api
```

This example verifies RS256 tokens with exp, iss, aud, sub and tenant and uses the scope string. A custom host can instead supply a callable accepting an HTTPConnection and returning a Principal. It must validate membership and bind a trusted tenant. Manage the Application lifespan in the host. Enforce TLS, request sizes, per-client limits, key rotation and limits on stream lifetimes at the gateway. GET /v1/health and /v1/ready are probe endpoints. Static assets and the schema are public by default.

The grant vocabulary includes run, cancel, approve, reconcile, runs:manage, plan:read, traces:read, audit:read, fleets:read, fleets:write, workers:read, workers:manage, models:select, eval, schedule, memory:read, memory:write, alerts:read, alerts:manage and application-specific tool grants. LOCAL has full access for trusted in-process code. The core stores a snapshot of initial grants, never bearer tokens. Set `app.current_grants = lookup` on every worker to intersect those with live grants on each step, including after a wait. The callback receives tenant and subject. Without it, removing a grant at the identity provider does not revoke queued work.

Run inputs, outputs, tool results and checkpoints may be sensitive. The storage layer uses ordinary JSON. Protect it with private access, encrypted media, backups and a retention policy. Traces contain operational metadata including identifiers, versions and errors by type. Telemetry and audit tables are separate. The audit store has no tamper-proof guarantee.

## Interfaces

- Submit a JSON document with agent, input and optional key, session or fleet to POST /v1/runs. Inspect GET /v1/runs/{id}, /trace and /events, or use the WebSocket /v1/runs/{id}/ws with authenticated headers. Supply the last seen sequence in the after parameter.
- Management endpoints include GET /v1/plan, /v1/fleets, /v1/audit, GET and PUT /v1/fleets/{name}, GET /v1/runs/{id}/review and POST /v1/runs/{id}/decision. Use /docs for the schema.
- The grpc extra provides `register(server, app, authenticate)` in runbricks.extras.grpc. The authentication callback receives metadata. The proto uses JSON carried in StringValue envelopes. Supply gRPC transport credentials outside local tests.
- The mcp extra provides `runbricks mcp`, an operator-only stdio process with read-only list_fleets, list_workers, list_runs and get_trace. To publish agents explicitly, call `runbricks.extras.mcp.server(app, principal, expose=["tracking"])`. The optional remote_tool wrapper accepts an established MCP session.
- Install the telemetry extra and call `runbricks.extras.telemetry.install(app, provider)` with a configured OpenTelemetry tracer provider. It emits selected spans with a run correlation field. Full distributed parent propagation is a separate integration.
- The sandbox extra provides a no-import WebAssembly function with an i64 input and output, hash verification, an execution fuel limit and a memory limit. It is intentionally a narrow ABI. Ordinary Python extensions run as trusted code. Never load customer Python into the host.

## Durable execution integrations

TemporalExecutor and HatchetExecutor dispatch segments. RunBricks retains authoritative checkpoints and approvals in the shared store. Waiting for human action ends the segment. Approving starts another. Configure durable workers and API clients with the same code, tenant bindings and database. Operate only one dispatch system for a queue and reconcile failed submissions from the run records. The engine does not provide an atomic transaction across the SQL queue and an external workflow service.

```python
from runbricks.extras.engines import TemporalExecutor, HatchetExecutor

async def temporal_worker(client, app):
    executor = TemporalExecutor(client, queue="orders")
    async with executor.worker(app):
        app.executor = executor
        return await app.run("tracking", "1042")

def hatchet_worker(hatchet, app):
    app.executor = HatchetExecutor(hatchet, app)
    app.executor.worker(slots=8).start()
```

Set the same executor on requesting applications. See tests/hatchet_smoke.py and tests/test_extras.py for local engine tests. The demo processes no remote payments.
