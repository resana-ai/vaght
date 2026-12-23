# ResanaCoreSchedulerNoLeader

**What it means.** For 10 minutes, no scheduler pod has held the Postgres advisory lock that makes
it leader. Outreach steps, contact-request expiry, approval expiry, cleanup, account erasure, the AI
catalog refresh and the `core_backlog` gauges have stopped. Workers that scale on `core_backlog` hold their size.

**Check**

1. `kubectl -n resana-core get pods -l app.kubernetes.io/component=scheduler` and their `/readyz` on
   port 8020. The body says `"role": "leader"` or `"role": "standby"`.
2. Who holds the lock, in Postgres (connect directly, not through the pooler):

   ```sql
   SELECT pid, application_name, client_addr, backend_start, state
   FROM pg_stat_activity WHERE application_name = 'resana-core-scheduler';
   SELECT pid, granted FROM pg_locks WHERE locktype = 'advisory';
   ```

3. The scheduler connects through `CORE_DATABASE_DIRECT_URL`. A session advisory lock cannot be
   held through a transaction-mode pooler, so this URL must point at Postgres itself (the chart's
   CNPG mode uses the `-rw` service).

**Fix**

- A session holds the lock but no pod leads (a half-open connection): end it with
  `SELECT pg_terminate_backend(<pid>)`. A standby takes over within `CORE_SCHEDULER_STANDBY_SECONDS`.
- No scheduler pods: check the Deployment and the PodDisruptionBudget, and roll back if a release
  broke them.
