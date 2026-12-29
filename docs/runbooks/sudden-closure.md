# Runbook: a sudden closure (official notice)

Only from an official announcement (provincial governor, crisis headquarters, government), never from
rumours; the source URL is required. Target: entered within 30 minutes of the notice, at night too.

1. `ops` (staff, scope `vaght.ops:write`) opens `/ops/closures` and enters the regions (province or city),
   the dates, the scopes (`all`, `government`, `education`, `banks`), the cause and the notice's URL and
   time. The entry is a `draft`.
2. A second person opens the draft, checks it against the notice and publishes it. Within a minute the
   covered days are closed for schedules that respect that scope and the slot cache is invalidated.
   Existing bookings are never cancelled.
3. Affected hosts get an in-app notice at once (quiet at night) and an SMS at 07:00 on the day if they
   did nothing; the proposal flow (`GET /v1/sudden-closures/{id}/impact`, `POST .../propose-reschedule`)
   offers each guest three new times.
4. A wrong notice: `retract` it; the days reopen and the hosts and guests get a correction.
