# eks-2048 (AWS 2048 game — ingress smoke test)

This role deploys the AWS "2048" game — the canonical AWS Load Balancer
Controller sample — as the cheapest possible **EKS→OpenShift ingress smoke
test**. A single stateless `Deployment` + `Service` fronted by an `alb`
IngressClass `Ingress`. No database, no PVC, no hard-coded UID: the only
migration surface it exercises is the **internet-facing entry point**.

Invoke it through the normal app-deployer role name:

```text
eks-2048
```

## Migration scenario

Source: EKS. The `ui` Service is fronted by an `Ingress` with
`ingressClassName: alb` and `alb.ingress.kubernetes.io/*` annotations, which the
AWS Load Balancer Controller turns into an internet-facing ALB. The role only
ever deploys this source form — it never creates a `Route` itself. Crane has
**no transform that converts an `alb` Ingress into a `Route`**: a standard
migration carries the `Ingress` across unchanged (still `ingressClassName: alb`),
where it is inert on OpenShift. Bridging that gap — authoring a `Route` for the
`ui` Service — is a manual post-migration step today. The fixture therefore
passes on OpenShift only once that `Route` exists; a plain export/transform/apply
(or an unmodified deploy) leaves no `Route`, and `validate` fails by design.

The EKS→OpenShift regression surface:

- **Internet-facing entry (`alb` Ingress)** — the `alb` IngressClass and
  `alb.ingress.kubernetes.io/*` annotations are AWS-only and have **no automatic
  OpenShift equivalent**. No current Crane tooling converts an `Ingress` into a
  `Route`: `crane-plugin-openshift` only updates existing `Route` objects (no
  `Ingress` handling), and the dedicated `crane-plugin-xks-to-ocp` plugin is still
  a skeleton that passes every resource through unchanged — the Ingress-to-Route
  transform is unimplemented, tracked in the open Crane issue
  [#1169](https://github.com/konveyor/crane/issues/1169). The migrated app
  therefore has no working entry point until a `Route` is created by hand. This is
  the clean, isolated test of that gap, with no storage or SCC noise around it.

Like the other xks2ocp fixtures, this is intentionally **not** an
OpenShift-source-compatible app; it is a source fixture for the migration path.

## Prerequisites

- **The AWS Load Balancer Controller must be installed** on the EKS cluster for
  the ALB to provision (Helm + IRSA). Without it the `Ingress` object still
  applies cleanly but never gets an address, and `validate` cannot probe the ALB.
- Egress to `docker.io` for the image.
- Cluster-admin for the namespace lifecycle, or set `non_admin_user: true` to
  deploy into an existing namespace.

## Deploy and validate on the source

```bash
k8sdeploy deploy eks-2048 -n game-2048
k8sdeploy validate eks-2048 -n game-2048
```

`with_ingress` is **on by default** (the ALB entry point is the whole point of
this fixture). To deploy the Service/Deployment without the Ingress — e.g. on a
cluster with no ALB controller — turn it off:

```bash
k8sdeploy deploy eks-2048 -n game-2048 -e '{"with_ingress": false}'
```

## Export and migrate with Crane

Run the steps in order, keeping the **render** phase (`crane export` →
`crane transform` → `crane apply`, which only writes files into an output
directory) separate from the **cluster apply** (`kubectl apply` against the
target). `crane apply` does *not* contact a cluster and takes no `--context`; it
applies the transforms to the exported resources and saves the result. Pin the
Crane revision and any transform plugins to the versions used for the run and
record them under [Verification status](#verification-status); this repo does not
pin a central version.

**Expected Crane behavior — and the gap this fixture tests:** Crane migrates the
`Ingress` by preserving its kind. There is **no Crane transform that converts an
`alb` Ingress into an OpenShift `Route`** today — not the built-in plugins, not
`crane-plugin-openshift` (it only updates existing `Route` objects), and not the
dedicated `crane-plugin-xks-to-ocp`, whose main branch is a skeleton that passes
every resource through unchanged (the Ingress-to-Route transform is unimplemented,
tracked in open Crane issue [#1169](https://github.com/konveyor/crane/issues/1169)).
So the rendered bundle still contains the `Ingress` unchanged, still
`ingressClassName: alb`, and it is inert once on OpenShift. Creating a `Route` for
the `ui` Service is therefore a manual post-migration step (step 6 below) until
that plugin implements the conversion.

```bash
# 1. Export the source namespace from the EKS context.
crane export --namespace game-2048 --export-dir ./export \
  --context <eks-source-context>

# 2. Transform. The intended plugin for this fixture is crane-plugin-xks-to-ocp,
#    but its main branch is a pass-through skeleton (Crane issue #1169), so it does
#    NOT rewrite the alb Ingress into a Route; crane-plugin-openshift does not
#    either. The Ingress passes through unchanged.
crane transform --export-dir ./export --transform-dir ./transform

# 3. Render the transformed manifests into an output directory. `crane apply`
#    only writes files; it never contacts a cluster (no --context).
crane apply --transform-dir ./transform --output-dir ./output

# 4. Confirm the gap: the rendered bundle still carries the Ingress, not a Route.
grep -rl "kind: Ingress" ./output   # present
grep -rl "kind: Route"   ./output   # expected: no match

# 5. Apply the rendered bundle to the OpenShift target with kubectl, selecting
#    the target context explicitly.
kubectl apply -f ./output --context <ocp-target-context>

# 6. Bridge the gap: the migration produced no Route, so create one for the ui
#    Service by hand. This is the manual step the fixture exercises.
oc -n game-2048 expose service ui --name ui
```

Never deploy the source manifest onto the OpenShift target to "get a Route" —
that defeats the test. The `Route` must be created as an explicit post-migration
step, because the migration itself does not produce one.

## Expected OpenShift changes

| Resource | Source (EKS) | Target (OpenShift) |
| --- | --- | --- |
| UI entry point | `alb` Ingress | `alb` Ingress migrated as-is (inert); a `Route` must be added manually — Crane does not convert it |

## Validate

```bash
k8sdeploy validate eks-2048 -n game-2048
```

`validate` waits for the UI pod, then probes the game over its external entry
point — the **Route** on OpenShift, or the **ALB** address on EKS — requiring
both HTTP 200 and the `game-container` markup, so an error or redirect page
cannot pass the check. On EKS it first asserts the `Ingress` was given a
load-balancer address (i.e. the ALB controller reconciled it).

## Cleanup

```bash
k8sdeploy remove eks-2048 -n game-2048
```

Removes all resources and (in admin mode) the namespace.

## Verification status

| Step | Status |
| --- | --- |
| Deploy on EKS source | Pass (2026-12-18, EKS us-east-1) |
| Validate (ALB) on EKS source | Not run (no ALB controller on test cluster) |
| Export/transform/apply with Crane | Not run |
| Validate (Route) on OpenShift | Not run |

Deploy was verified on an EKS cluster (us-east-1, containerd >= 2.1): the `ui`
pod reaches `1/1 Running` on `docker.io/kubespheredev/2048:latest`, and an
in-cluster probe of the `ui` Service returns HTTP 200 with the `game-container`
markup. The ALB `validate` path was not exercised because the test cluster has
no AWS Load Balancer Controller, so the Ingress never gets an address. Template
rendering and multi-document YAML validity were also verified locally across
`is_openshift` / `with_ingress` combinations.
