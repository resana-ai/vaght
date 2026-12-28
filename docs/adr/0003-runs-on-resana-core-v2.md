# 3. Vaght runs on Resana Core v2

- Status: accepted
- Date: 2026-12-17

## Context

The shared stack moved from the first Core to Resana Core v2 (`resana_core`). Core v2 learns about a
product from its manifest, checks a core scope on every Platform API route, calls a product's MCP
server with an RFC 8693 exchanged token after it has applied policy and approvals itself, and has no
Google, Microsoft or CalDAV hub (its calendar is its own: events products create, working hours and
time off).

## Decision

- **Manifest.** `deploy/resana/product.yaml` is authoritative: clients `vaght-web` (public, PKCE) and
  `vaght-api` (client credentials), the `vaght.*` scopes (`agent: true` for the tool scopes,
  `staff_only` for `vaght.ops:write`), tool classes, events, plans and quotas. `core_registration.py`
  only PUTs the same file for a Core that does not load files, and is off by default.
  `tests/unit/test_core_scopes.py` holds the `core.*` scopes of `vaght-api` to Core's own route table
  (no 403 and no scope that is never used); `test_manifest.py` holds tools, events and quota keys to
  the code.
- **Tokens.** A person's token has `aud` `vaght` and `resana`, `orgs`, and the organisation is the
  `X-Resana-Org` header or the first of `orgs`. An exchanged token (`/mcp/`) has `aud: vaght`,
  `org_id`, the person as `sub` and `act: {sub: resana-core, run, agent}`; the run is kept on the
  booking (`agent_run_id`) and the approval that allowed it on its history.
- **Approvals.** Core's gateway applies policy and approvals before it calls an `outward` tool. The
  tool still asks `/policies/check` once more (Core lets an approved call through once) and answers
  `pending_approval` itself if it is not allowed, so a direct caller of `/mcp/` gets the same contract.
- **Calendar.** Provider `resana`: busy time from `POST /connectors/calendar/free_busy`, bookings as
  events with `source_ref` = booking id (`create_event` / `cancel_event`; Core mails the invitation).
  Google, Microsoft and CalDAV stay behind `VAGHT_GOOGLE_CALENDAR` and friends until Core has a hub
  (`docs/integration-requests.md`).
- **Messages.** Every message and notification carries an `Idempotency-Key`; Core meters SMS itself
  (`unit: sms` in the manifest), so Vaght posts no usage; a `402 quota_exceeded` sends the guest's next
  channel.
- **Audit.** The outbox rows for audit go to `POST /audit/events` in the relay.
- **Cookies** are `vaght_session`, `vaght_refresh`, `vaght_org`, `vaght_oidc`; cookies ignore ports, so
  nothing may share Core's `resana_*` names.

## Consequences

- Vaght is one `PUT` of a file away from another Core: the platform client is the only place that
  knows Core's paths (`platform/`).
- Vendored Core (`platform/core`) gives CI the route table and the event contract checker.
- Two switches stay off until Core v2 has the pieces: other calendar providers, Bale and Telegram
  reminders for guests.
