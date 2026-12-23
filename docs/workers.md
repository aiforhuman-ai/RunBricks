# Running agents on a worker pool

Use the default inline executor for a single-process app. To separate request handling from execution, set `queue_only=True` on the API application or use `runbricks serve --queued`. Submitters persist work and return a run handle. Worker processes using the same database and release claim eligible jobs. The queue, limits and controls run on the existing store. There is no additional broker to install.

## Try it locally

In Studio, choose **Workers** and drain both workers. Start an order lookup and check its queued state. Resume one worker, open **Runs** and inspect the worker ID in the claim event. The demo uses two real worker loops in a single process with an in-memory store. Restarting the demo resets the workers and their settings.

For separate processes, use the same directory for both terminals. The local CLI uses a file named `runbricks.sqlite3`. In the first terminal start a worker.

```sh
runbricks worker --slots 4 --tenant local --tenant north
```

In the second terminal submit to either queue. On a fresh database the first limit change uses revision zero.

```sh
runbricks limits --max-running 2 --revision 0
runbricks enqueue tracking 'Track 1042'
RUNBRICKS_TENANT=north runbricks enqueue tracking 'Track 1089'
runbricks workers
runbricks workers --tenant north
runbricks runs
```

To serve an authenticated API, install the studio extra and supply a strong `RUNBRICKS_TOKEN` using your secret manager. Run `runbricks serve --queued` against the same store. The default service grants allow viewing workers. Add `workers:manage` only for operators. The CLI itself is trusted code with database access. Keep it private.

Use the latest worker ID and the current revision for each mutation. For example, a fresh worker starts at revision zero. Its revision advances independently from the tenant limit revision.

```sh
runbricks drain WORKER_ID --revision 0
runbricks workers
runbricks resume WORKER_ID --revision 1
runbricks limits --unlimited --revision 1
```

## Use the public API

```python
import asyncio
from runbricks import Agent, Application, FunctionModel, Limits, Worker, Workers

async def main():
    async with Application("hello", queue_only=True) as app:
        app.add(Agent("greet", FunctionModel(lambda r: f"Hello, {r.input}")))
        admin = Workers(app)
        await admin.configure(Limits(max_running=2))
        async with Worker(app, slots=4, agents=["greet"]) as worker:
            handle = await app.submit("greet", "Ada", key="first")
            async with asyncio.timeout(5):
                print((await handle.wait()).output)
            print(await admin.snapshot())
            await admin.set_drain(worker.id, True, expected=0)

asyncio.run(main())
```

In a service use `Workers(app, authenticated_principal)` to select the caller's tenant. The trusted local default has full access. One worker can poll several tenants and rotate which one gets first consideration on each claim. Restrict eligibility with `agents=[...]` and `fleets=[...]` or repeat the CLI options `--agent` and `--fleet`. Filters intersect. A fleet allowlist excludes direct runs. Tenant bindings, tool policies and application versions must match across the processes. Worker filters route work. Isolate untrusted tenants using separate credentials, databases and compute.

- `app.submit` returns a handle. `await app.run(...)` waits for execution, including the time spent in the queue. Use a caller deadline or return the ID from the API. A client timeout leaves a submitted job in the queue.
- `Worker.serve()` registers and heartbeats until `stop()`. Await the serving task to finish active work. The async context manager handles startup and shutdown. On Unix the CLI handles SIGTERM for this purpose. Size the grace period for your longest tool or model operation.
- `Worker.run_once(batch=32)` polls a bounded batch with no registration. `app.work_once(tenant, batch)` is a convenience wrapper. The CLI also checks due schedules. In Python pass `schedules=True` to enable periodic checks during service.
- Approving or reconciling a run in queue-only mode returns the newly queued state. A compatible worker must claim it. Keep prior releases available while their runs and sessions remain pinned. Bump declared versions for changes to executable code. The runtime cannot infer all changes in a Python function.
- Use one dispatch strategy per queue. Temporal and Hatchet installations should use their own workers. The native queue-only path bypasses the configured external dispatcher.

## Understand capacity and failure

| Control | Scope | Behavior |
|---|---|---|
| `Application(max_queued=1024)` | Tenant | Checks backlog at new submission time. Existing retries with the same key reuse their run. |
| `Application(concurrency=16)` | Application object | Bounds simultaneous inline and worker execution in that process. |
| `Worker(slots=4)` | Worker | Shares four execution slots across its assigned tenants. Slots cannot exceed application concurrency. |
| `Limits(max_running=2)` | Tenant in a shared store | Caps live run leases across replicas including inline calls. Lowering a limit lets current work finish. Pass `None` to clear it. |
| Worker drain | Worker ID and tenant | Stops subsequent claims for that tenant. Other tenants and active calls continue. A new process registers a new ID. |
| Fleet pause | Fleet | Blocks new submissions. Already accepted work remains eligible. |

The SQL backends check capacity, drain state, eligibility and lease ownership inside a tenant transaction. They search expired runs first and page through waiting work in enqueue order, skipping incompatible releases. A worker missing three heartbeat intervals appears offline. Worker liveness and ownership of an individual run are separate. An expired owner cannot write its late result. Expired reads may run again. An unconfirmed write enters review for reconciliation. Downstream idempotency and fencing remain essential because a remote call may continue after local ownership expires.

The PostgreSQL backend uses a bounded pool per store and database time for leases. Keep the aggregate pool budget within the server's connection limit. The current storage contract serializes operations per tenant. Very deep queues, many incompatible jobs and high contention within one tenant require workload-specific testing. Rotation provides best-effort fairness without reserved capacity. Use dedicated worker processes for isolation. An older SDK process does not enforce the new tenant limit, so upgrade all claimants before relying on it.

## Inspect and operate

| HTTP operation | Grant | Body |
|---|---|---|
| GET /v1/workers | workers:read | None |
| PUT /v1/workers/limits | workers:manage | `{"max_running": 4, "revision": 0}` |
| POST /v1/workers/{id}/drain | workers:manage | `{"drain": true, "revision": 0}` |

A stale update returns HTTP 409. Fetch the current state and review it before retrying. Mutations emit tenant-scoped audit entries. The read-only MCP tool is `list_workers`. Snapshot totals include inline runs. Registrations cover up to 1,000 recently updated long-lived pull workers, including offline records. Arrange database retention for old records. Health snapshots contain queue counts and worker assignments without run inputs or outputs.

Run `python examples/worker_load.py --count 300` to exercise three worker processes and two tenant queues. Install `pgserver` and the postgres extra to repeat with `--postgres`. The script creates a disposable database in both cases and verifies outputs and claim counts. See [verification results](status.md) and [Kubernetes setup](deployment.md).
