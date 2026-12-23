# 0008. Nothing an agent does for a person outlives their account

Status: accepted

## Context

When an account is erased, Core deletes the person's agent memory, autonomy profiles and connections.
Runs and approvals in flight are different: a run waiting for an approval resumes when anyone
decides it, a finished run starts again when anyone posts a message to it, and a product can still
ask for approvals and check policy on the person's behalf. Any of these would make an agent act for
someone who no longer exists in Core.

## Decision

- Account erasure calls the AI layer's hook (`agents.service.end_for_erased_person`) in its own
  transaction. It cancels every run that acts for the person or that they started and that has not
  ended (reason "the account … was erased"). It cancels every approval still waiting that acts for
  them, that they asked for, or that belongs to one of those runs; products hear `cancelled`
  through `core.approval.decided`. It deletes the one-shot grants approvals left for them. The counts
  go into the `user.erased` audit entry.
- Every other path checks the person too. This also covers people who are only disabled, or who
  left the org:
  - `/policies/check` answers `deny` for a disabled or erased person.
  - A new approval for such a person is refused (422).
  - A message cannot start such a person's finished run again (409).
  - A worker fails a run whose person is no longer an active member of the run's org before it
    takes another step.
- Runs, steps and ledger entries stay as the org's record and keep only the tombstoned id.

## Consequences

- An erased person cannot be brought back by a late decision, a message, a product's retry or a
  worker that held their run.
- A worker in the middle of a step loses its lease and stops. An outward action already approved and
  under way when the erasure commits may still complete. Its product then receives
  `core.user.deleted` and erases the result like the rest of the person's data.
