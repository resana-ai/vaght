# ResanaCoreWorkerDown

**What it means.** No worker pod has been scraped for 5 minutes. Events stay in the outbox (nothing
is lost), but products receive no `core.*` events and no mail, SMS or webhooks are delivered.
Inbound mail is refused, and senders retry.

**Check**

1. `kubectl -n resana-core get pods -l app.kubernetes.io/component=worker`, then `describe` and
   `logs --previous` for a crashing pod.
2. The crashing pod's log names what failed at start, usually Kafka or Postgres.
3. With KEDA: `kubectl -n resana-core get scaledobject core-resana-core-worker`. A ScaledObject that
   cannot read its triggers holds at the fallback replica count, so this alert means the pods
   themselves fail.

**Fix**

- Kafka unreachable: fix the brokers. The outbox relay resumes from the first unpublished event.
- Crash loop after a release: `helm -n resana-core rollback core`.
- When the workers are back, watch `core_backlog` drain (see [ResanaCoreBacklog](ResanaCoreBacklog.md)).
