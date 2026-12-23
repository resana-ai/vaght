# 0002. Tool classes and autonomy decide; approvals are the one human gate

Status: accepted

## Context

Agents act in products: they move applications, send offers, post jobs, message candidates. Some of
these are harmless lookups and some leave the organization or cannot be undone. Each product could
ask its users for confirmation in its own way, but then no org could see or set in one place what
its agents may do alone, and an agent calling tools across products would meet six different rules.

## Decision

- Every tool has a class: `read`, `write`, `outward` (has effects outside Resana) or `critical`. A
  product declares its tools' classes in its manifest. Without one, Core reads the tool's MCP
  annotations, and an unknown tool counts as `critical`.
- Every agent acts under an autonomy mode for an org or a person (`observe`, `suggest`,
  `act_with_approval`, `autonomous_within_limits`) with daily caps. `critical` always needs a person;
  `outward` needs one unless the mode is autonomous and within its cap; `write` needs one under
  `suggest`; `observe` allows only `read`.
- Core's runtime and products ask the same question, `POST /platform/v1/policies/check`, and get
  `allow`, `approval` or `deny`.
- When a person must decide, an **approval** is created with the proposed payload and the fields
  the decider may edit. Members whose role may decide are notified; the decision (`approve`,
  `request_changes`, `reject`, with edits and a note) is `core.approval.decided`. A Core run waiting
  on it resumes with the edited payload. A product's approval leaves a one-shot grant so the
  product's next check is allowed once.
- The person who asked may not decide their own request. Approvals expire after
  `CORE_AGENTS_APPROVAL_TTL_HOURS`.

## Consequences

- One page (`/copilot`, or a product's own inbox) shows everything that waits for a person, from
  every product.
- Raising an agent's autonomy is a setting, not a code change, and the ledger shows what was done
  alone.
- Products must classify their tools honestly. A tool declared `read` that sends mail bypasses the
  gate, so manifests are reviewed like code.
