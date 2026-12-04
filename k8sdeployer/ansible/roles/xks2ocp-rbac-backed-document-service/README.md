# xKS-to-OCP RBAC-backed document service

This non-admin fixture runs a PostgreSQL-backed document API using a dedicated
ServiceAccount. A Role restricts that account to `get` only its named policy
ConfigMap. The API uses an explicit projected ServiceAccount token to read that
policy through the Kubernetes API, then reads and writes versioned documents.

Validation proves persisted document data, the API database path, and the
application's least-privilege namespace RBAC after migration.
