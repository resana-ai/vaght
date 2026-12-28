# 13. An in-process stand-in for Core in tests and standalone runs

- Status: accepted
- Date: 2026-12-07

## Context

Unit and integration tests need a Core that answers in microseconds, with personas, roles, failures
and recorded calls. A standalone `make dev` has no Core.

## Decision

`FakePlatform` implements the same `Platform` protocol as `HttpPlatform` (roles, entitlements, OTP,
messages, notifications, files, approvals, calendar events) and records what Core would have been asked.
`VAGHT_PLATFORM_MODE=fake` is refused outside `dev` and `test`. The live run uses `HttpPlatform` against
the real Core v2 (`scripts/live_check.py`), and `test_platform_http.py` pins the real request and answer
shapes.

## Consequences

- Tests are fast and deterministic; the contract with Core is checked by the scope test, the shape tests
  and the live run, not by trusting the stand-in.
