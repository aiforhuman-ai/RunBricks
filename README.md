<h1 align="center"><img src="docs/images/mark.svg" width="32" height="32" alt=""> RunBricks</h1>

<p align="center"><strong>An open-source Python SDK for building and operating AI agents at scale.</strong></p>

<p align="center">
  <a href="https://github.com/aiforhuman-ai/RunBricks/actions/workflows/checks.yml"><img alt="CI checks" src="https://github.com/aiforhuman-ai/RunBricks/actions/workflows/checks.yml/badge.svg?branch=main"></a>
  <a href="pyproject.toml"><img alt="Python 3.11+" src="https://img.shields.io/badge/Python-3.11%2B-3776ab"></a>
  <a href="LICENSE"><img alt="Apache 2.0 license" src="https://img.shields.io/badge/license-Apache--2.0-167563"></a>
</p>

<p align="center">
  <a href="#quickstart">Quickstart</a> ·
  <a href="#customize-an-agent">Customization</a> ·
  <a href="#run-on-a-worker-pool">Worker pools</a> ·
  <a href="#try-studio">Studio</a> ·
  <a href="docs/sdk.md">SDK guide</a> ·
  <a href="CHANGELOG.md">Release notes</a>
</p>

Build one agent, give each tenant its own services and run the same code on a laptop or a pool of workers. Start locally without an API key, database server or message broker.

Suppose a support agent needs approval for a refund. RunBricks saves the proposed tool call and frees the worker slot. You can take that worker offline for maintenance. When a reviewer approves the exact request, another compatible worker can finish the run.

<picture>
  <source media="(prefers-reduced-motion: reduce)" srcset="docs/images/studio.png">
  <img src="docs/images/studio.gif" width="100%" alt="RunBricks Studio pauses a simulated refund, drains the first worker, resumes on another worker after approval, then compares two model outputs and rolls back a change.">
</picture>

**Developer preview · 0.1.0a2** · [What works today](docs/status.md) · [Security guidance](SECURITY.md)

## Quickstart

With Git and Python 3.11+ on macOS or Linux, run the [shop example](examples/shop.py). It uses fictional orders and a deterministic model function that calls a real Python tool.

```sh
git clone https://github.com/aiforhuman-ai/RunBricks.git
cd RunBricks
python3 -m venv .venv
. .venv/bin/activate
python -m pip install ".[studio]"
python examples/shop.py
```

Two retailers ask the same agent to track order 1042. The first ships orders. Acme offers local pickup.

| Tenant | Input | Output |
| --- | --- | --- |
| Default | Track 1042 | Order 1042 · Shipped |
| Acme | Track 1042 | Order 1042 · Ready for pickup |

For the core SDK alone, install with `python -m pip install .` and skip the Studio demo.

## Customize an agent

### Give a tool your own service

The [shop example](examples/shop.py) registers a default lookup function. `Inject` supplies it to the tool when the agent runs. The model sees a single argument, the order number.

```python
from runbricks import Agent, Application, FunctionModel, Inject, Principal, tool
from runbricks.demo import respond

def shipping(order: str) -> str:
    return {"1042": "Shipped"}.get(order, "Unknown order")

@tool
def order_status(order: str, lookup=Inject("lookup")) -> str:
    """Look up the status of an order."""
    return lookup(order)

app = Application("shop")
app.register("lookup", shipping)
app.register_provider("orders", FunctionModel(respond))
app.add(Agent("support", model="orders", tools=[order_status]))
```

### Override one component for a tenant

Add Acme’s lookup to the same application. Only requests from Acme use it. To connect a warehouse API later, replace the body of `pickup`.

```python
def pickup(order: str) -> str:
    return {"1042": "Ready for pickup"}.get(order, "Unknown order")

app.bind("acme", services={"lookup": pickup})

acme = Principal(tenant="acme", subject="sam", grants={"run"})
print(app.run_sync("support", "Track 1042").output)
print(app.run_sync("support", "Track 1042", principal=acme).output)
```

