# 1. Record architecture decisions

- Status: accepted
- Date: 2026-12-07

## Context

Decisions that change how Vaght is built or run, and every place it deviates from the Persian spec
(`docs/spec.fa.md`), need a short written reason that outlives the people who made them.

## Decision

One file per decision in `docs/adr/`, numbered, with Context, Decision and Consequences. A decision
is changed by a new record that supersedes the old one; the old one stays. A deviation from the spec
says which line of the spec it departs from and why.

## Consequences

- New contributors can read why the code is the way it is.
- The index in `README.md` is the table of contents of the product's architecture.
