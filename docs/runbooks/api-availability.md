# Runbook: API availability (`VaghtApiAvailability`)

The SLO is 99.9 % of requests without a 5xx. The public booking pages and the MCP tools stop with it.

1. `kubectl -n vaght get pods -l app.kubernetes.io/component=api`: crash loops, readiness.
2. `/readyz` says which dependency is down (database, Valkey is optional, Core). Logs: `kubectl logs deploy/vaght-api | jq 'select(.status>=500)'`.
3. **Database:** connections (`max_connections`), failover in CloudNativePG, a migration that holds a lock.
4. **Core unreachable:** sign-in and authorisation checks fail (the platform client answers 503); public
   pages and the slot engine do not need Core. Check Core's `/readyz` and the `core` network policy.
5. **A bad release:** roll back with Argo (`argocd app rollback vaght`); migrations are expand/contract,
   so the previous image runs on the new schema.
