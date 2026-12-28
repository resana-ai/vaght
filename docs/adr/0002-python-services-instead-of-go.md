# 2. Python 3.14 and FastAPI for every service, not Go

- Status: accepted
- Date: 2026-12-07

## Context

The spec's service table (`§۴`) names Go for `vaght-api` and `vaght-sync`. The engineering handbook
(§3) overrides the language column: every backend service and worker is Python 3.14 with FastAPI, and
every product repository has the same layout, tooling and CI.

## Decision

`vaght-api` and `vaght-sync` are Python. The slot engine is pure Python (`domain/`), so it is unit
tested and property tested without a database. The scheduler of the spec stays a module of the API
(`jobs/`) with entry points for CronJobs and a dev scheduler.

## Consequences

- One toolchain (`uv`, `ruff`, `mypy --strict`, `pytest`) across the Resana Hire Stack.
- The performance budget (spec §12: p95 < 300 ms for one host) is met by doing the heavy part in
  Postgres (the exclusion constraint) and caching slot answers for 60 seconds; the engine is linear in
  the days asked for (at most 31).
- Python's `zoneinfo` is the tzdb source; the container image carries `tzdata` so a rule change
  needs an image rebuild, which the risk table (spec §13) already assumes.
