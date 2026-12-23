# Implementation status · 0.1.0a2

This build is suitable for SDK experimentation, a local demo and integration testing. No hosted model credits, production infrastructure, customer data or external notifications were used during verification. The architecture catalog is a product proposal. The table below describes the code in this checkout.

| Area | Implemented | Limits and remaining work |
|---|---|---|
| Application | Public agent, workflow, tool, model and store interfaces. Functions, classes, decorators, YAML and JSON. CLI scaffolding, structured plans and component discovery. | Four factory scopes. Plans use declared versions. Signed plugin distribution, ten lifecycle scopes, installable marketplace and automatic dependency lockfiles remain open. |
| Agents | Native bounded turn loop, typed results, tool receipts, read retries, context pipeline, fallback at first response, instance histories, teams and deterministic workflows. | General graph execution, task planning, realtime media, token streaming through built-in provider clients, cross-provider checkpoint conversion and persistent mailboxes remain open. |
| Integrations | OpenAI Responses, Anthropic Messages and Gemini Interactions codecs, custom FunctionModel and HTTPModel. Pydantic AI, OpenAI Agents and Google ADK wrappers. | HTTP contract fixtures and local model doubles only. No live provider compatibility claim. External loops are opaque. |
| Reliability | SQLite and PostgreSQL, claim leases, release fences, cancellation, idempotency keys, persisted approvals, receipts, operator reconciliation and interval scheduling. | Use a separate store namespace per application. The reference queues use polling, indexed pages and tenant locks. No general exactly-once guarantee, no automatic reconciliation of uncertain writes and no production failover validation. |
| Deployment | Inline and queue-only APIs, multi-process workers with tenant and fleet filters, Temporal and Hatchet dispatch, Terraform fleet CRUD, Helm chart and a namespaced Kubernetes fleet reconciler. | A live cluster, image build, OpenTofu, multi-region management, reserved capacity and automated autoscaling remain unverified or unimplemented. |
| Security | Bound principals, RS256 JWT verification, tool grants, custom policy checks, per-tenant stores and overrides, restricted no-import WebAssembly. | Trusted host code and declarative manifests only. No arbitrary Python upload sandbox, built-in directory synchronization, vault, database RLS provisioning, credential rotation, compliance certifications or independent security review. |
| Operations | Studio with worker health, drain and tenant limits, execution-event stream, approvals, traces, audit records, incident deduplication, OpenTelemetry export, exact match evaluation, custom scoring, release routing and rollback for new sessions. | Static demo fixtures. Historical metrics across a real worker fleet, sensitive content capture, trace-based replay, automated evaluation gates, billing-grade budgets and full incident orchestration remain open. |
| Interfaces | HTTP, SSE, WebSocket run events, optional gRPC, stdio MCP and tool wrapper for an existing MCP session. | Generic protobuf envelopes. No A2A discovery, broker-backed events, full MCP federation or blanket admin access. |

## Verification

- Python 3.12. The full local suite passed 46 tests with an embedded PostgreSQL server and a Temporal development server. Optional tests skip when their dependencies are unavailable.
- A separate embedded Hatchet engine with a worker process executed a simulated order lookup. Subprocess tests recovered an interrupted read and sent an interrupted write to review without repeating the effect.
- Browser tests at 1410 and 390 pixels exercised the simulated refund, review and approval, a fleet traffic update and rollback, fixture comparison, plan inspection, audit history, tenant limits, queueing with both workers drained and execution on resume.
- The Go provider built and passed go vet. Terraform 1.12.2 applied and updated a fleet, returned no drift after both operations and removed the routing record. Helm 3.17.3 linted and rendered the controller-enabled chart with two worker replicas. A controller test exercised the REST reconciliation path against an in-process application.
- In separate local runs of `python examples/worker_load.py --count 300` and the same command with `--postgres`, three worker processes shared two synthetic tenant queues. Each worker had four slots. Each tenant had a three-run cap. The sampled peak was three active leases for each tenant on each backend. All 600 simulated lookups returned the expected result, each with one claim event. These runs measure a single machine with deterministic local functions and small payloads. The timed window includes submission and queue draining. It excludes startup and result verification.

| Backend | Runs | Elapsed | Runs per second | Completed by each worker |
|---|---:|---:|---:|---|
| SQLite file | 300 | 2.350 s | 127.65 | 81, 83, 136 |
| Local PostgreSQL | 300 | 3.251 s | 92.29 | 98, 99, 103 |

These measurements cannot predict production capacity. Remote models, token quotas, network partitions, cluster scheduling and sustained hot tenants were outside this test.

Before production use, verify permissions against your tenant boundary, configure live revocation, simulate real external side effects in a test system, test state migration and disaster recovery, measure workload-specific capacity, and use a hardened deployment with scoped workload identities and protected data.
