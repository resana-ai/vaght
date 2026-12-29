# Runbook: free-time queries (`VaghtSlotLatency`)

Target: p95 under 300 ms for a host, under 1.5 s for a panel of five.

1. Is the 60-second slot cache working? The same query twice within a minute should be answered in
   milliseconds (`http_server_request_duration_seconds` for `/slots`); Valkey down turns the shared parts
   (reservations, limits) into per-pod memory, which is fine but less exact.
2. A panel with eight required members and three pools is the worst case; `computation-timeout` (503
   with `Retry-After`) after five seconds is by design.
3. The busy cache grows with connected calendars: `SELECT count(*) FROM busy_intervals`; the hourly
   cleanup in `vaght-sync` removes periods outside the 60-day horizon and everything of a revoked calendar.
4. A new holiday set or sudden closure invalidates the cache for the affected days: a short spike after
   publishing is expected.
