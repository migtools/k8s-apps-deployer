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
ever deploys this source form — it never creates a `Route` itself. The `Route`
exists on OpenShift solely as the xks2ocp Crane transform of this `Ingress`, so
the fixture passes on OpenShift only after an actual migration. Deploying it
unmodified onto OpenShift leaves no `Route`, and `validate` fails by design.

The EKS→OpenShift regression surface:

- **Internet-facing entry (`alb` Ingress)** — the `alb` IngressClass and
  `alb.ingress.kubernetes.io/*` annotations are AWS-only. The target transform
  must turn this into a `Route` (or an OpenShift-router Ingress). This is the
  clean, isolated test of the Ingress transformation path, with no storage or
  SCC noise around it.

Like the other xks2ocp fixtures, this is intentionally **not** an
OpenShift-source-compatible app; it is a source fixture for the migration path.

## Prerequisites

- **The AWS Load Balancer Controller must be installed** on the EKS cluster for
  the ALB to provision (Helm + IRSA). Without it the `Ingress` object still
  applies cleanly but never gets an address, and `validate` cannot probe the ALB.
- Egress to `public.ecr.aws` for the image.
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

Export the namespace, run the transform, and apply to the OpenShift destination
per the standard crane pipeline. No fixture-specific flags required.

## Expected OpenShift changes

| Resource | Source (EKS) | Target (OpenShift) |
| --- | --- | --- |
| UI entry point | `alb` Ingress | `Route` |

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
| Deploy on EKS source (with ALB controller) | Not run |
| Export/transform/apply with Crane | Not run |
| Validate (Route) on OpenShift | Not run |

Template rendering and multi-document YAML validity verified locally across
`is_openshift` / `with_ingress` combinations.
