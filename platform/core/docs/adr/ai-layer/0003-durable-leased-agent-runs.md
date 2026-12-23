# 0003. Agent runs are rows, steps are written before they act, and workers hold runs by lease

Status: accepted

## Context

An agent run can last minutes or days: it waits for approvals, for people's messages, for slow
products. Pods restart and deploys happen in the middle. An agent that sends an offer twice after a
restart, or forgets that it already did, is worse than no agent.

## Decision

- A run is a row in `agent_runs` with a state machine:
  `queued → running → awaiting_approval → … → succeeded | failed | cancelled | budget_exhausted`.
  Each thing it does is an `agent_steps` row, written before the next thing happens.
- `resana-core agents` workers claim runnable runs with `FOR UPDATE SKIP LOCKED` and hold them under
  a lease they keep renewing. A run whose worker died is claimed again when its lease runs out,
  and fails after `CORE_AGENTS_MAX_RECOVERIES`.
- Every tool call has the idempotency key `<run>:<step>:<n>`. The gateway never runs a finished call
  twice, and reports an interrupted `outward` or `critical` call instead of repeating it.
- Budgets (steps, tokens, USD, tool calls) are checked against the rows the run really wrote
  (`ai_calls`, `agent_tool_calls`), not against counters the loop keeps.
- Products whose agents run in their own code (Ahanroba, Niroo) register their runs, ledger entries
  and approvals here (`executor: product`) and report status themselves.

## Consequences

- A killed worker costs a lease's time, never a repeated outward action. The test suite kills one
  with SIGKILL in the middle of an outward call.
- The SSE stream of a run is a read of its steps, so a reconnecting client (`Last-Event-ID`) misses
  nothing.
- Workers scale horizontally on `core_backlog{queue="agent_runs"}`.
