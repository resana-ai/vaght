# Runbook: booking integrity (`VaghtBookingLatency`, double booking reports)

Postgres is the only source of truth (ADR 0004): `host_blocks` has an exclusion constraint, so two
active bookings of one host never overlap. A report of «two meetings at once» is therefore almost
always a different host, a buffer, or an external calendar.

```sql
-- the blocks of a host around a time (set app.bypass_rls only in a maintenance session)
SELECT source, source_id, blocked, active FROM host_blocks
WHERE host_id = 'hst_…' AND blocked && tstzrange('2026-10-07 06:00+00', '2026-10-07 09:00+00')
ORDER BY lower(blocked);
```

| Symptom                                              | Likely cause                                          | Action                                                                                                      |
| ---------------------------------------------------- | ----------------------------------------------------- | ----------------------------------------------------------------------------------------------------------- |
| Two bookings at the same time for a round-robin team | they went to different members                        | expected; the pool offers a time while any member is free                                                   |
| A guest got `409 slot-unavailable`                   | someone else took it first; alternatives were offered | expected                                                                                                    |
| A booking overlaps an event in the host's calendar   | the external event was made after the booking         | the host gets a `conflict` notice and may move it; nothing is cancelled                                     |
| A hold never expires                                 | the `holds` job is not running                        | check the CronJob (`kubectl get cronjob vaght-holds`); expired holds stop counting anyway at the next write |
| Slow confirmation                                    | the live calendar re-check (1.5 s timeout)            | see [calendar-sync.md](calendar-sync.md); the booking follows the stale policy                              |

Never edit `bookings`, `host_blocks` or `round_robin_state` by hand: cancel or move through the
dashboard or the API so events, reminders and calendars stay consistent.
