# eks-retail-store (EKS retail-store, EBS variant)

This role deploys the AWS Containers `retail-store-sample-app` on a Kubernetes
source cluster for xKS-to-OpenShift migration testing. It is the EKS counterpart
to `aks-store-demo`: a full multi-tier storefront (catalog, carts, orders,
checkout, assets, ui) with its datastores backed by **PersistentVolumeClaims**
instead of the upstream `emptyDir`, so a migration tool (crane) has real PVs and
StorageClasses to move.

Invoke it through the normal app-deployer role name:

```text
eks-retail-store
```

## Migration scenario

Source: EKS. The stateful tiers (`catalog-mysql`, `orders-mysql`,
`orders-rabbitmq` as StatefulSets; `checkout-redis` as a Deployment + PVC) bind
EBS `gp3` through the cluster default StorageClass. `deploy` seeds a deterministic
`migration_marker` table into the catalog database; `validate` re-reads it so the
run proves the EBS-backed volume moved intact, then exercises a write/read on the
target.

The EKS-to-OpenShift regression surface:

- **EBS-backed PVCs** — volumes + StorageClass references the target transform
  must reconcile to the destination's default class.
- **Hard-coded `runAsUser` / `fsGroup: 1000`** on the app tiers — rejected by the
  OpenShift restricted SCC unless remapped; the transform must drop the explicit
  identity so the destination namespace assigns its permitted range.
- **Internet-facing entry** — a Service/`alb` Ingress on EKS that becomes a
  `Route` on OpenShift.
- **AWS-only CRD (`SecurityGroupPolicy`)** — optional, off by default. The
  VPC-CNI "security groups for Pods" resource
  (`vpcresources.k8s.aws/v1beta1`) has no OpenShift equivalent, so the
  transform must drop it. See [Security groups for Pods](#security-groups-for-pods-eks-only)
  below.

Like the other xks2ocp fixtures, this is intentionally **not** an
OpenShift-source-compatible app; it is a source fixture for the migration path.

## Prerequisites

- An EKS (or other Kubernetes) source cluster with a default StorageClass
  (`gp3` / `ebs.csi.aws.com` on EKS). Set `storage_class` to pin a specific one.
- Egress to `public.ecr.aws`, `docker.io`, and `ghcr.io` for the images.
- Cluster-admin for the default namespace lifecycle, or set `non_admin_user: true`
  to deploy into an existing namespace.
- **amd64 nodes.** The datastores pin `mysql:5.7.44`, which has no arm64 image,
  so the MySQL pods will not schedule on a Graviton/arm64 nodegroup. To run on
  arm64, move to `mysql:8.0` and drop the `--ignore-db-dir=lost+found` arg
  (8.0 removed that option and will refuse to start with it).

## Deploy and validate on the source

```bash
k8sdeploy deploy eks-retail-store -n retail
k8sdeploy validate eks-retail-store -n retail
```

To expose the UI through an AWS ALB (needs the AWS Load Balancer Controller):

```bash
k8sdeploy deploy eks-retail-store -n retail -e '{"with_ingress": true}'
```

### Security groups for Pods (EKS only)

To also exercise the AWS-only `SecurityGroupPolicy` CRD, enable it and pass 1-5
real security-group IDs from the cluster VPC:

```bash
k8sdeploy deploy eks-retail-store -n retail \
  -e '{"with_security_group_policy": true, "pod_security_group_ids": ["sg-0123456789abcdef0"]}'
```

This renders a `SecurityGroupPolicy` (`vpcresources.k8s.aws/v1beta1`) named
`ui-pod-sg` that selects the `ui` tier. It is **off by default** because the CRD
only exists on an EKS cluster running the Amazon VPC CNI — enabling it on
kind/AKS/GKE/OpenShift would fail the apply. The object applies whenever the CRD
is registered; it only *binds* pods to a branch ENI when the VPC CNI has
`ENABLE_POD_ENI=true`, which is irrelevant to the export/transform coverage this
fixture provides.

The source-side `SecurityGroupPolicy` assertions in `validate` are gated on the
same flag, so pass `with_security_group_policy: true` to `validate` as well or
the checks silently skip:

```bash
k8sdeploy validate eks-retail-store -n retail \
  -e '{"with_security_group_policy": true}'
```

Pass the same two variables to `remove` so the object is re-rendered and deleted
on cleanup.

> **`CNINode`** (`vpcresources.k8s.aws/v1alpha1`) is **not** created by this role.
> It is a node-scoped resource the VPC CNI maintains per node; it is not authored
> in a manifest and is not part of a namespace export. It is listed in the
> coverage doc as observational only.

## Export and migrate with Crane

Export the `retail` namespace, run the transform, and apply to the OpenShift
destination per the standard crane pipeline. No fixture-specific flags required.

## Expected OpenShift changes

| Resource | Source (EKS) | Target (OpenShift) |
| --- | --- | --- |
| PVCs (catalog/orders/rabbitmq/redis) | `gp3` / default class | destination default class |
| App Deployments | `runAsUser` / `fsGroup: 1000` | explicit identity removed; SCC-assigned |
| UI entry point | `alb` Ingress (if enabled) | `Route` |
| `SecurityGroupPolicy` (if enabled) | VPC-CNI pod security groups | **dropped** — no controller / CRD on OpenShift |

## Validate on OpenShift

```bash
k8sdeploy validate eks-retail-store -n retail
```

`validate` re-reads the seeded `migration_marker` rows, confirms a write/read on
the target, and probes the UI (via the Route on OpenShift, where it also asserts
the Route was actually created; or an in-pod curl elsewhere).

Data fidelity is checked only on the **catalog** MySQL volume, taken as the
representative EBS-backed PVC. The `orders-mysql`, `orders-rabbitmq`, and
`checkout-redis` volumes are migrated but not content-verified; a tier-ready
check is the only assertion made against them.

## Cleanup

```bash
k8sdeploy remove eks-retail-store -n retail
```

Removes all resources, the StatefulSet-owned PVCs, and (in admin mode) the
namespace.

## Verification status

| Step | Status |
| --- | --- |
| Deploy + seed on EKS source | Not run |
| Export/transform/apply with Crane | Not run |
| Validate (data fidelity) on OpenShift | Not run |

Template rendering and multi-document YAML validity verified locally across
`storage_class` / `is_openshift` / `with_ingress` combinations.
