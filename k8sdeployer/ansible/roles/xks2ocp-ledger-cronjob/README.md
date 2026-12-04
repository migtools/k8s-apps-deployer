# xKS-to-OCP ledger CronJob

This fixture couples a PostgreSQL StatefulSet/PVC with a restricted-SCC-safe
CronJob. It records durable ledger rows, uses `concurrencyPolicy: Forbid`, and
preserves bounded Job history. The source PostgreSQL Pod uses `fsGroup: 0`
only outside OpenShift so a fresh Azure Disk can initialize; an xKS-to-OCP
transform must remove that source-only field before target startup.
