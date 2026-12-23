# RunBricks architecture reference
> Planning reference only. See [current implementation status](status.md) for shipped behavior.

Design proposal · 12 December 2026. Examples and gates are illustrative.

This proposal covers embedded, standalone and distributed operation in one release. Developers can build a complete application through the public SDK. The local profile uses lightweight defaults and requires no external infrastructure.

## Fleet operations

### The unit of control

**One agent, many fleets**

A fleet is a set of deployments operated together, typically for one environment, region or isolation boundary. The same support agent can serve multiple fleets. Tenants own data and permissions. Fleets decide where eligible work runs.

**What an instance means**

An agent definition describes behavior. A release freezes code, model binding, tools and configuration references. A deployment sends traffic to a release in a fleet. Workers are replaceable processes. A session holds conversation state. Each invocation creates a run with one or more attempts. A suspended run may have no active worker.

**Stateful agents**

For a long-lived assistant or device, give the logical instance its own ID, state, mailbox and concurrency rule. Lease execution to workers as needed. Do not keep a process alive for every idle conversation.

**Two levels of operation**

Each cluster runs agents locally. An optional central management service tracks releases, permissions, fleet health and changes. Local development needs neither that service nor a database server. Keep customer content in the execution region unless expressly permitted to export it.

**How control flows**

Studio, Python, CLI, Terraform and the operations MCP server call one versioned management API. It validates the caller, creates a plan with fixed target IDs, checks approvals and sends a versioned command. Controllers acknowledge actual outcomes for each target.

### A model change across three fleets

**1. Establish the baseline**

Illustrative scenario. Support runs in two US fleets and one EU fleet. A new model is approved for US traffic only. The EU fleet stays on the old release. A restricted US tenant also stays pinned, even though it shares a fleet with eligible tenants.

**2. Assess compatibility**

Resolve the candidate revision, region, tool schema, maximum context, structured output and data rules. Compare cost per successful task. A provider exposing only mutable aliases must be marked as best-effort reproducibility.

**3. Test without side effects**

Replay approved cases with fixed tool responses, a frozen baseline and the same rubric. Shadow live inputs only where permitted, using isolated state, bounded spend and no external writes. If isolation is unavailable, skip shadowing.

**4. Route eligible new sessions**

Example progression of 5%, 25%, then 100% in one fleet, followed by the second. Keep the assignment stable for a session and retain the old release for open runs. Recheck authorization on every sensitive action, even on old releases.

**5. Decide using evidence**

Compare intent completion, policy failures, latency, tool errors and cost by cohort. A severe violation stops new exposure immediately. Require enough representative outcomes, an observation window and approval before advancing. Sparse data means hold.

**6. Roll back precisely**

Reset eligible new traffic to the previous release. Check availability of the old model first. For active sessions, continue only if still safe and supported, otherwise pause for a compatible migration. Reconcile any uncertain writes separately.

### Identity and tenant routing

**Sign in and select**

Verify a human, application, worker or external client. Resolve tenant membership on the server. A request’s tenant selector cannot grant membership. Trusted embedded apps need an explicit identity boundary too.

**Limit each action**

For an operator, evaluating a fleet can be allowed while deploying to it is denied. For a delegated agent, access is the intersection of the caller’s current grant, the agent’s declared tools, the workload role and tenant policy. Background work uses a named service identity and explicit grant.

**Choose the components**

A public tenant resolver maps the verified tenant to a profile. One tenant can use a shared model and row-isolated database, another a dedicated model, schema and key, and a third an isolated database and worker pool. Reject overrides that loosen mandatory policy.

**Protect every path**

Include queues, files, vector search, cache entries, logs, evaluation datasets, traces, restores, event subscriptions and MCP. A table name or tenant filter alone provides insufficient protection. Use scoped credentials and test the underlying grants.

**Enforce outside untrusted code**

A plugin running in the host process can access host resources. Reserve that mode for trusted code. Enforce restrictions on untrusted extensions through isolated execution, restricted credentials and a mediated tool or data gateway.

### An incident from detection to recovery

**Detect**

A fleet shows rising queue age and fewer ready workers after an upgrade. Combine telemetry with deployment history. Show the last heartbeat and distinguish unknown status from confirmed failure.

**Contain**

Freeze promotion, page the owning team, limit new intake and drain the bad revision. Track which workers confirmed the stop and which are unreachable. Keep unaffected fleets serving.

**Recover**

Restore the last compatible release if still allowed. Reissue safe tasks using original operation IDs. If a worker disappeared after a payment provider accepted a request, check the provider receipt before any retry. Escalate an unknown outcome if the provider cannot deduplicate or confirm.

**Verify**

Confirm capacity, queue age, cost and completion quality have recovered. Verify there are no unexplained outstanding operations. Record the incident, test an approved redacted regression case and close the alert.

## Design decisions

### Three proposed defaults to review

**01  Trace privacy**

Start with metadata only. Let a tenant administrator opt into short, redacted diagnostic capture with access logs and retention limits. Never retain private reasoning, credentials or opaque provider state in traces.

**02  Required provider features**

Block deployment if a required feature is missing. Permit a named, tested alternative only when explicitly allowed and safe. Surface the effective contract in the plan and trace.

**03  Fallback during an active run**

Prefer switching at the start of a new session. Allow mid-run recovery only at a compatible checkpoint with known tool outcomes, valid permissions and portable state. Pause if safety is unclear.

### Decisions already made

**Agent lifetimes**

Support both stateless calls and persistent, individually addressable agents with durable state and shared workers.

**Deployment**

Support centralized and decentralized deployments, including customer-owned infrastructure. Offer Kubernetes-native integration and a lightweight local profile.

**Custom executable components**

Users choose how they supply and configure components, including custom providers. Require an approved sandbox for untrusted code. Organizations set minimum isolation requirements.

