# 14. Guest data: minimum collected, anonymised after the period

- Status: accepted
- Date: 2026-12-07

## Context

A guest is a person who never signed up. Spec §10: name plus one way to be reached, nothing else;
form answers only for the host; deletion on request; the booking stays for the host.

## Decision

`Guest` holds the name, a phone and e-mail (both optional but one), the answers and the HMAC of the manage
token; a job anonymises them 12 months after the meeting (3-24 configurable, fixed at 12 on the free
plan), and `DELETE /v1/public/bookings/{token}/guest-data`, `core.user.deleted` and `core.dsr.requested`
do it at once; the booking then reads «اطلاعات مهمان پاک شده». Contacts are keyed by HMAC for limits and
lookups. The ICS feed, events, MCP answers and calendar events carry no contact or answer.

## Consequences

- Reports show aggregates only; the export includes contacts only for the host's own bookings or an org admin.
- Nothing about a guest leaves Vaght without a tool call of a person with the right.
