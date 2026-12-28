# 4. The database refuses a double booking

- Status: accepted
- Date: 2026-12-07

## Context

Two guests choosing the same time must never both win (spec §4, §11: 100 concurrent requests for one
slot make exactly one booking). A lock in Redis or a check in application code is a race with a window.

## Decision

Every active booking and every active hold has one row per host in `host_blocks` with
`blocked tstzrange` (the meeting plus its buffers) and `EXCLUDE USING gist (host_id WITH =, blocked WITH &&)
WHERE (active)` (`btree_gist`). Writing the booking and its blocks is one transaction; a violation is a
`409 slot-unavailable` with alternatives, or, in a round-robin pool, the next member (at most three
times). Expired holds that overlap are deactivated in the same transaction because `now()` cannot be in
the constraint. A short Redis lock and a re-check of the external calendar come first only to fail fast.

## Consequences

- The invariant holds for the API, the MCP tools, the sync worker and any future writer, and is tested
  with 100 concurrent guests (`test_an_hundred_guests_race_for_one_time_and_exactly_one_wins`).
- Adjacent bookings add their buffers, and the end of one meeting never conflicts with the start of the
  next (`[)` ranges).
- Changing a buffer later only affects new bookings (the row keeps the range it was made with).
