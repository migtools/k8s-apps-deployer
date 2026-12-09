# AKS Cilium orders

## Migration scenario

This fixture for [Crane #1138](https://github.com/migtools/crane/issues/1138)
uses Azure CNI powered by Cilium. One client can reach the internal orders API
on TCP 8080. A second client can resolve the same Service but cannot connect to
that port. The API reaches PostgreSQL on TCP 5432. Preserve these traffic rules,
the Service and pod selectors, and the application configuration on OpenShift.
PostgreSQL uses `emptyDir`; it recreates the three seed orders when it starts.
This fixture does not test database transfer or require a source-only record.

## Prerequisites

- Source: An AKS administrator provides Linux workers and Azure CNI powered by
  Cilium with namespaced `cilium.io/v2` `CiliumNetworkPolicy` support. The fixture
  uses only L3/L4 rules and does not require Advanced Container Networking Services.
  Verify the API with `kubectl api-resources --api-group=cilium.io`. API discovery
  alone does not prove enforcement. The API pod assumes cluster DNS uses
  `k8s-app=kube-dns` pods in `kube-system`.
- Source namespace: Have an administrator create a dedicated namespace and grant
  the [permissions](vars/main.yml) for the actions the operator will run. There
  must be no unrelated policies affecting the fixture, including cluster-wide
  policies. Nodes must be able to pull `quay.io/sclorg/postgresql-16-c9s:20261104`.
- Target: Before applying rendered objects, an OpenShift administrator provides
  a dedicated project on a cluster that enforces standard `NetworkPolicy`. Check
  the cluster network type and inspect the DNS Service and backend pods in
  `openshift-dns`. The migration operator must use the target DNS pod selector
  and port in the API egress rule. The manifests request non-root execution with
  dropped capabilities and do not request a custom SCC. Target admission still
  needs verification.

## Deploy and validate on the source

```sh
export KUBECONFIG=/path/to/aks-kubeconfig
source_context=aks-cilium
source_ns=aks-cilium-orders
kubectl --context "$source_context" create namespace "$source_ns"
k8sdeploy --context "$source_context" deploy aks-cilium-orders -n "$source_ns"
k8sdeploy --context "$source_context" validate aks-cilium-orders -n "$source_ns"
k8sdeploy --context "$source_context" validate aks-cilium-orders -n "$source_ns"
```

The role generates a database Secret on the first deploy and reuses it on
subsequent deploys. PostgreSQL seeds the same three orders as
[`xks2ocp-network-isolated-orders`](../xks2ocp-network-isolated-orders/) without
inserting duplicates. Independent validation does not redeploy or seed data.
After a 15-second policy settle period, it creates two fresh Jobs. The allowed
client checks the seed count and digest, writes a fresh token to a fixed test
order, and reads that token back. The denied client must resolve the Service and
time out on all three TCP attempts per address, with a three-second timeout per
attempt. A successful connection, DNS failure, refused connection, or failed
Job fails validation. Run validations sequentially because they share the test
order. Save both Job results and the cluster and agent versions before export:

```sh
kubectl --context "$source_context" version
kubectl --context "$source_context" -n kube-system get ds -l k8s-app=cilium \
  -o 'custom-columns=NAME:.metadata.name,IMAGES:.spec.template.spec.containers[*].image'
```

## Export and migrate with Crane

[`files/source.yml`](files/source.yml) is the sanitized deployable input. It is
also the source of truth for what the role applies. It contains Secret references
but no credentials. To capture the live export baseline, select the fixture's
authored resources after source validation:

```sh
kubectl --context "$source_context" -n "$source_ns" \
  get deployments,services,configmaps,ciliumnetworkpolicies \
  -l app.kubernetes.io/part-of=aks-cilium-orders -o yaml
```

Before sharing an export, remove live metadata, status, and allocated Service
IPs. Preserve the selectors, ports, and Secret references. If collecting
`CiliumEndpoint` objects, keep them in separate discovery evidence. Do not export
the live Secret into a shared fixture. Before applying a rendered migration,
provision a target Secret named `aks-cilium-orders` with `database`, `username`,
and `password` keys. Pick fresh credentials; the target database initializes from
the seed script. No Crane revision or plugin was run for this fixture. A rendered
Crane export and the apply steps are pending a migration run.

## Expected OpenShift changes

| Object and field | Source value or behavior | Expected target | Owner and reason |
| --- | --- | --- | --- |
| `CiliumNetworkPolicy/aks-cilium-orders-api` ingress | `endpointSelector` matches the API. `fromEndpoints` allows the labeled client on TCP 8080. | `NetworkPolicy` of the same name with an API `podSelector`, `Ingress` in `policyTypes`, and a same-namespace allowed-client `podSelector` peer on TCP 8080. | Crane should map these selectors and the numeric TCP port. The denied pod keeps its distinct label. |
| API policy egress | `toEndpoints` allows the same-namespace PostgreSQL pods on TCP 5432 and `kube-system` DNS pods on UDP/TCP 53. | The same `NetworkPolicy` also declares `Egress`. It allows the PostgreSQL `podSelector` on TCP 5432 and allows DNS with a combined namespace and pod selector on the target resolver ports. | Crane should map the database peer and flag the platform-specific DNS peer. The operator must use the target DNS namespace, backend pod labels and ports; for example, inspect `dns-default` in `openshift-dns` for Service port 53 and the DNS backend port. |
| `CiliumNetworkPolicy/aks-cilium-orders-postgresql` ingress | PostgreSQL accepts TCP 5432 from the API pods in the same namespace. | An ingress-only `NetworkPolicy` of the same name, with the PostgreSQL `podSelector` and a same-namespace API `podSelector` peer on TCP 5432. | Crane should preserve the ingress scope and port. Neither source policy restricts the client pods' DNS egress. |
| Deployments, Services, and ConfigMap | Labeled pods, internal `ClusterIP` Services, `emptyDir`, and the API and seed scripts. | Preserve labels, selectors, Service ports, scripts, and Secret references. Let the target allocate Service IPs and recreate the database. | Crane preserves application configuration; the operator supplies the target Secret. |
| `CiliumEndpoint` | Cilium generates endpoint state for running pods. | Omit it from the deployable output. | Crane should exclude generated source state. The target network plugin tracks its own endpoints. |

An OpenShift cluster without the Cilium CRD cannot admit the original policies.
Both replacements are needed before testing the target. Keep the namespace free
of unrelated policies that could change the result.

## Validate on OpenShift

After the rendered workloads and policies have been applied, use the same client
checks without redeploying or reseeding. The target mode expects the two
`NetworkPolicy` objects named above and waits for both application Deployments.
Check that the pods were admitted and are ready, then run validation. Expect the
allowed client to verify all three seed orders and read back its new write, and
the denied client to resolve the same Service and time out opening TCP 8080.

```sh
export KUBECONFIG=/path/to/openshift-kubeconfig
target_context=openshift
target_ns=aks-cilium-orders
kubectl --context "$target_context" -n "$target_ns" get deployments,pods,networkpolicies
k8sdeploy --context "$target_context" validate aks-cilium-orders -n "$target_ns" \
  -e '{"aks_cilium_orders_validate_target":true}'
```

## Cleanup

On AKS, set `KUBECONFIG` back to the source kubeconfig and run:

```sh
k8sdeploy --context "$source_context" remove aks-cilium-orders -n "$source_ns"
```

The role deletes only its labeled objects and validation Jobs. It leaves the
operator-owned namespace. Deleting the PostgreSQL pod discards its database;
there is no retained claim, storage account, or other Azure resource. On the
target, delete the dedicated test project when finished, or delete the migrated
objects, the two rendered `NetworkPolicy` objects, and the target Secret by name.

## Verification status

Run on 2026-12-08 from the `aks-cilium-orders` branch working tree, based on
`a5c91c4`. The available AKS server ran Kubernetes `v1.34.12` with Azure NPM
`v1.9.4-2`. No Cilium agent was present, and `/apis/cilium.io/v2` returned
`NotFound`.

| Stage | Status | Evidence or blocker |
| --- | --- | --- |
| Source preflight | Passed | `deploy` was tried twice and `validate` once. Each reported the missing Cilium API and made no changes. |
| Source Cilium rollout and runtime | Not run | Requires AKS with Azure CNI powered by Cilium. |
| Workload and client smoke test on AKS | Passed | Manually applied the two equivalent Kubernetes policies in a temporary namespace on Azure NPM. Two independent `validate` runs each checked the three seed orders, read back a fresh write, resolved the Service from the denied client, and recorded three TCP timeouts. A local Docker check also confirmed that a reachable port fails the denied-client test. |
| Cleanup | Passed | `remove` deleted app objects in the AKS smoke namespace and changed nothing on the second run. Both rendered policies remained until the temporary namespace was deleted. Removal of authored Cilium policies still requires a Cilium cluster. |
| Crane export and transformation | Not run | The checked-in source manifest is authored input; no live Cilium export or rendered Crane output was produced. |
| Data transfer | Not applicable | The database uses `emptyDir`. |
| OpenShift admission and runtime | Not run | The equivalent-rule smoke test ran on AKS, without OpenShift admission or OpenShift DNS. |
