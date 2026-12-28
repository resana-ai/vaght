# 7. Calendar providers behind settings, with a stand-in for tests

- Status: accepted
- Date: 2026-12-17

## Context

The spec wants Google, Microsoft and CalDAV through Core's integrations hub, free/busy only. Core v2
has no such hub. The sync logic (staleness policy, circuit breaker, retries for 24 hours, conflict
detection after a booking, revocation) must still be built and tested.

## Decision

`CalendarGateway` is the one place that talks to a provider. Providers are `internal` (always on),
`resana` (Core v2's calendar, on), `google`, `microsoft`, `caldav` (off), and `fake` (an in-process
CalDAV-like calendar stored in `test_calendar_events`, on only with `VAGHT_TEST_CALENDAR=true`, used by
the integration tests and the demo). The busy cache (`busy_intervals`) has no column for a title or an
attendee, and a test checks the schema. The events Vaght writes are subtracted from the busy time before
conflicts are looked for, so back-to-back bookings do not alarm.

## Consequences

- Everything but the provider's wire format is tested, with a double that fails, hangs and revokes on
  command.
- Turning Google on later is a Core hub plus three actions in `HttpPlatform.hub_action`.
