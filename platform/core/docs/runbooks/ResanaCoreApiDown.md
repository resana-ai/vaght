# ResanaCoreApiDown

**What it means.** Prometheus has scraped no API pod for 3 minutes. Sign-in, token issuance, the
Platform API and Core's pages are down for all six products. Tokens already issued keep working
until they expire, because products validate them against the cached JWKS.

**Check**

1. `kubectl -n resana-core get deploy/core-api pods -l app.kubernetes.io/component=api`.
2. If the pods are not Ready, read `/readyz` (see the [index](README.md)). It names the failing
   check: `database` (Postgres or the pooler) or `storage` (S3). If both pass and the pods still
   fail, read their logs.
3. `kubectl -n resana-core describe pod <pod>` shows image pulls, OOM kills and failed probes.
4. If the pods are Ready but not scraped, check the ServiceMonitor, the `core-api` Service
   endpoints and the NetworkPolicy's `metricsFrom`.

**Fix**

- Database: see the CNPG cluster (`kubectl -n resana-core get cluster core-resana-core-pg`) and the
  pooler pods. A full disk or a failover in progress is the usual cause.
- Bad release: `helm -n resana-core rollback core`. A rollback does not undo migrations, so check
  the release notes to confirm the previous image works with the newer schema.
- Crash on start: the log names the setting. Production refuses a short `CORE_SECRET_KEY`, insecure
  cookies and a missing SMTP host.
