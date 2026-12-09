# AKS Azure Files RWX fixture

## Migration scenario

[Crane #1138](https://github.com/migtools/crane/issues/1138) / [AKS-13](https://github.com/aufi/move-crane/blob/main/notes/xKS/AKS.md#validation-backlog): two StatefulSet replicas on different AKS nodes mount the same SMB share through one dynamically provisioned `ReadWriteMany` filesystem PVC. Both replicas must read each other's files. The file contents and cross-node read-write behavior must survive the move to a separately provisioned target volume. Without a mapping, the rendered PVC still requests `azurefile-csi` and will not bind on a target that lacks that class. The target does not need Azure Files or identical SMB ownership and mode bits.

## Prerequisites

- **AKS.** Use a dedicated namespace and at least two schedulable Linux nodes with different `kubernetes.io/hostname` labels and access to Azure Files. Check `kubectl --context "$src" get nodes -L kubernetes.io/os,kubernetes.io/hostname` and `kubectl --context "$src" get storageclass azurefile-csi -o yaml`. The operator needs access to read StorageClasses and PVs and manage the fixture and run `pods/exec` in its namespace. For a precreated namespace, pass `-e '{"non_admin_user":true}'` to deploy.
- **Storage.** The selected class must use `file.csi.azure.com` and SMB. An omitted `protocol` uses the driver's SMB default. The role defaults to `azurefile-csi` and `5Gi`. To change them, set `aks_azurefiles_storage_class` and `aks_azurefiles_storage_size` at deploy; pass the same class to validation. For custom classes, use a request size the class supports and mount options that allow UID/GID `1000:1000` to read and write `/mnt/azure`. SMB can map permissions at mount time. See [Microsoft's Azure Files CSI guide](https://learn.microsoft.com/en-us/azure/aks/create-volume-azure-files#mount-options-for-azure-files).
- **OpenShift.** Before applying manifests, the target administrator must provide an existing filesystem class that supports dynamic, cross-node RWX and permissions usable by pods admitted under the namespace's normal SCC. Check the class with `oc --context "$dst" get storageclass "$target_class" -o yaml` and confirm cross-node access with the runtime checks below. The target needs two eligible Linux nodes. The migration operator maps the claim to that class and arranges the data copy. The fixture needs no custom SCC; remove the source UID/GID pins so target admission can assign the runtime identity.

## Deploy and validate on the source

From the repository root, with the deployer installed and its Ansible environment active:

```bash
export KUBECONFIG="$HOME/mig/aks/kubeconfig"
src=your-aks-context
ns=aks-azurefiles-rwx
role=k8sdeployer/ansible/roles/aks-azurefiles-rwx
k8sdeploy --context "$src" deploy aks-azurefiles-rwx -n "$ns"
k8sdeploy --context "$src" validate aks-azurefiles-rwx -n "$ns" \
  -e '{"aks_azurefiles_validation":"seed"}'
k8sdeploy --context "$src" validate aks-azurefiles-rwx -n "$ns"
```

Deploy waits for the PVC and both replicas. If it times out, inspect the reported PVC and pod events. A second node may take time to become schedulable if the pool autoscales. Increase `aks_azurefiles_wait_retries` if needed; the default is 60 retries with five seconds between attempts.

The pinned BusyBox container is idle at startup. `seed` writes `replica-0.txt` and `replica-1.txt` from their respective replicas if missing, then checks both files from both pods. It leaves existing files intact and fails if a checksum differs. Each file contains `AKS Azure Files RWX fixture replica N` followed by a newline. The default validation checks the originals, replaces both pods by UID, checks that the same claim and two distinct nodes are in use, verifies both [expected checksums](files/SHA256SUMS) from both replacements, and only then tests a temporary write in each. Use `-e '{"aks_azurefiles_validation":"read-only"}'` to check both files without restarting pods or writing.

Record a source-only marker before export. Keep its checksum outside the PVC; neither the role nor the target checks can regenerate the file:

```bash
openssl rand -hex 24 | kubectl --context "$src" -n "$ns" exec -i \
  aks-azurefiles-rwx-0 -c fixture -- sh -ec 'cd /mnt/azure; set -C; cat > source-marker.txt'
kubectl --context "$src" -n "$ns" exec aks-azurefiles-rwx-0 -c fixture -- \
  sh -ec 'cd /mnt/azure; sha256sum source-marker.txt' > source-marker.sha256
```

## Export and migrate with Crane

Use Crane `v0.11.1` (embedded KubernetesPlugin `v0.0.10`) and the OpenShift plugin at [revision `21985b28d8e0`](https://github.com/migtools/crane-plugin-openshift/commit/21985b28d8e0), which reports `v0.1.0`. The [workload manifest](files/workload.yml) is the source input. The [sanitized claim export](evidence/source-pvc.yml) and [render diff](evidence/target.patch) show the relevant storage and identity fields from the live run.

```bash
crane export --context "$src" -n "$ns" --export-dir export-rwx \
  --include-gk 'Service,apps/StatefulSet,PersistentVolumeClaim'
crane transform KubernetesPlugin OpenShiftPlugin \
  --export-dir export-rwx --transform-dir transform-rwx
crane apply --transform-dir transform-rwx --output-dir rendered-rwx --skip-cluster-scoped
```

`crane apply` here renders local YAML. Review `rendered-rwx/output.yaml` before applying anything to OpenShift. Set `dst` to the OpenShift context, `target_ns` to the dedicated target namespace, and `target_class` to the administrator-provided RWX filesystem class. For the transfer, both contexts must be in the active kubeconfig. Create the target namespace before starting the transfer. The target administrator must make the OpenShift Route reachable from the AKS transfer pod. Check DNS and network reachability from AKS to the target apps domain before the copy.

Use the target namespace and the StatefulSet identity edits in [the diff](evidence/target.patch) when preparing the Service and StatefulSet. Leave the rendered PVC out of the workload apply: `crane transfer-pvc` creates the target claim with the same name and the class specified on the command line. If that class uses `WaitForFirstConsumer`, the target transfer pod triggers provisioning when it mounts the claim.

Export before scaling down so the rendered StatefulSet keeps its two replicas. Stop fixture writes and wait for both source pods to terminate before the final copy:

```bash
kubectl --context "$src" -n "$ns" scale statefulset/aks-azurefiles-rwx --replicas=0
kubectl --context "$src" -n "$ns" wait --for=delete pod \
  -l app.kubernetes.io/name=aks-azurefiles-rwx --timeout=180s
```

After both source pods exit, transfer the claim with `crane transfer-pvc` over an OpenShift Route:

```bash
crane transfer-pvc \
  --source-context "$src" --destination-context "$dst" \
  --pvc-namespace "$ns:$target_ns" \
  --pvc-name aks-azurefiles-rwx:aks-azurefiles-rwx \
  --dest-storage-class "$target_class" --endpoint route --verify
oc --context "$dst" -n "$target_ns" get pvc aks-azurefiles-rwx -o wide
```

The destination keeps the source request size unless you specify `--dest-storage-requests`. Increase it if the target class requires a larger minimum. Confirm the new claim is Bound, uses the chosen class, and is `ReadWriteMany` with volume mode `Filesystem`. If it stays Pending, capture `oc --context "$dst" -n "$target_ns" describe pvc aks-azurefiles-rwx` before changing the mapping. A missing class or a provisioner that cannot provide RWX is a storage prerequisite failure. After a successful copy, apply only the adjusted Service and StatefulSet, for example `oc --context "$dst" -n "$target_ns" apply -f target-workload.yaml` after saving those two objects to that file. Keep the source PVC until target verification is complete.

## Expected OpenShift changes

| Object and field | Source value or behavior | Expected target | Owner and reason |
| --- | --- | --- | --- |
| PVC `spec.storageClassName` | `azurefile-csi`, provisioner `file.csi.azure.com`, SMB | Explicit compatible target RWX filesystem class | Crane can recognize this case from the source class provisioner and protocol (SMB by default) together with the claim's `ReadWriteMany` and `Filesystem` fields. If there is no mapping, Crane should report the missing target RWX class before transfer. The operator chooses the class; the tested render leaves `azurefile-csi` in place. |
| PVC `spec.volumeName`, binding annotations and status | Bound to an Azure CSI PV | Absent before provisioning | Crane strips source binding fields. The target controller provisions a separate PV. Do not carry over the Azure volume handle or source SMB mount options. |
| PVC access mode, volume mode and requested size | `ReadWriteMany`, `Filesystem`, `5Gi` | Preserve access and volume mode. Size must fit the data and target class. | Crane preserves the claim requirements. The operator can increase the request for the target class. |
| StatefulSet `spec.template.spec.securityContext` | Pins UID/GID `1000:1000` | Drop `runAsUser` and `runAsGroup`. Keep `runAsNonRoot` and `RuntimeDefault`. | The tested render leaves the explicit pins in place. This is the same SCC behavior covered by the [fixed-identity PostgreSQL fixture](../xks2ocp-fixed-identity-postgresql/README.md). Apply the identity edit for this storage test. |
| StatefulSet pod template, Service and PVC references | `fixture` mounts the shared claim; two Linux nodes are required | Preserve mount path, shared claim, headless Service, stable ordinals and hard anti-affinity. | Crane preserves the references. The target administrator provides suitable nodes. |

## Validate on OpenShift

Set `dst` to the target context and `target_ns` to the namespace where you applied the migrated manifests. Use the checksum receipt from the source run. Do not run the AKS seed action on OpenShift.

```bash
set -o pipefail
oc --context "$dst" -n "$target_ns" rollout status sts/aks-azurefiles-rwx --timeout=300s
oc --context "$dst" -n "$target_ns" get pvc aks-azurefiles-rwx -o wide
oc --context "$dst" -n "$target_ns" get pods -l app.kubernetes.io/name=aks-azurefiles-rwx \
  -o 'custom-columns=NAME:.metadata.name,NODE:.spec.nodeName,SCC:.metadata.annotations.openshift\.io/scc'

for i in 0 1; do
  cat "$role/files/SHA256SUMS" source-marker.sha256 | \
    oc --context "$dst" -n "$target_ns" exec -i "aks-azurefiles-rwx-$i" -c fixture -- \
    sh -ec 'test "$(id -u)" -ne 0; id; cd /mnt/azure; sha256sum -c -' || exit 1
done

for i in 0 1; do
  oc --context "$dst" -n "$target_ns" exec "aks-azurefiles-rwx-$i" -c fixture -- \
    sh -ec 'cd /mnt/azure; stat -c "%u:%g %a %n" . replica-*.txt;
      probe=$(mktemp .rwx-probe.XXXXXX); trap "rm -f \"$probe\"" EXIT;
      printf "%s\n" "$probe" > "$probe"; test "$(cat "$probe")" = "$probe"' || exit 1
done
```

Expect a Bound target claim, two pods on distinct nodes under the normal SCC (usually `restricted-v2`), three matching checksums per pod, and a successful write and read in each. Judge permissions by what the workload can read and write. Record the observed ownership and modes; SMB mount mappings need not match the target filesystem's metadata.

## Cleanup

When the source is no longer needed, run `k8sdeploy --context "$src" remove aks-azurefiles-rwx -n "$ns"`. This waits for the StatefulSet and its pods to go away before deleting the Service and PVC. The namespace and shared StorageClass remain. The bound PV's `Delete` policy, used by `azurefile-csi`, asks the CSI provisioner to delete the PV and the Azure file share. With `Retain`, the share remains and an administrator handles its disposal. Do not remove the source just to stop writers for the final copy.

On the target, delete the migrated StatefulSet and wait for its pods to leave before deleting the headless Service and target claim. Use `oc --context "$dst" -n "$target_ns"`; the target PV's reclaim policy decides whether its backing storage is deleted or retained.

## Verification status

Run on 2026-12-08 with the `aks-azurefiles-rwx` working tree based on `a5c91c4`. The AKS cluster ran Kubernetes `v1.34.12` in East US with two Ubuntu 22.04.5 `amd64` Linux nodes after autoscaling. Azure Files CSI was `v1.34.11-6`. The stock `azurefile-csi` class used `Standard_LRS`, SMB by default, `Immediate` binding, `Delete` reclaim, and `mfsymlinks,actimeo=30,nosharesock`. The backing PV reported `file.csi.azure.com`, `5Gi`, `Filesystem`, and RWX. Both pods saw a `cifs` mount, a `0:0` owner and mode `0777` on the directory and seeded files, and could read and write as `1000:1000`.

Repeated on 2026-12-09 with role commit `2d79f3e` on the AKS cluster from Jenkins build `ocpctl-deploy/59` (Kubernetes `v1.34.12`). The second Linux node joined during deployment. Both replicas shared a Bound `5Gi` RWX claim backed by `file.csi.azure.com`. Seed, read-only and persistence validation passed. Both replacement pods matched both checksums and wrote a new probe as UID `1000`. That run left the claim in `aks-azurefiles-rwx-build59`.

| Stage | Status | Evidence or blocker |
| --- | --- | --- |
| AKS deployment and placement | Passed | The first attempt with a short timeout caught `FailedScheduling` while autoscaling. After the second Linux node joined, deploy found both replicas mounted on distinct nodes. Repeat deploy reported zero changes. |
| Source checksum and persistence checks | Passed | Read-only validation rejected the unseeded claim. Repeated seed reported zero changes. Both replacement pods read both original checksums before each passed a write probe. The [source marker checksum](evidence/source-marker.sha256) also matched in both replacements. |
| Crane export | Passed | Exported the Service, StatefulSet, and PVC using the allowlist above. |
| Crane transform and render | Passed | The render dropped source PVC binding, but left the AKS class and explicit UID/GID. See the proposed [manual edits](evidence/target.patch). |
| Data transfer | Not run | The `crane transfer-pvc` procedure above has not been run for this fixture. The source marker receipt in `evidence/` belongs to the 2026-12-08 run. Create a fresh marker and receipt before transferring from build `59`. |
| OpenShift admission | Not run | The rendered manifests were not applied to a target. |
| OpenShift runtime | Not run | Target checksum, placement, metadata and write checks require a completed copy and admitted pods. |
| Cleanup | Passed | In a separate test namespace, `remove` cleared the workload, Service and claim. A second run reported no changes. The bound PV was gone; the Azure API was not checked separately. |
