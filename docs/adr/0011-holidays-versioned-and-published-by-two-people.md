# 11. Holidays and sudden closures: versioned and published by a second person

- Status: accepted
- Date: 2026-12-07

## Context

Official holidays include lunar days that are only certain after sighting, and sudden closures
(pollution, energy, weather, mourning) are announced at night. A wrong closure closes many people's
days.

## Decision

`HolidaySet` has a region, a year and a version; entering and publishing are two people in the internal
`ops` area (`vaght.ops:write`, staff only). A lunar day not yet announced is `tentative` (shown as
«احتمالاً تعطیل», not closed). A published sudden closure closes the days it covers for schedules that
respect its scope within a minute (the slot cache is invalidated), never cancels a booking, and lists the
affected bookings for a one-click proposal of new times; a `retracted` closure reopens the days.

## Consequences

- Dates, causes and the source URL are public data (no scraping; entered from the official notice).
- The nightly reminder to publish the next year's set (1 Bahman) is a scheduled job.