**Operational autonomy**

Allow configurable scaling, recovery and optimization. Require production approvals by default for behavior changes and support bounded automatic containment.

**Disconnection**

Honor application-specific offline policies within central limits. Allow bounded, preauthorized low-risk work while disconnected. Fail closed when a required permission cannot be established.

**Scale targets**

Explore one million registered instances, 10,000 active executions, 100,000 connections, 1,000 or more tenants, 10,000 definitions, 1,000 fleets, multi-month workflows and 99.95% management availability. These are benchmark goals. Each needs a workload, resource budget and measurement window.

### Proposed release acceptance tests

**Local to production**

A beginner completes the offline quickstart in five minutes. The same agent code runs with a durable executor and a different transport. Unsupported required capabilities fail before startup.

**Extension parity**

An independent package implements a provider using only the public API. It passes the same contract tests as a built-in provider and can be bound to just one tenant.

**Cross-tenant isolation**

Two customers reuse session, file and tool IDs. Test every path from a delayed job to a trace export and an MCP request. Verify denial after a user loses membership while an approval is pending.

**Fleet change**

Promote one release across two eligible fleets. Keep a restricted tenant and a third fleet pinned. Simulate a quality regression, stop promotion and verify the recorded revision for each run.

**Partial failure**

Interrupt one controller and kill a worker immediately after a write. Report uncertain state, resolve it from a receipt or require review, then restore a tenant from backup without crossing tenant boundaries.

**Management parity**

Use the console, SDK, CLI and MCP to request the same unauthorized mutation. Verify denial on every path. Confirm Terraform changes observe the same policy and that plans contain no live memory or secret values.

**Provider conformance**

Run the same refund tool through three APIs and a custom adapter. Force partial streams, mixed-up IDs, policy denials, missing capabilities and provider-managed tools. A rejected or incomplete request must make zero writes.

**Trace isolation**

Drop telemetry, resume a run after approval and inspect the audit record. Verify that one customer cannot read another’s traces and that no payload, secret or continuation token leaves metadata-only mode.

## Provider traces

One refund, three provider APIs. These fragments show successful results for the same issue_refund tool. The examples use synthetic data. They do not represent the default trace contents.

### OpenAI Responses

A function_call item supplies arguments as a JSON string. The function_call_output references call_id. The output item’s own id serves a different purpose.

```json
{
  "type": "function_call_output",
  "call_id": "call_demo",
  "output": "{\"status\":\"processed\"}"
}
```

