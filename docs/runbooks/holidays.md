# Runbook: holidays

The `holiday_due` job reminds `ops` on 1 Bahman to publish next year's `HolidaySet` before the end of
Bahman; the `nowruz` job on 1 Esfand suggests closing 1-13 Farvardin to hosts.

1. Enter the official calendar (Institute of Geophysics, University of Tehran) in `/ops/holidays`: each
   day with its Persian and English title and its kind (`official`, `lunar`). A lunar day that depends on
   sighting is `tentative` until announced: the official calendar day closes and the likely next day shows
   «احتمالاً تعطیل».
2. A second person publishes (a new version); hosts see a preview of what changes.
3. When a lunar holiday is announced differently, enter the change as a sudden closure
   ([sudden-closure.md](sudden-closure.md)).
4. The public page `/holidays/{year}` and the ICS feed `/v1/holidays/{year}/{region}.ics` follow
   automatically.
