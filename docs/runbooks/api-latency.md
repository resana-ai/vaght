# Runbook: API latency (`VaghtApiLatency`)

99 % of requests within 500 ms. Check the slowest routes first (`http_server_request_duration_seconds`
by `http_route`).

- Slot queries slow: [slot-latency.md](slot-latency.md).
- Dashboard lists slow: missing index (`bookings (tenant_id, status, lower(during))`), a very large
  organisation; the list is cursor paginated, a client asking for `limit=100` repeatedly is rate limited.
- Every route slow: database CPU or locks (`pg_stat_activity`), Valkey latency, a slow Core
  (`platform_call_failed` log lines).
