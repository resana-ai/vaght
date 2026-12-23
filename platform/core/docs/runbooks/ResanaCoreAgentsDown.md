# ResanaCoreAgentsDown

**What it means.** No `agents` pod has been scraped for 5 minutes. Runs that Core executes (Hire
Copilot and product agents with `executor = core`) are not being driven. Runs stay queued, and a
run that was in progress is picked up again once its lease runs out. Approvals still work: people
can approve or reject, and the run continues when a worker returns.

**Check**

1. `kubectl -n resana-core get pods -l app.kubernetes.io/component=agents`, then `describe` and
   `logs --previous`.
2. The crashing pod's log names what failed at start. `/readyz` on port 8029 answers once the role
   has started.
3. `core_backlog{queue="agent_runs"}` shows how many runs are waiting.

**Fix**

- Crash loop after a release: `helm -n resana-core rollback core`.
- Database unreachable: see [ResanaCoreApiDown](ResanaCoreApiDown.md). The agents role uses the same
  pool settings.
- Runs whose worker died more than `CORE_AGENTS_MAX_RECOVERIES` times are failed on purpose. Look
  at their status reason before re-running them.
