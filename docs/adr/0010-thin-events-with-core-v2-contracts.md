# 10. Thin CloudEvents with Core v2 contracts

- Status: accepted
- Date: 2026-12-17

## Context

Spec §9: events carry ids and `external_ref`, never a name, contact, time or meeting link. Core v2
requires a contract per event type: a JSON Schema for the whole CloudEvent, with `tenantid` required.

## Decision

Pydantic models in `events/catalog.py` (extra fields forbidden) generate `contracts/events/<type>.json`
with the envelope by reference and an example; consumed Core events are copied to
`contracts/events/consumed/`. `platform/core`'s `check_event_contracts` runs in CI against the manifest.
Events go through a transactional outbox (`outbox`) and a relay; consumers record the event id
in `processed_events` first, so a redelivery changes nothing.

## Consequences

- Kadr and Niroo read `GET /v1/bookings/{id}` for the time and the link, with their own permissions.
- `external_ref` comes back unchanged on links, bookings, tool answers and events.
