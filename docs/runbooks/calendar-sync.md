# Runbook: calendar sync (`VaghtCalendarSync`)

`vaght-sync` reads busy time every 5 minutes (active hosts) or 30 (idle), writes booking events with
retries for 24 hours, and detects conflicts. Metrics: `vaght_sync_polls_total`, `vaght_sync_writes_total`, `vaght_sync_conflicts_total`,
`vaght_sync_oldest_due_seconds` (how late the oldest due poll is). Providers: `resana` (Core v2's calendar), the others are off
until Core has a hub (docs/integration-requests.md).

- **Busy is stale** (`stale: true` in a slot answer, `age_seconds` in `GET /v1/calendars/{id}/status`):
  the `accept` policy books on data up to 12 hours old, `block` (panels) refuses after 2 hours. Trigger
  `POST /v1/calendars/{id}/resync` (the host's button «بازخوانی»).
- **Circuit open** (`calendar_down` notice): three failures in a row; the loop backs off up to an hour.
  Check Core's `/platform/v1/connectors/calendar/free_busy` with the service token and the
  `core.connectors:use` scope.
- **«در تقویم ثبت نشد»**: `calendar_writes` row with `status = 'failed'` after 24 hours; the host can
  retry or download the ICS. The booking is never cancelled for a failed write.
- **Revoked** (`core.connection.revoked`): the busy cache of that calendar is dropped and the host is
  told; bookings stay and remain in the ICS feed.
- **Duplicate events:** Core dedupes by `source_ref` = booking id; a duplicate means two Vaght
  installations writing to one Core.
