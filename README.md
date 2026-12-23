# RunBricks

Build a Python agent locally, then run the same definition across a pool of workers. RunBricks handles tool calls, approvals, checkpoints and traces. You can supply your own models, tools, storage and execution engine.

**Developer preview · 0.1.0a2 · Python 3.11+ · Apache-2.0**

[Quickstart](#start-locally) · [SDK guide](docs/sdk.md) · [Worker pools](docs/workers.md) · [Release notes](CHANGELOG.md) · [Contributing](CONTRIBUTING.md)

The local demo uses synthetic orders and requires no API key. Before connecting customer data or real tools, review the [current limitations](docs/status.md) and [security guidance](SECURITY.md). The [design catalog](docs/design-catalog.md) describes proposed features separately.

## Start locally

On macOS or Linux, clone the repository. If you already have the source, start in the project directory and skip the first two commands.

```sh
git clone https://github.com/aiforhuman-ai/RunBricks.git
cd RunBricks
python3 -m venv .venv
. .venv/bin/activate
python -m pip install ".[studio]"
runbricks dev
```

Open [localhost on port 8790](http://127.0.0.1:8790). Start a **Refund approval** run, review the order number and approve or deny it. Open **Fleets** to change the percentage of new sessions routed to the brief model. **Evaluations** shows which sample responses still match the expected format. Open **Workers** to inspect two running workers, cap active runs or drain and resume a worker.

The demo uses synthetic orders, in-memory state and deterministic functions. No account, vendor key or database service is needed. Restarting the demo clears the data.

For the core SDK alone, install with `python -m pip install .`. From the same directory try

```sh
python examples/quickstart.py
python examples/approval.py
runbricks init my_app
cd my_app
runbricks --app main:app run hello Ada
```

## A complete agent

```python
from runbricks import Agent, Application, FunctionModel

app = Application("welcome")
app.add(Agent("greeter", model=FunctionModel(lambda req: f"Hello, {req.input}!")))
print(app.run_sync("greeter", "Ada").output)
```

In async services use `async with app` and `await app.run(...)`. Give the application its own persistent store to keep conversations and approvals across restarts. The CLI uses `runbricks.sqlite3` by default. The Python API defaults to an in-memory SQLite database.

## How a run works

```mermaid
flowchart LR
    Client["Your app or API"] --> SDK["RunBricks SDK"]
    SDK --> Store[("SQLite or PostgreSQL")]
    SDK --> Inline["Inline execution"]
    Store --> Pool["Worker pool"]
    Inline --> Agent["Agent or workflow"]
    Pool --> Agent
    Agent --> Calls["Models and tools"]
    Agent -->|Checkpoints and traces| Store
    Store --> Studio["RunBricks Studio"]
```

An approval pauses the run and releases its worker slot. After an operator approves the exact action, a compatible worker can resume it. If a worker loses contact during an external write, the run can enter review. Verify the outcome with the external service before proceeding.

## Try the operational API

```sh
runbricks plan
runbricks run support "Track 1042" --session customer-1
runbricks run support "Refund 1089" --key case-13
runbricks runs
runbricks review RUN_ID
runbricks approve RUN_ID REVIEW_DIGEST
runbricks trace RUN_ID
runbricks enqueue triage "I need a refund"
runbricks worker --once
```

Replace the uppercase identifiers with values returned by the commands. Keep one application per database. The CLI and Python defaults assume a trusted local developer. The [authentication guide](docs/operations.md) covers authenticated service hosting.

## Separate the API from execution

Run `runbricks worker --slots 4` in one terminal. In another terminal in the same directory, run `runbricks enqueue tracking "Track 1042"`, then `runbricks workers` and `runbricks runs`. Both use the same local database. For multiple hosts, configure PostgreSQL and start the authenticated API with `runbricks serve --queued`. See the [worker pool guide](docs/workers.md) for tenant limits, routing, rolling upgrades and recovery.

## Use a provider

The keyless example in [examples/quickstart.py](examples/quickstart.py) exercises the actual tool loop. To send an input to a hosted model, inspect [examples/hosted.yaml](examples/hosted.yaml), set the indicated credential in the environment and run

```sh
runbricks --app examples/hosted.yaml validate
runbricks --app examples/hosted.yaml run editor "The release is ready."
```

The second command sends data to the selected provider and can incur charges. Provider fixtures test request and result formats. Run compatibility checks with your exact vendor API version, region and model before deployment.

## Where to look

| Topic | Entry point |
|---|---|
| Tools, custom providers, component injection, sessions, approvals and teams | [SDK guide](docs/sdk.md) |
| Tenancy, permissions, HTTP, SSE, WebSocket, gRPC, MCP and worker recovery | [Operations](docs/operations.md) |
| Worker pools, tenant limits and queue health | [Workers](docs/workers.md) |
| Helm, the fleet reconciler and Terraform provider | [Deployment](docs/deployment.md) |
| Tests, coverage boundaries and known limitations | [Status](docs/status.md) |
| Framework adapters, OpenTelemetry, Temporal, Hatchet and Wasmtime | [Optional modules](src/runbricks/extras) |
| Python, Rust, Go and Elixir resource comparison | [Results and methodology](benchmarks/runtime/README.md) · [Summary CSV](benchmarks/runtime/results/summary.csv) |
| Local load test | [examples/load.py](examples/load.py) |
| Development | [CONTRIBUTING.md](CONTRIBUTING.md) |

Optional install extras include `studio`, `postgres`, `grpc`, `mcp`, `adapters`, `telemetry`, `sandbox`, `temporal` and `hatchet`. The `all` extra combines them.

## Contributing

Start with the [development guide](CONTRIBUTING.md) and [community guidelines](CODE_OF_CONDUCT.md). Please use the [private reporting process](SECURITY.md) for security concerns.

Licensed under [Apache 2.0](LICENSE).
