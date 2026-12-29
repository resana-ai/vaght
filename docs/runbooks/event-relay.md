# Runbook: events

Events are written to `outbox` in the business transaction; `vaght_api.events.relay` publishes them to
Kafka in order and marks them. Audit entries in the same table go to Core's `POST /audit/events`.

```sql
SELECT topic, count(*), min(created_at) FROM outbox WHERE published_at IS NULL GROUP BY topic;
```

- A growing backlog: is the relay running (`kubectl get deploy vaght-relay`), can it reach Kafka and
  Core (audit entries retry until Core answers)?
- A consumer says it never saw a booking: events carry ids only (`GET /v1/bookings/{id}` has the rest)
  and `external_ref`; check `vaght.booking` on the topic (`rpk topic consume vaght.booking -n 5`).
- Redelivery is harmless: every consumer records the event id first (`processed_events`).
- Metric: `vaght_events_published_total` by topic. Contracts: `make events-check` validates `contracts/events/` against Core's envelope.

## Audit entries that Core refused

**Alerts:** `VaghtDeletionEntryRefused` (page) and `VaghtAuditEntryRefused` (ticket) on `vaght_audit_entries_refused`, and in the log `audit_entry_refused`. Core will never take these
entries (the organisation removed the product or was closed, or the entry is malformed). They keep their
content and a mark in `outbox`, and hold up nothing. `kind="deletion"` is about erased data: treat it the same
day, because the proof of a deletion is missing in the organisation's audit log.

```sql
SELECT id, refused, created_at, convert_from(payload, 'UTF8')::json->'data'->>'action' AS action
FROM outbox WHERE refused IS NOT NULL ORDER BY created_at;
-- send one again after its cause is repaired
UPDATE outbox SET refused = NULL, published_at = NULL WHERE id = 'evt_...';
```

**Alert:** `VaghtOutboxWaiting` (page): `vaght_outbox_oldest_waiting_seconds` is above 300 seconds, so the relay is not running, or cannot reach Kafka or Core.

**Alert:** `VaghtOutboxMeasureMissing` (ticket): these measures have been gone for 15 minutes, so the alerts above are blind. Is the API
up, can monitoring reach its `/metrics`, and does its log say `outbox_state_unknown` (no database)?
