# Infrastructure

## Kubernetes

Build the supplied image with `docker build -f deploy/Dockerfile -t runbricks:0.1.0a2 .`. For a custom application install its module in your derived image and set the chart's application value to module:app or module:factory. A factory takes a storage keyword. The image installs the studio and postgres extras. Use a private registry and immutable digest for releases.

The chart expects an existing Secret named runbricks-runtime with a high-entropy token and a PostgreSQL dsn. Configure your own secret synchronization outside the chart. Render the result with

```sh
helm lint deploy/chart --set controller=true --set workers.replicas=2
helm template orders deploy/chart --include-crds --set controller=true --set workers.replicas=2
```

The chart creates a ConfigMap, API Deployment and ClusterIP Service. The optional controller uses namespace-limited list, get and status patch permissions. The CRD under crds/ is cluster-scoped as a definition. Its RunBricksFleet objects are namespaced. The controller polls every 15 seconds and sends versioned fleet updates to the management service. A changed revision leads to Conflict when live and desired settings disagree. Review ownership before reconciling. Deleting a CR retains the routing configuration. The reconciler manages traffic and intake. Scale the API with chart values or your own autoscaler.

With `workers.replicas=0` the API executes inline by default. A positive count adds a separate worker Deployment, switches the API to queue-only mode and shares the configured application, tenant and database DSN. Workers receive no API bearer token. Use `workers.slots` to set local concurrency per replica, up to the application limit. Set `tenant` to the tenant served by this release. The chart grants worker visibility by default. Only add `workers:manage` to a trusted operator role. A worker that receives SIGTERM stops taking work and waits for active calls. Tune `workers.terminationGracePeriodSeconds` for your operations. Keep compatible worker versions for pinned runs during a rollout. Check [queue health and limits](workers.md) after changing replica counts.

This chart is a starting configuration for private tests. The controller shares the reference API token and uses the internal service over HTTP. Require encrypted service-to-service transport, scoped workload identities and network policy for shared clusters. The chart does not install PostgreSQL or an external execution engine. No cluster installation is required locally.

## Terraform provider

The Go provider under deploy/terraform/provider manages the runbricks_fleet resource through the management API. Its endpoint must use HTTPS except for localhost. Set RUNBRICKS_TOKEN in the environment with fleets:read and fleets:write. The token is never a Terraform schema field. The provider keeps fleet name, agent, model names, rollout percentage, pause flag and revision in state.

Build the provider with the Go version in go.mod or a compatible toolchain.

```sh
cd deploy/terraform/provider
go build -o /absolute/path/to/dev-plugins/terraform-provider-runbricks .
```

For a local smoke test, create a separate Terraform CLI configuration file and point TF_CLI_CONFIG_FILE at it.

```hcl
provider_installation {
  dev_overrides {
    "runbricks/runbricks" = "/absolute/path/to/dev-plugins"
  }
  direct {}
}
```

With a private test API listening on 127.0.0.1 port 8790, use a copy of deploy/terraform/example.tf in an empty working directory. Development overrides allow terraform plan and apply directly without a registry release. Do not publish the provider until you control its namespace. The example uses the keyless demo agent and its standard and brief bindings. The demo served by runbricks dev is separate. Run runbricks serve with the correct environment grants for this exercise.

Modifying an existing fleet requires the expected revision. Deleting a fleet removes its routing entry and retains past run records and audit history. Choose either the controller, Terraform or another manager as the writer for a given fleet. Terraform CLI was exercised locally. OpenTofu compatibility requires its own test run.
