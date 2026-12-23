# Development

Create a Python 3.11+ virtual environment and run `python -m pip install -e ".[test,all]"`. For core work the test extra alone is sufficient. Tests for unavailable integrations skip automatically.

```sh
ruff format src tests examples
ruff check src tests examples
pytest -q
python examples/load.py
```

Optional integration suites run locally. Install pgserver for temporary PostgreSQL and set RUNBRICKS_TEST_POSTGRES=1. Set TEMPORAL_CLI to an absolute path to a Temporal dev server executable. Run tests/hatchet_smoke.py directly to trigger the Hatchet SDK's embedded engine download, temporary database and separate worker. No vendor model key is needed.

Keep built-in and external components on the same interfaces. Test failure boundaries, unknown outcomes, policy denials, cancellations, tenant identity, setup, teardown and release compatibility. Never check in credentials, runtime databases, model transcripts with customer content or deployment state. Include an explicit version bump for behavior that changes release compatibility.

The source package uses Apache 2.0. Publishing the Python distribution, provider, registry namespace or container images is a separate release operation.

## Proposing changes

For a bug, include a minimal reproduction, the Python and RunBricks versions and the expected result. For a feature, describe the application you want to build and whether an existing component could support it.

Keep pull requests focused. Include tests for changed behavior, update the relevant examples or guides and identify any effects on existing sessions, stored records or permissions. Read the [community guidelines](CODE_OF_CONDUCT.md) and follow [Security](SECURITY.md) for private reports.
