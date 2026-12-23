# ResanaCoreApiErrors

**What it means.** More than the configured share (`metrics.prometheusRule.errorRatio`) of API
requests answered 5xx for 10 minutes.

**Check**

1. Find the routes:
   `topk(10, sum by (route, status) (rate(core_http_requests_total{status=~"5.."}[5m])))`.
2. Read the API's error logs from the same minutes. An unhandled error is logged with its
   traceback, which names the failing call. With `CORE_OTEL_ENDPOINT` set, the trace of a failing
   request shows the slow or failing span.
3. `/readyz` on an API pod shows whether the database or storage is failing.

**Fix**

- A dependency (Postgres, pooler, Valkey, S3, Kafka): fix the dependency. The API recovers by
  itself.
- `/platform/v1/ai/*` only: the model router answers 503 when every candidate model is parked. The
  breakers reopen on their own; see the AI layer section of the README.
- One route after a release: roll back with `helm -n resana-core rollback core`.
