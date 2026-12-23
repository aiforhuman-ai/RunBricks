# Security

RunBricks is a developer preview. Its release status and tested boundaries are documented in [Implementation status](docs/status.md).

## Report a concern privately

On GitHub, open the repository’s **Security** tab and select **Report a vulnerability** when available. If the option is missing, ask the maintainers to enable private reporting. Keep any public request limited to arranging a private contact channel.

Include the affected release or commit, deployment mode, expected behavior and a minimal reproduction with fictional data. Remove credentials, personal information and real tenant data. Keep sensitive details out of public issues, pull requests and logs.

## Deployment boundaries

- Keep the local demo and developer identity on a trusted machine. The demo has no production authentication.
- Treat application code, third-party components, provider settings and manifests as trusted inputs. Python plugins execute with the worker’s privileges. The optional WebAssembly tool has a narrow interface.
- Resolve the tenant from verified identity. Review grants at each execution boundary and configure live revocation when required. Protect stored inputs, outputs, tool results and traces.
- Use protected network connections, least-privilege credentials and separate databases or worker pools where the trust boundary requires them.
- Use idempotency keys for external effects. If a write outcome is uncertain, check the external service before reconciling it.

See [Operations and trust boundaries](docs/operations.md) and [Worker pools](docs/workers.md).
