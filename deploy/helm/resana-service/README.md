# resana-service

Library chart shared by every Resana product chart (Engineering Handbook §11). It renders, from one
`components` map, everything a product needs on Kubernetes with the same security and conventions
everywhere:

| Template | Renders |
|---|---|
| `resana-service.deployments` · `services` · `hpas` · `scaledobjects` · `pdbs` | one Deployment, Service, HPA or KEDA ScaledObject and PDB per component; non-root UID 10001, read-only root, no capabilities, `RuntimeDefault` seccomp, three probes, zone/host spread |
| `resana-service.rollouts` | Argo Rollouts canary (10% → 50% → 100%) with an SLO analysis for the listed components |
| `resana-service.httproutes` | Gateway API `HTTPRoute`s (Envoy Gateway), one per hostname |
| `resana-service.networkpolicies` | default deny for the product's pods, then each component's `ingressFrom` / `egressTo` |
| `resana-service.configmap` · `externalsecrets` · `serviceaccount` | config, secrets from Vault (External Secrets) and a token-less ServiceAccount |
| `resana-service.servicemonitors` · `slos` · `dashboards` | Prometheus scraping, Sloth SLOs with runbook links, Grafana dashboards |
| `resana-service.cronjobs` · `migrations` · `smoketest` | CronJobs in `Asia/Tehran`, the PreSync migration Job and the `helm test` pod |
| `resana-service.postgres` | a CloudNativePG cluster, PgBouncer pooler and nightly backups |

> **Vendored copy.** Until `resana-ai/helm-charts` publishes to `oci://ghcr.io/resana-ai/charts`,
> each product repository carries this chart unchanged at `deploy/helm/resana-service` and depends
> on it with `repository: file://../resana-service`. `VENDOR.json` pins the version.

Licence: Apache-2.0.
