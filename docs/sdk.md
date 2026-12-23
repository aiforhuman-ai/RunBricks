# Public SDK

## Definitions and plans

An application owns a registry of agents, providers and services. Supply `Agent(...)`, subclass Agent and pass a custom step to its constructor, decorate a step with `@app.agent(name="reviewer")`, or use `load_config(path, tools=...)` with a YAML or JSON manifest. Decorated steps receive `(ctx, request)` and return a `Turn`. They can call a provider through the public API. Configuration only resolves named, pre-registered tools. Loading a Python module executes trusted Python.

`app.plan(tenant)` validates component lifetimes, cycles, provider requirements and named injections. It returns an exportable Plan. Compare plans with `before.diff(after)`. Digests cover configuration and declared versions. **Bump the application version whenever executable code, tool behavior, custom codecs, policies or bindings change.** Function bodies and the contents of borrowed objects cannot be reliably fingerprinted. Pin dependencies and the container image separately.

## Components

```python
from runbricks import Application, Inject, Workflow, component

@component("labels", scope="tenant")
def labels(tenant):
    return {"workspace": tenant}

def describe(value: str, info=Inject("labels")) -> str:
    return f"{info['workspace']} / {value}"

app = Application("directory").use(labels)
app.add(Workflow("describe", [describe]))
```

The framework checks dependencies before opening a registry session. The supported factory scopes are application, tenant, run segment and transient. Set `requires={"constructor_argument": "component-name"}` to request another service. The registry invokes initialize and start methods if present and releases owned objects in reverse order via stop, dispose or aclose. Pass an instance to `app.register(name, instance)` to borrow an existing object. The caller owns its lifecycle.

Use `app.bind("acme", providers={...}, services={...}, storage=...)` for a specific tenant. Overrides are trusted, borrowed objects. The SDK avoids retaining request overrides in an application-wide factory. A tenant factory in an overridden session can be recreated for that session. Use `async with app.override(...)` for isolated provider or service substitutions. Close the original app once all usage ends.

A package may register an entry point in the `runbricks.components` group. `runbricks plugins` lists metadata. Explicitly call `app.registry.load_trusted(name)` only after reviewing the package. An installed Python plugin has full process access. For a bundle, define `configure(app)` and pass it to `app.use(...)`. For an independently defined category, register a service named by your own contract and inject it into your tools.

## Model and tool contracts

Implement `ModelProvider.generate(ModelRequest) -> Turn` with an async method and declare `capabilities`. FunctionModel wraps an ordinary callable. A response may contain text or a list of Calls, each with an ID, name and complete arguments. Tool schemas exclude context and injected parameters. Tool inputs and results are validated with Pydantic. Declare writes with `@tool(effect="write", approval=True, permissions=["billing.refund"])`. Tools default to read-only. A mislabeled write can be repeated.

RunBricks calls one tool at a time and stores its receipt before advancing. The default loop accepts up to 32 calls per turn. The model's next request includes completed turns and their results. Identical write arguments on the native model loop reuse the prior result within the same run. To represent two distinct intentional writes, include distinct business operation IDs in the arguments. Call downstream APIs with `ctx.operation_id` as an idempotency key as well.

Use `Agent(output=Report)` for a Pydantic result parsed from final JSON text. A tool call, an approval and a final result have separate runtime states. The step limit counts model responses. Token budgets use provider-reported usage after a call, so the last request can exceed the budget. A missing usage count cannot support strict billing enforcement.

`HTTPModel(model, contract, ...)` accepts Responses, Messages, Interactions or a custom codec with request, parse, headers, url and env. Built-ins use OPENAI_API_KEY, ANTHROPIC_API_KEY and GEMINI_API_KEY respectively. Customize the client, endpoint, credential variable, options and capabilities. Only use trusted manifests. Gemini Interactions uses its stateful previous-interaction reference for tool results. Provider state and retention rules differ.

`FallbackModel({"primary": a, "secondary": b})` requires a shared set of capabilities. It tries another approved route on specific transport or service errors before the first response. Subsequent tool turns remain pinned. Configure only routes approved for the tenant and restrict automatic retries to inference without provider-side mutations. The SDK does not implement transparent mid-run migration.

For Pydantic AI, OpenAI Agents SDK or Google ADK, install the adapters extra and wrap an existing agent with `PydanticAI`, `OpenAIAgents` or `GoogleADK` from `runbricks.extras.frameworks`. Pass the wrapper as the model for a single, read-only invocation. These opaque adapters do not intercept vendor-internal tools. An external agent with side effects belongs behind a write-classified tool or a separately enforced service boundary.

## Run, wait, delegate

```python
from runbricks import Team
from runbricks.demo import build

async def example():
    async with build() as app:
        customer = app.instance("tracking", "customer-42")
        await customer.send("Track 1042")
        history = await customer.history()
        team = Team(app, ["tracking", "triage"], parallel=True)
        first, second = await team.run("Track 1042", key="request-123")
        return history, first.output, second.output
```

An instance persists the most recent 24 completed exchanges scoped to tenant, subject, agent and session. It can pause, resume and archive new intake. The runtime rejects overlapping runs in the same session. Sequential teams pass output to the next member, stop on wait or failure and can be re-entered with the same key. Parallel teams return one result per member.

`app.submit` returns a RunHandle with get, wait, trace, events and cancel. `app.stream` yields ordered execution events. Native HTTP model calls currently buffer each turn. CallAssembler is available to custom streaming codecs. Workflows support a sequence of functions taking `value` and optional `ctx` and returning JSON-compatible data.

`ContextPipeline` composes context transformations. `RetrievalStarter` provides local keyword retrieval for small trusted collections. `Memory` stores JSON values scoped to a principal and namespace. `app.on("*")` observes emitted segment events. Use the durable trace for all state transitions. Attach model middleware via `app.middleware.append(handler)`, with arguments `kind, ctx, request, next_call`. A tool policy registered via `@app.policy` receives `ctx, tool, call` and must return True to allow execution.

## Schedules and alerts

`await Schedules(app).create("report", "tracking", "1042", at=time.time(), every=3600)` schedules an hourly run. Run the worker CLI for the same database and tenant. Each poll enqueues a single missed tick per due schedule. Repeated ticks use the same idempotency key. The reference scheduler scans up to 10,000 enabled schedules and stores the originating principal. Use current grant checks for long-lived automation.

`Alerts(app, AlertRule("failures", lambda e: e["name"] == "run.failed"), notify=callback)` stores tenant-scoped incidents, groups by release and agent, and applies a cooldown. Notifications are best effort. Use an outbox and a monitored receiver for critical paging.
