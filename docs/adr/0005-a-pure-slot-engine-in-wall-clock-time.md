# 5. A pure slot engine that thinks in wall-clock time

- Status: accepted
- Date: 2026-12-07

## Context

Free time is `(hours ∪ additions) − closures − holidays − busy − bookings − holds`, in the host's zone,
for hosts in many zones, across daylight-saving changes, and the answer must be explainable and
repeatable (spec §3 "موتور دسترس‌پذیری").

## Decision

`domain/slots.py` and `domain/tz.py` hold the engine: rules are stored as wall-clock times in the
schedule's IANA zone and converted to UTC per calendar day with tzdb. The hour that does not exist on a
spring-forward day is never offered, the repeated hour once. The engine takes plain data and returns
slots or the reason code of a missing hour; it does no I/O, no randomness and no AI. Tie-breaks in
round-robin are `last_assigned_at`, then `host_id`.

## Consequences

- Property tests for Tehran (fixed +03:30 since 1402, history honoured), Berlin and Toronto around their
  changes; the explain endpoint is the same code path with the reasons switched on.
- A guest never gets a reason, only the hosts and coordinators do (privacy of teammates' calendars).
- The engine is easy to run for a panel of eight members: it is set algebra over intervals.