This example creates a local identity. In a shared service, derive the tenant and grants from [verified credentials](docs/operations.md#identity). You can also bind a provider or a separate database to a tenant.

### What else can I change?

| Component | How to customize it |
| --- | --- |
| Agent logic | Use the native loop, [write a custom step](docs/sdk.md#definitions-and-plans) or compose functions in a workflow. |
| Models | Use OpenAI Responses, Anthropic Messages or Gemini Interactions. Implement [`ModelProvider` or a custom HTTP codec](docs/sdk.md#model-and-tool-contracts) for another tool-call format. |
| Services | Use [`@component` factories](docs/sdk.md#components) to manage client lifetimes. Substitute test doubles with `app.override`. |
| Permissions | Declare writes with `@tool(effect="write", approval=True)`. Add tool grants and [custom policies](docs/sdk.md#run-wait-delegate). |
| Interfaces | Connect over [HTTP, SSE, WebSocket, gRPC or MCP](docs/operations.md#interfaces), or call the SDK from your own transport. |
| Execution | Run inline, start workers or dispatch through [Temporal or Hatchet](docs/operations.md#durable-execution-integrations). |
| Monitoring | Export [OpenTelemetry spans](docs/operations.md#interfaces), configure [alerts](docs/sdk.md#schedules-and-alerts) or supply your own [evaluation scorer](src/runbricks/operations.py). |

### Bring your own model or agent

To try a hosted model, inspect the [example manifest](examples/hosted.yaml) and run `runbricks --app examples/hosted.yaml validate` locally. Set the indicated API key before sending prompts. Hosted requests share data with the provider and may incur charges.

Already using Pydantic AI, OpenAI Agents SDK or Google ADK? Install `python -m pip install ".[adapters]"` and wrap an existing agent with a [framework adapter](src/runbricks/extras/frameworks.py). Each adapter handles one read-only invocation. RunBricks cannot intercept tools called inside that agent. Keep actions that need approval behind an explicit write tool.

## Run on a worker pool

![The application runs an agent inline or stores a request in SQLite or PostgreSQL for a worker to claim. Both paths save checkpoints, approvals and traces.](docs/images/architecture.svg)

From the repository root, queue Acme’s request and let a separate process handle it. The CLI loads the same [shop application](examples/shop.py) in both processes and shares a SQLite file.

```sh
RUNBRICKS_TENANT=acme runbricks --app examples.shop:app --db shop.sqlite3 enqueue support "Track 1042"
runbricks --app examples.shop:app --db shop.sqlite3 worker --tenant acme --once
```

The first command returns a run ID. The worker prints the same ID, a `completed` status and **Order 1042 · Ready for pickup**.

- **Add capacity.** Replace `--once` with `--slots 4` to keep a worker running with four concurrent slots. Use tenant limits to cap each customer’s concurrent runs across replicas.
- **Run across hosts.** Use shared PostgreSQL and an [authenticated API](docs/operations.md#identity) in queued mode. The [worker guide](docs/workers.md) covers routing, draining and recovery. [Helm and Terraform](docs/deployment.md) cover Kubernetes deployment and fleet configuration.
- **Upgrade safely.** Bump the [application version](docs/sdk.md#definitions-and-plans) when changing code or bindings. Keep compatible workers available for runs and sessions pinned to older releases.

## Try Studio

Run `runbricks dev` and open [Studio on localhost](http://127.0.0.1:8790). The built-in demo runs two worker loops in one process. Its in-memory data resets on restart and stays separate from `shop.sqlite3`.

1. **Review a refund.** Choose **New run → Refund approval → Start run**. Inspect the proposed `issue_refund` call for order 1089 and note the worker ID beside `run.claimed`.
2. **Move the work.** In **Workers**, drain that worker. Return to **Runs** and approve the request. Find the second worker ID in the trace and the simulated receipt.
3. **Compare models.** In **Evaluations**, run the comparison. The brief model omits the order ID, so it fails all three exact-match checks. In **Fleets**, try changing its share of new sessions and rolling back. Existing sessions keep their assigned model.

Press **Ctrl+C** to stop Studio. Run [`python examples/approval.py`](examples/approval.py) to see an approval survive an application restart.

## Reliability and benchmarks

An interrupted read may run again. If a worker loses contact during a write, the run can enter review. [Verify the external outcome](docs/operations.md#run-state) before retrying a payment or another irreversible action.

In [local tests](docs/status.md#verification), three worker processes served two tenants with a limit of three active runs each. All 300 simulated lookups completed on SQLite and all 300 completed in a separate PostgreSQL test. These single-machine tests exclude hosted models and cross-host traffic.

Reproduce the [worker test](examples/worker_load.py) with `python examples/worker_load.py --count 300`. See the [Python, Rust, Go and Elixir comparison](benchmarks/runtime/README.md) for separate CPU and memory experiments.

## Contributing

Check the [implementation status](docs/status.md) and [design proposals](docs/design-catalog.md) before picking a feature. Follow the [contributing guide](CONTRIBUTING.md) and [code of conduct](CODE_OF_CONDUCT.md). Report security concerns [privately](SECURITY.md).

Licensed under [Apache 2.0](LICENSE).
