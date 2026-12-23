# Release notes

## 0.1.0a2 · Developer preview

This alpha includes the core Python SDK, the local Studio application and deployment examples. Public interfaces and stored formats may change during the alpha.

- Build agents with the native loop or integrate framework adapters. Use typed tools, approvals and checkpointed runs.
- Separate API submission from worker execution. Route work by tenant, agent, fleet and release. Cap tenant concurrency and drain workers through Studio, the API or the CLI.
- Inspect traces and audit events, compare evaluation results and roll back fleet routing for new sessions.
- Try SQLite locally or configure PostgreSQL. Optional integrations include Temporal, Hatchet, MCP, gRPC, OpenTelemetry and WebAssembly.
- Render separate API and worker Deployments with Helm. Build the Terraform provider from source for local testing.

The [runtime comparison](benchmarks/runtime/README.md) includes prototype coordinators for Python, Rust, Go and Elixir. The production language decision remains open. The SDK currently ships a Python runtime.

Review [known limits](docs/status.md) before using external services or sensitive data.
