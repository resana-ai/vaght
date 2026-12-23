# ResanaCoreBacklog

**What it means.** More than `metrics.prometheusRule.backlog` items have been waiting in one queue
for 15 minutes. The scheduler measures the queues:

| queue | Waiting | Drained by |
|---|---|---|
| `outbox` | Events not yet published to Kafka | worker (outbox relay) |
| `messages` | Mail and SMS due for (re)delivery | worker |
| `webhooks` | Webhook deliveries due | worker |
| `messenger` | Bot updates due for a product's hook (`messenger_updates`) | worker |
| `scans` | Uploaded files waiting for ClamAV | worker |
| `outreach` | Outreach enrollments with a due step | scheduler (`outreach` job) |
| `agent_runs` | Core-executed agent runs queued or in progress | agents |

**Check**

1. Is the draining role running and scaled? `kubectl -n resana-core get pods,scaledobject,hpa`.
2. Is the queue's own dependency healthy? Kafka for `outbox`, the SMTP or SMS provider for
   `messages`, ClamAV for `scans`, the endpoints for `webhooks`, models for `agent_runs`.
3. The worker logs a line for every failed delivery, with the reason and the next attempt time.

**Fix**

- Provider outage (SMTP, SMS): deliveries retry with backoff. Wait for the provider, or switch
  providers through the settings.
- `webhooks` growing because of one dead endpoint: deliveries to it back off and finally fail. The
  org's webhook page shows the failures.
- `messenger` growing: a product's bot hook is down or refuses Core's JWT (the worker logs
  `messenger.delivery_failed` with the status). Updates back off on the webhook schedule and are
  then dead-lettered (`core.messenger.update_dead_lettered`, rows with `status = 'dead'`, kept
  for `CORE_MESSENGER_UPDATE_RETENTION_DAYS`). Once the hook is fixed, an operator can requeue
  dead letters with `UPDATE platform.messenger_updates SET status = 'retrying', attempts = 0,
  next_attempt_at = now() WHERE status = 'dead' AND product = '<product>'`; the product dedupes
  by `update_id`.
- Too few workers: raise `worker.keda.maxReplicaCount` (or `agents.keda.maxReplicaCount`). For
  Kafka lag, the worker count is capped by the partitions (`CORE_KAFKA_TOPIC_PARTITIONS`).