[Provider guide](https://developers.openai.com/api/docs/guides/function-calling)

### Claude Messages

Read the tool_use block and its input object. Return a tool_result with the matching tool_use_id in the next user message. Group parallel results correctly.

```json
{
  "role": "user",
  "content": [
    {
      "type": "tool_result",
      "tool_use_id": "toolu_demo",
      "content": "{\"status\":\"processed\"}"
    }
  ]
}
```

[Provider guide](https://platform.claude.com/docs/en/agents-and-tools/tool-use/handle-tool-calls)

### Gemini Interactions

Read the function_call step. Submit a function_result with name, call_id and typed result content. This stateful example links the next request to the prior interaction.

```json
{
  "previous_interaction_id": "interaction_demo",
  "input": [
    {
      "type": "function_result",
      "name": "issue_refund",
      "call_id": "call_demo",
      "result": [
        {
          "type": "text",
          "text": "{\"status\":\"processed\"}"
        }
      ]
    }
  ]
}
```

[Provider guide](https://aistudio.google.com/docs/function-calling)

### Approved

Assemble tool request (420 ms, Arguments complete) → Validate input (6 ms, Schema v3 passed) → Check permission (12 ms, Approval verified) → Execute in sandbox (330 ms, Receipt confirmed) → Send tool result (54 ms, Result accepted)

One confirmed refund. Encode the receipt for the original provider using its call identifier.

### Interrupted stream

Assemble tool request (310 ms, Stream interrupted)

Zero writes. Discard incomplete tool arguments. Start a fresh inference attempt only within the retry budget.

### Permission denied

Assemble tool request (420 ms, Arguments complete) → Validate input (6 ms, Schema v3 passed) → Check permission (12 ms, Denied by tenant policy)

Zero writes. Record the denial in the audit log. If the protocol requires a reply, return a sanitized tool error.

### Lost acknowledgment

Assemble tool request (420 ms, Arguments complete) → Validate input (6 ms, Schema v3 passed) → Check permission (12 ms, Approval verified) → Execute in sandbox (520 ms, No receipt received) → Check external status (142 ms, Outcome uncertain)

The refund may already have succeeded. Pause and reconcile against the external system using the original operation key. A new provider call ID does not justify a retry.

## Component map

236 responsibilities in 27 categories. Multiple responsibilities may share one package or process.

- **Core rule** — A guarantee every compatible implementation must keep.
- **Extension** — A replaceable implementation behind a public contract.
- **Service** — An operational responsibility that can share a process with others.
- **Interface** — A way to develop, operate or test the system.

### Build

#### 01 · Application & components

| Responsibility | Type | Expected behavior |
|---|---|---|
| Application definition | Core rule | Describe agents, routes, dependencies, policies and defaults through the public Python API. Configuration files resolve to the same definition. |
| Native agent | Core rule | Own a usable Agent interface for instructions, dependencies, tools, typed results, runs and streams. Make the loop replaceable. |
| Component contracts | Core rule | Describe a small role, typed inputs and outputs, version, capabilities, dependencies, scope and permissions. Minimal extensions implement only their role. |
| Registry and resolution | Core rule | Resolve named providers, plugin discovery, defaults, overrides, conflicts and cycles. Show where each effective setting came from. |
| Lifecycle and ownership | Core rule | Separate process, deployment, tenant, session and run scope. Start in dependency order, unwind cleanly on failure and close in reverse. |
| Capability checks | Core rule | Match requirements such as durable pause, streaming, tool interception and tenant filtering against each adapter. Reject unsafe combinations before launch. |
| Events and hooks | Core rule | Version event payloads, order middleware, distinguish blocking checks from observers, and define observer timeout and failure behavior. |
| Configuration sources | Extension | Support code, environment, validated files and remote configuration with typed secret references, precedence and restart rules. |
| Extension packaging | Extension | Discover third-party Python packages explicitly. Verify compatibility and permissions before any registration code executes. |
| Component inspector | Interface | Show the resolved dependency graph and unsupported features for a specific environment and tenant, with secrets hidden. |

#### 02 · Agent behavior & coordination

| Responsibility | Type | Expected behavior |
|---|---|---|
| Execution loop | Extension | Choose a native loop implementation, a custom step function or an existing engine. Specify stopping conditions and tool dispatch. |
| Framework adapters | Extension | Host Pydantic AI, OpenAI Agents SDK, Google ADK or user agents. Publish the controls each integration can actually enforce. |
| Instruction templates | Extension | Version prompts, typed variables, locales, examples and ownership. Resolve a template digest for a release. |
| Output contracts | Extension | Parse structured results, validate schemas, control repair attempts and surface typed failures. |
| Planning and routing | Extension | Select a workflow, specialist or deterministic function based on allowed routes and task needs. |
| Multi-agent coordination | Extension | Support delegation, handoff, parallel tasks, joins, supervisors and shared state with depth and budget limits. |
| Child task context | Core rule | Pass restricted identity, traces, deadlines, cancellation and allocated budget through the parent and child run tree. |
| Interaction modes | Extension | Support single requests, streams, realtime audio and video, background tasks, batches, periodic jobs and continuous services. |
| Conversation ownership | Extension | Choose whether sessions serialize turns, allow concurrent branches, merge results or reject conflicts. |

#### 03 · Models & inference

| Responsibility | Type | Expected behavior |
|---|---|---|
| Provider clients | Extension | Adapt hosted models, self-hosted endpoints, on-device inference and deterministic fakes. Normalize useful metadata and retain provider extensions. |
| Model catalog | Service | Track model IDs, exact revisions where available, lifecycle notices, modalities, regions, prices, context windows and data policies. |
| Model routing | Extension | Select by task, tenant allowlist, region, latency or budget. Resolve aliases within an approved release and record the actual model. |
| Capability probes | Extension | Test structured outputs, tool use, token counting, streaming, multimodal support and required limits before promotion. |
| Prompt and response cache | Extension | Key caches by revision, prompt, relevant context, permissions and tenant. Apply retention and invalidation rules. |
| Fallback policy | Extension | Permit only approved substitutes. Define failure behavior if the pinned revision disappears or a region becomes unavailable. |
| Provider traffic controls | Extension | Meter requests, concurrent streams, tokens and batch sizes by provider account. Respect retry hints and coordinate limits across workers. |
| Specialized inference | Extension | Support embedding models, reranking, speech recognition, synthesis, moderation and multimodal transforms as independent dependencies. |
| Model retirement | Service | Track affected fleets, pinned runs and end dates. Validate replacements and alert owners before an old revision stops working. |

#### 04 · Provider contracts & tool calls

| Responsibility | Type | Expected behavior |
|---|---|---|
| Portable tool interface | Core rule | Define a tool once using a typed input schema, result, error, authorization, timeout and side-effect class. Keep provider-specific message objects out of application code. |
| Provider bindings | Extension | Bind an endpoint, API family, version, model, credential reference, transport and behavior profile per environment or tenant. Record the resolved adapter revision for each run. |
| Contract adapters | Extension | Encode requests and decode responses through a public interface. Support a built-in adapter, a partial override such as a tool formatter, or a complete implementation for a private endpoint. |
| Schema translation | Extension | Translate supported JSON Schema features and tool selection modes. Explain unsupported constraints by field. Require explicit policy for emulation, then validate the complete arguments locally. |
| Tool execution ownership | Core rule | Distinguish tools executed by RunBricks, a framework or a remote provider. Use one executor. Block integrations that cannot enforce required pre-execution checks or isolation. |
| Stream assembly | Extension | Join interleaved argument fragments by response and call index or ID. Wait for the documented completion signal and discard incomplete calls. Explicitly handle duplicate events. |
| Result encoding | Extension | Match every result or error to its originating call. Preserve provider-specific IDs, content blocks, ordering, grouping requirements and continuation state. |
| Private continuation state | Extension | Keep opaque provider state in protected provider-scoped storage with expiry. Preserve required fields without exporting sensitive state into traces or sending it to a different provider. |
| Error and usage mapping | Extension | Translate rate limits, refusals, invalid schemas, timeouts, truncation and token usage into typed events while preserving safe provider codes and reporting missing cost data. |
| Mid-run failover | Core rule | Switch only at a compatible boundary. Never feed another provider opaque state or replay writes blindly. Check the operation ledger before retrying across models. |
| Adapter certification | Interface | Run public contract fixtures for parallel calls, schema differences, cancellation, malformed streams, hosted tools, errors and results. Record tested versions per API, model and deployment. |

#### 05 · Context, memory & knowledge

| Responsibility | Type | Expected behavior |
|---|---|---|
| Context assembly | Extension | Select messages, documents and tool results within token and disclosure limits. Separate instructions from untrusted content. |
| Compaction | Extension | Summarize or prune old context with source references, loss indicators and a policy for sensitive fields. |
| Working and session memory | Extension | Manage temporary state, conversation histories, turn ordering, version conflicts and expiration. |
| Long-term memory | Extension | Control who can write, review, correct, recall and forget user, tenant or agent memories. Preserve provenance. |
| Ingestion connectors | Extension | Read approved data sources incrementally with change cursors, deletions, provenance and inherited access rules. |
| Document preparation | Extension | Parse files, extract text, chunk, label and deduplicate while preserving source locations and classification. |
| Indexing | Extension | Build and refresh keyword, vector and graph indexes. Isolate embedding versions and support backfill and cutover. |
| Retrieval | Extension | For retrieval-augmented generation (RAG), apply tenant and object permissions during search, combine results, rerank, filter and cite sources. Recheck permissions when serving cached results. |
| Knowledge maintenance | Service | Monitor freshness, invalid connectors and stale permissions. Rebuild indexes, reconcile deletes and report freshness to owners. |

#### 06 · Tools, skills & external actions

| Responsibility | Type | Expected behavior |
|---|---|---|
| Tool registry | Extension | Describe schemas, side effects, owner, version, permission requirements, timeouts and safe retry behavior. |
| Tool runner | Extension | Validate arguments, authorize the exact operation, apply resource limits, validate results and record receipts. |
| Skills and bundles | Extension | Package instructions, resources and optional code with provenance, dependencies and permission review. |
| External service connectors | Extension | Integrate databases, SaaS, files, browsers and external APIs using per-tenant credentials with scoped permissions. |
| Execution sandbox | Extension | Select a sandbox provider for untrusted code. Require policy-approved isolation, temporary scoped credentials, restricted egress, CPU and memory limits, deadlines and verified cleanup. |
| Component installation | Extension | Allow trusted code bindings, signed packages, dynamic installation or remote components. Bind the reviewed version to the release. Reject untrusted code when no compliant sandbox is available. |
| Approval workflows | Extension | Pause on sensitive actions, bind approval to actor, tenant, payload digest and expiry, and recheck permission on resume. |
| Effect ledger | Core rule | Record an operation key and outcome, distinguish unknown outcomes from failures, and avoid blindly repeating external writes. |
| Reconciliation and compensation | Extension | Check external state after ambiguous completion and offer a reviewed corrective operation when reversal is possible. |


### Run

#### 07 · Transports & messaging

| Responsibility | Type | Expected behavior |
|---|---|---|
| HTTP and SSE | Extension | Expose typed request and streaming endpoints with authentication, idempotency keys, pagination and resume cursors. |
| WebSocket and realtime | Extension | Authenticate connections, refresh authorization, bound buffers, support backpressure and specify behavior on disconnect. |
| gRPC | Extension | Map typed methods and streams to run operations with deadlines, errors, metadata and cancellation. |
| Local embedding | Extension | Offer direct sync and async Python calls, a test client and integration with existing application servers. |
| Broker bindings | Extension | Connect to queues, topics and event buses. Define routing, ordering, acknowledgments, dead letters and redelivery limits. |
| Webhooks | Extension | Sign and verify deliveries, check freshness, deduplicate and retry failures with a replay record. |
| Agent-to-agent protocol | Extension | Expose A2A agent cards, capability discovery, tasks and artifacts with delegated authorization and per-peer trust. |
| Wire contracts | Core rule | Version messages and errors, propagate trusted context separately from payloads and negotiate capabilities without losing provider-specific features. |

#### 08 · RunBricks MCP

| Responsibility | Type | Expected behavior |
|---|---|---|
| MCP client | Extension | Let agents invoke approved external tools, read resources and use prompts. Isolate servers, credentials and discovery results by tenant. |
| Application MCP server | Interface | Expose selected agent actions as MCP tools and approved outputs as resources. Keep operational tools separate. |
| Operations MCP server | Interface | Let an authorized assistant list fleets, inspect redacted traces, compare releases, fetch evaluation reports and propose rollouts. |
| MCP transports | Extension | Support local stdio with a scoped local identity and Streamable HTTP with server-specific OAuth authorization, defined sessions and cancellation. |
| MCP tool policy | Core rule | Filter discovery and authorize every operation at execution time. Treat tool descriptions and external data as untrusted. |
| MCP credential broker | Extension | Use tokens intended for each server. Obtain separate downstream credentials, restrict consent by resource and prevent token passthrough. |
| MCP server registry | Service | Track approved servers, owners, schema changes, health and revocation. Require review when a tool gains sensitive capabilities. |
| MCP change approvals | Interface | Create a change proposal with target, digest and expiry. Route changes through the same authorized management API as Studio, CLI and Terraform. |

#### 09 · Workflow & durability

| Responsibility | Type | Expected behavior |
|---|---|---|
| Run state machine | Core rule | Define accepted, queued, running, waiting, completed, failed, cancelled and interrupted transitions with durable run IDs when supported. |
| Local executor | Extension | Run in-process with lightweight storage and no external service. Report precisely what survives process loss. |
| Durable executor | Extension | Integrate workflow engines such as Temporal or Hatchet through explicit capability contracts for retries, waiting and replay. |
| Workflow composition | Extension | Support directed acyclic graphs (DAGs), sequential steps, branches, maps, joins, loops, subworkflows, compensation and partial results. |
| Checkpoints and resume | Extension | Persist compatible state and release identity. Distinguish whole-run retry from step recovery and gate incompatible migrations. |
| Timers and signals | Extension | Wait for external events, approvals, schedules or deadlines without occupying a worker. Handle duplicate, late and expired signals. |
| Cancellation | Core rule | Propagate cancellation and deadlines to children and tools. Record work that could not be stopped. |
| Retry policy | Extension | Classify faults and use bounded retries, jitter, timeout budgets and a single retry owner per operation. |
| Scheduling | Extension | Handle cron, time zones, missed ticks, overlapping runs, backfills, batch manifests and scheduled-event deduplication. |

#### 10 · Workers & reliability

| Responsibility | Type | Expected behavior |
|---|---|---|
| Worker registration | Service | Advertise capabilities, revision, region, capacity and readiness. Distinguish a healthy process from one eligible for this task. |
| Placement | Extension | Match task requirements to worker pools, isolation, available capacity, model availability and data region. |
| Admission and backpressure | Extension | Bound queued work and connections. Defer, reject or shed low-priority work with retry advice when capacity runs out. |
| Fair scheduling | Extension | Limit per-tenant and per-fleet concurrency, reserve capacity and prevent starvation across priority classes. |
| Heartbeats and leases | Service | Expire missing workers and fence late writers. Recover work using the execution provider’s lease semantics. |
| Failure isolation | Extension | Apply circuit breakers, separate concurrency pools, timeout budgets and fallback paths by dependency. |
| Dead-letter handling | Service | Quarantine poison messages, inspect sanitized errors and redrive approved work with the original operation identity. |
| Worker drain | Service | Stop assigning work before maintenance. Complete, checkpoint, transfer or flag unfinished tasks within a grace period. |
| Autoscaling | Service | Scale eligible pools by oldest queued job, concurrency, throughput and saturation. Apply cooldowns, warm capacity and budget ceilings. |

#### 11 · State & persistence

| Responsibility | Type | Expected behavior |
|---|---|---|
| Relational and document stores | Extension | Provide local SQLite and external storage adapters with explicit transaction, consistency and isolation guarantees. |
| Object and artifact storage | Extension | Store attachments, large results and release bundles through signed, scoped references with expiry and integrity checks. |
| Cache and coordination | Extension | Scope caches, locks, leases and counters to the right tenant and release. Set timeouts and invalidation behavior. |
| Event history | Extension | Separate replayable domain events, transient progress messages and immutable security audit records. |
| Transactional delivery | Extension | Use inbox and outbox patterns or engine-native equivalents to avoid losing event notifications during state updates. |
| Concurrency controls | Extension | Expose conditional writes, revision conflicts, deduplication windows and supported transaction boundaries. |
| Schema migration | Service | Plan compatible changes across tenants, checkpoint formats and indexes. Resume failed batches and track progress. |
| Connection lifecycle | Service | Bound pools, rotate credentials, reset tenant context before reuse and close idle connections. |


### Protect

#### 12 · Authentication & identities

| Responsibility | Type | Expected behavior |
|---|---|---|
| Workforce sign-in | Extension | Connect enterprise SSO through OpenID Connect (OIDC) or a SAML identity broker. Support MFA and fresh sign-in for high-impact changes. |
| End-user authentication | Extension | Verify users of a hosted app or accept an authenticated principal from a trusted embedded host. Check issuer, audience, signature and expiry. |
| Directory lifecycle | Extension | Map enterprise groups to memberships, provision through SCIM and revoke sessions and grants on deactivation. |
| API access | Extension | Issue scoped service credentials and expiring keys for automation. Hash stored API keys, rotate and revoke with an audit record. |
| Workload identity | Extension | Identify the actual service, worker or deployment using short-lived credentials, federation or mutual TLS (mTLS). |
| Actor and delegation context | Core rule | Record the initiating person, calling service and acting agent. Preserve who delegated which actions for how long, across queues and child agents. |
| Token exchange | Extension | Obtain audience-bound downstream tokens with minimal scope. Revalidate grants on resume and avoid storing bearer tokens in checkpoints. |
| Session management | Extension | Handle sign-out, idle timeout, revocation and reauthentication for long-lived streams and administrative sessions. |
| Local identity | Extension | Provide a loopback-only developer identity and fixtures. Reject that identity on a production listener. |

#### 13 · Authorization & governance

| Responsibility | Type | Expected behavior |
|---|---|---|
| Enforcement points | Core rule | Require checks at management APIs, run admission, delegation, tool execution, data access, trace reads, export and resume. Restrict bypass routes. |
| Policy engine | Extension | Support role-based access (RBAC), attributes (ABAC) and relationships (ReBAC) for object access. Support custom or external policy providers. |
| Decision inputs | Core rule | Evaluate principal, workload, tenant, target resource, action, environment, region, data labels, budget and current approval. |
| Delegation limits | Core rule | Intersect the caller’s grant, agent permissions, workload permissions and current tenant restrictions. Deny unapproved capabilities. |
| Production approvals | Extension | Require independent sign-off for sensitive promotions, exports and exceptions. Reject expired approvals and changed targets. |
| Emergency access | Extension | Support short-lived audited break-glass grants, explicit justification, notification and mandatory follow-up review. |
| Policy distribution | Service | Version and test policy bundles. Enforce bounded freshness, revocation and fail-closed behavior for privileged actions during outages. |
| Audit records | Service | Record who requested, approved, attempted and completed a change, including resource, decision, policy version and redacted evidence. |
| Access review | Interface | Show effective access and the rule behind a decision. Preview a policy change and periodically recertify privileged roles. |

#### 14 · Tenancy & isolation

| Responsibility | Type | Expected behavior |
|---|---|---|
| Tenant resolution | Core rule | Resolve a verified membership or trusted service binding. Treat a tenant ID in a request only as a selection within allowed memberships. |
| Resource ownership | Core rule | Assign tenant, organization and environment to protected resources. Keep customer ownership independent of fleet placement. |
| Code-level routing | Extension | Let application code select registered components from a trusted tenant profile. Validate choices against non-overridable restrictions. |
| Per-tenant component sets | Extension | Override model, tools, vector store, credentials, policy, limits or executor. Cache scoped instances safely and evict them on configuration changes. |
| Shared rows | Extension | Use tenant-aware keys, indexes, constraints and queries. Add database row-level security (RLS) where available and test connection reuse. |
| Separate tables or schemas | Extension | Route through a trusted mapping to pre-provisioned namespace names. Restrict database grants and migrate each tenant safely. |
| Separate databases | Extension | Provide tenant-specific credentials, connection pools, keys, backup policies, restore procedures and regional endpoints. |
| Compute isolation | Extension | Choose shared workers, dedicated pools, separate processes or isolated clusters and accounts based on tenant trust and contracts. |
| Secondary data isolation | Extension | Scope cache keys, indexes, files, queues, traces, evaluations, secrets, checkpoints, model caches and asynchronous work. |
| Tenant lifecycle | Service | Provision, import, move, suspend, export, erase and restore tenant data with auditable cutovers, deletion evidence and rollback checkpoints. |
| Isolation verification | Service | Test two tenants using identical resource IDs across API, async execution, retrieval, admin tools, telemetry, reporting and restore. |

#### 15 · Secrets, privacy & safety

| Responsibility | Type | Expected behavior |
|---|---|---|
| Secret providers | Extension | Resolve secret references at use time through local or enterprise vaults. Separate credentials by tenant, tool and environment. |
| Encryption and keys | Extension | Protect data in transit and at rest. Support tenant-managed keys, rotation, revocation and re-encryption workflows. |
| Data handling rules | Extension | Label inputs, apply region and provider restrictions, prohibit disallowed exports and enforce retention by data class. |
| Redaction | Extension | Mask sensitive content including personal data (PII) before logging, sending alerts, capturing evaluation examples or exporting debug files. Keep content capture opt-in. |
| Input and output checks | Extension | Inspect untrusted files, instructions and model outputs. Validate schemas, flag sensitive data and route uncertain cases to review. |
| Network and resource controls | Extension | Restrict egress destinations and file access, constrain tool compute and limit which services an extension can reach. |
| Retention and deletion | Service | Apply retention, consent, holds and deletion propagation to primary stores, replicas, indexes and backup expiration. |
| Evidence and audit export | Service | Send protected records to a customer-controlled destination with integrity checks, access logs and documented retention. |


### Operate

#### 16 · Fleet management

| Responsibility | Type | Expected behavior |
|---|---|---|
| Fleet directory | Service | Group deployments by app, region, environment, tenant class and owner. Support explicit membership, labels and saved views. |
| Fleet groups | Service | Select multiple fleets across clusters and accounts. Freeze the resolved target IDs and versions before approval to prevent scope drift. |
| Deployment registry | Service | Bind an immutable application release to a target fleet, allowed overrides, traffic shares and worker pools. Allow old and new releases to coexist. |
| Desired and actual state | Service | Compare requested and observed revision, capacity and health. Detect drift, identify the resource owner and reconcile authorized differences. |
| Regional controller | Service | Report status without uploading raw conversations. Run approved workloads locally under a bounded policy cache when disconnected. |
| Fleet commands | Service | Pause intake, cap concurrency, drain, resume, quarantine or roll back named targets. Show exact affected work before committing. |
| Bulk operations | Service | Execute changes in bounded batches with stop conditions, idempotent operation IDs and explicit per-target success, skip or failure. |
| Emergency stop | Service | Disable tools, model routes or new runs at a defined scope. Distinguish stop requests from confirmed worker acknowledgments. |
| Fleet explorer | Interface | Drill from organization to fleet, deployment, worker, run and trace. Display desired versus ready capacity, waiting work, active version mix and last contact. |

#### 17 · Releases & model upgrades

| Responsibility | Type | Expected behavior |
|---|---|---|
| Immutable releases | Service | Record code digest, component versions, prompts, tools, model binding, schema and configuration references. Track mandatory policy updates separately. |
| Change planner | Service | Compare the running and desired release. List permission changes, tenant impact, state compatibility, model availability and cost estimates. |
| Eligibility rules | Extension | Respect model allowlists, hardware, data residency, context size, structured output, tool support, budget and each tenant’s upgrade preferences. |
| Release evaluation | Service | Require comparable pinned datasets and graders, representative cohorts and a minimum sample before deciding on promotion. |
| Shadow execution | Service | Replay allowed traffic in isolation. Disable external writes, use tool fixtures, protect private data and cap duplicate inference spend. |
| Canary routing | Service | Assign a small share of eligible new sessions to a candidate with stable routing. Avoid splitting the same conversation across releases. |
| Run and session pinning | Service | Record resolved model revision when available, workflow code and state format. Preserve compatible old workers or pause explicitly for migration. |
| Promotion gates | Service | Use quality, error, safety, latency and cost limits by tenant cohort, plus approval and an observation window. Pause if evidence is inadequate. |
| Rollback and recovery | Service | Move new work back to the approved baseline. Reconcile affected live runs, external actions and data changes separately. |
| Dependency drift | Service | Compare reported model versions and behavior against expected baselines. Flag changes behind provider aliases even without a code release. |

#### 18 · Live monitoring & diagnostics

| Responsibility | Type | Expected behavior |
|---|---|---|
| Telemetry pipeline | Extension | Emit OpenTelemetry-compatible spans, structured logs and metrics with consistent run, deployment, fleet and revision correlation. |
| Live run feed | Service | Stream status changes with sequence numbers and bounded history. Reconnect with cursors and recover gaps using a snapshot. |
| Run explorer | Interface | Show steps, tool calls, approvals, model metadata, errors and retries with redacted payloads. Separate access to private content. |
| Operations dashboards | Interface | Show healthy, stale and unavailable workers, queue age, throughput, retries, stuck runs, pending approvals and saturation per fleet. |
| Model comparisons | Interface | Contrast first-token latency, total latency, task success, tool failures, input and output tokens and cost per successful task across releases. |
| Service objectives | Service | Set service level objectives (SLOs) for availability, start time, recovery and completion. Track the share of allowed failures already consumed. |
| Telemetry health | Service | Detect stale agents, missing signals, export errors, high-cardinality labels, excessive sampling and unexpected data loss. |
| Profiling and diagnostics | Extension | Capture resource usage, event-loop lag, connection utilization and bounded diagnostic samples under restricted access. |
| Telemetry routing | Extension | Export to customer-selected backends with tenant-aware authorization, sampling and retention. Avoid high-cardinality run IDs in metrics. |

#### 19 · Agent traces & debugging

| Responsibility | Type | Expected behavior |
|---|---|---|
| Trace identity | Core rule | Link a trace to a run, session, tenant, release, model and adapter revision. Keep operation IDs stable across attempts. Provider call IDs are scoped to their original request. |
| Trace instrumentation | Extension | Use OpenTelemetry spans for model attempts, retrieval, tool calls, approvals, sandbox execution, handoffs and evaluations. Version the mapping to GenAI semantic conventions. |
| Trace propagation | Extension | Carry trusted W3C Trace Context across HTTP, gRPC metadata, queues and workers. Start linked traces for delayed jobs, resumptions and independent evaluations. Never authorize via baggage. |
| Capture controls | Extension | Record operational metadata by default. Allow reviewed content capture by tenant, field, destination and duration. Exclude credentials, private reasoning and opaque continuation state. |
| Trace sampling | Extension | Set sampling and storage budgets per tenant. Retain qualifying errors and slow requests under policy. Surface sampling gaps and dropped spans explicitly. |
| Export and storage | Extension | Support a local trace viewer, OTLP export through an OpenTelemetry Collector and customer-owned stores. Offer bounded queues, backpressure, access controls and deletion policies. |
| Audit and recovery separation | Service | Keep authoritative approvals, checkpoints and tool receipts outside sampled traces. A missing trace must not authorize a retry, lose run state or erase audit evidence. |
| Trace investigation | Interface | Show exact version, route, timings, attempts, tool schema version, approval outcome, provider code and cost. Mark gaps for framework internals the adapter could not observe. |
| Trace comparison | Interface | Compare observable steps across models or releases on the same approved case. Separate provider time, waiting time, tool latency and outcome quality. |
| Trace to evaluation | Interface | Build reviewed, redacted regression fixtures from explicitly retained evidence and simulated tools. Metadata alone is insufficient to reconstruct prompts or outputs. |

#### 20 · Evaluation & feedback

| Responsibility | Type | Expected behavior |
|---|---|---|
| Dataset registry | Service | Version expectations, prompts, allowed tool paths, privacy status, locale, task class and cohort labels. Keep held-out sets separate. |
| Offline evaluation | Extension | Run repeatable tasks with controlled fixtures, configurable seeds where supported, repeated trials and per-test resource limits. |
| Online evaluation | Extension | Sample authorized live outcomes asynchronously. Separate user-facing latency from evaluation delays and track coverage. |
| Scorers | Extension | Combine deterministic checks, task completion, tool correctness, groundedness, policy adherence, cost and human ratings. |
| Model judges | Extension | Version rubrics and judge revisions. Compare with human labels, test for bias and record disagreement and uncertainty. |
| Human review | Interface | Queue uncertain cases, collect structured feedback, adjudicate disagreements and manage access to sensitive examples. |
| Outcome attribution | Service | Join delayed events such as reopened tickets or successful resolutions to the original run and model revision. |
| Regression detection | Service | Compare against the baseline by customer segment, language and task. Include sample sizes, uncertainty and a rule for insufficient data. |
| Feedback loop | Service | Promote approved and redacted incidents to regression cases. Track provenance and remove examples when consent expires. |

#### 21 · Alerts & incident response

| Responsibility | Type | Expected behavior |
|---|---|---|
| Alert rules | Extension | Trigger on error rates, queue delay, lost workers, model retirement, safety events, cost spikes, stale telemetry and quality regressions. |
| Alert correlation | Service | Group related alerts by fleet, cause and release. Deduplicate, apply maintenance windows, bound repeats and preserve critical security signals. |
| Notification routes | Extension | Route messages to webhooks, email, chat, incident tools and on-call teams by severity, tenant contract and owner. |
| Incident lifecycle | Service | Record acknowledgment, escalation, ownership, incident timeline, affected tenants, resolution and follow-up tasks. |
| Runbook actions | Extension | Attach diagnostic checks or bounded recovery actions. Protect mutations with authorization, cooldowns and a verified stop condition. |
| Failure investigation | Interface | Compare versions, correlate dependency changes, view affected runs and export a redacted case for review. |
| Synthetic checks | Service | Probe critical paths with a restricted test identity and inert tools. Verify alert delivery, escalation and resolution through drills. |
| Incident reconciliation | Service | Track partial rollbacks, in-flight data changes and uncertain external writes until an owner confirms their outcomes. |

#### 22 · Runtime maintenance & recovery

| Responsibility | Type | Expected behavior |
|---|---|---|
| Readiness and health | Service | Separate startup, liveness and readiness signals. Mark dependencies degraded without creating restart loops. |
| Maintenance windows | Service | Coordinate tenant-aware blackout periods, drain deadlines, operator approvals, notifications and maintenance exemptions. |
| Rolling runtime upgrades | Service | Enforce compatible worker versions, maximum unavailable capacity and minimum ready capacity while replacing processes. |
| Long-lived run migration | Service | Inventory waiting runs before upgrades. Keep compatible executors, test checkpoint transformations and pause incompatible work. |
| Capacity and resource hygiene | Service | Detect leaks, recycle unhealthy workers, compact history, evict stale caches and reclaim orphaned artifacts and sandbox instances. |
| Credential maintenance | Service | Monitor certificate expiration, rotate keys and secrets, refresh open pools and verify old credentials were retired. |
| Backup and restore | Service | Encrypt and test point-in-time recovery, per-tenant restores, configuration snapshots and restoration of referenced artifacts. |
| Disaster recovery | Service | Specify recovery-time and data-loss targets, failover order, leader fencing and regional failback. Drill with real recovery checks. |
| Disconnected operation | Service | Track last contact, prohibit unapproved changes, limit cached grants and reconcile outstanding work after recovery without duplicate execution. |
| Dependency lifecycle | Service | Track engine upgrades, deprecated APIs, security patches, component compatibility, certificate requirements and planned retirement. |

#### 23 · Costs, quotas & capacity

| Responsibility | Type | Expected behavior |
|---|---|---|
| Usage metering | Extension | Measure model tokens, tool calls, compute time, storage, embeddings and evaluator usage by tenant, agent, fleet and release. |
| Price history | Service | Store dated per-provider price schedules, cached token rates and currency. Mark estimates separately from settled billing. |
| Budget enforcement | Extension | Reserve a bounded amount before expensive work, account for concurrent reservations and reconcile actual usage. State limitations for unbounded third-party charges. |
| Quota distribution | Extension | Allocate tenant, user, agent and deployment limits across regions. Define safe local allowances during an outage. |
| Capacity planning | Service | Forecast queue delay, provider quota, CPU, GPU and memory needs using workload mix and peak demand. |
| Cost reporting | Interface | Expose spend, projected overrun, cost per success, allocation reports and anomalous changes by release and customer. |


### Ship

#### 24 · Developer experience & Studio

| Responsibility | Type | Expected behavior |
|---|---|---|
| Quickstart and templates | Interface | Build a working local agent in five minutes with a fake model, sample tool and deterministic test. Add a hosted model explicitly. |
| Python SDK | Interface | Build, configure, extend, invoke, observe, test and administer an app through public APIs, including typed async interfaces. |
| Command line | Interface | Scaffold, run, inspect, plan, validate, test, evaluate, package, deploy, drain, roll back and diagnose applications with structured output. |
| RunBricks Studio | Interface | Provide a local playground plus an authenticated operations console for fleets, runs, model comparisons, approvals and recovery. |
| Component development kit | Interface | Generate a plugin, run contract fixtures, document capabilities and package it independently of the main repository. |
| Configuration editor | Interface | Preview effective settings by environment and tenant. Flag unsupported combinations and show why a restricted override was rejected. |
| Guides and examples | Interface | Provide runnable examples for embedded, standalone and managed deployments, custom transports, isolated tenants and external framework adapters. |

#### 25 · Delivery & infrastructure

| Responsibility | Type | Expected behavior |
|---|---|---|
| Build and packaging | Service | Generate lockfiles, reproducible release manifests, containers, runtime dependencies and stable artifact identifiers. |
| Deployment targets | Extension | Allow existing Python hosts, standalone servers, containers, Kubernetes, private clusters and custom deployment providers. |
| Infrastructure as code | Extension | Support Terraform and OpenTofu through a versioned management API. Keep live runs, mutable memories and secret values out of plans and state. |
| Change ownership | Service | Assign one writer for each managed setting. Define how autoscaling, operations overrides and declarative reconciliation interact. |
| Environment promotion | Service | Promote the same signed artifacts through local, test, staging and production with explicit environmental bindings and gates. |
| Continuous delivery | Service | Run validation, contract tests, evaluation, permission diffs, migration checks and rollout plans in a CI system. |
| Supply chain | Service | Generate dependency inventories, verify signatures and provenance, check licenses and restrict package sources and extension trust. |
| Private installation | Service | Support offline artifact mirrors, private registries, pinned dependencies, customer networks and deployments without outbound telemetry. |

#### 26 · Management API & administration

| Responsibility | Type | Expected behavior |
|---|---|---|
| Resource identifiers | Core rule | Distinguish a logical agent, release, fleet, deployment, worker, session, run and attempt. Use stable IDs independent of process placement. |
| Administration API | Interface | Provide versioned CRUD, filtered inventory, status streams, bulk operations, pagination, concurrency checks and machine-readable errors. |
| Remote clients | Interface | Generate typed clients from versioned network schemas. Keep Python implementation details out of inter-service contracts. |
| Organization administration | Service | Manage organizations, projects, environments, teams, resource owners, invitations, memberships, entitlements and policy boundaries. |
| Change history | Service | Track reviewed plans, approvals, actor, reason, resource version and actual outcome. Reject stale plans after intervening changes. |
| Management resilience | Service | Replicate critical metadata, coordinate controllers, authenticate agent connections and reconcile updates after partitions. |
| Import and export | Interface | Export portable application definitions with redacted bindings. Validate references, versions and tenant ownership on import. |

#### 27 · Testing & compatibility

| Responsibility | Type | Expected behavior |
|---|---|---|
| Deterministic fixtures | Extension | Provide fake models, clocks, identities, tenant profiles, stores and tool fixtures. Simulate duplicates, cancellation, delays and faults. |
| Contract test suite | Interface | Exercise lifecycle, scope, cleanup, capability claims, async behavior, errors and isolation for every built-in and third-party provider. |
| Integration matrix | Interface | Publish tested framework, execution, storage, transport and deployment combinations. Label unsupported use cases explicitly. |
| Load and endurance tests | Interface | Distinguish open streams, queued jobs, active model calls, suspended workflows and registered agents. Record hardware, topology and percentiles. |
| Failure drills | Interface | Kill a worker near a tool write, lose a region, revoke access mid-run, saturate queues and restore a tenant from backup. Verify observable outcomes. |
| Compatibility policy | Interface | Maintain semantic versions, deprecation windows, migration tooling and tests for persisted data, protocols, plugins and older clients. |
| Release readiness | Interface | Require public API examples, clean installs, recovery evidence, threat review, known limits, support ownership and an actionable rollback plan. |
