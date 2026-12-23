# ResanaCoreApiSlow

**What it means.** The API's p95 latency has been above `metrics.prometheusRule.latencySeconds`
for 15 minutes.

**Check**

1. Which routes:
   `histogram_quantile(0.95, sum by (le, route) (rate(core_http_request_duration_seconds_bucket[5m])))`.
2. CPU: `kubectl -n resana-core top pods -l app.kubernetes.io/component=api`. Check whether the HPA
   is at `maxReplicas` (`kubectl -n resana-core get hpa`).
3. Database: in the CNPG cluster, look at `pg_stat_activity` for long-running or waiting
   statements, and at the pooler's `SHOW POOLS` for clients waiting on a server connection
   (`cl_waiting`).

**Fix**

- HPA at its ceiling: raise `api.autoscaling.maxReplicas`. Check the pooler's
  `max_client_conn` still covers pods × (`CORE_DB_POOL_SIZE` + `CORE_DB_MAX_OVERFLOW`).
- Clients waiting in the pooler: raise `default_pool_size`, within Postgres' `max_connections`.
- One slow query: find it in `pg_stat_statements` and report it with the route.
- AI routes are slow by nature (model calls) and stream; they are expected near the top of the
  list.
