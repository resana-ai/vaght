# Integration requests

What Vaght needs from Resana Core v2 or from another product that does not exist yet. Each item
says which repository and file or endpoint, what it must do, and how Vaght's side was tested. The
coordinator applies them. Vaght codes against the contract behind a setting that stays off until the
other side is there.

## 1. Resana Core v2

### 1.1 Calendar providers (spec §8)

The internal calendar and private ICS feed work independently of external providers. Core's
Resana calendar reads free/busy time and time off and writes events under a stable booking key.
The optional Google provider uses a personal grant in Core's vault and primary-calendar free/busy.
Hosts granting event access can create Google Meet conferences and cancel calendar events that
Vaght created. Pending grants leave the current write target in place until the first successful sync.

See [deployment and verification](external-core.md#calendar-and-meeting-providers) for setup,
including the Google OAuth callback and test boundaries. The PostgreSQL and worker checks in
`apps/api/tests/integration/test_google_calendar.py` replace the Core transport.
`tests/cross_product/google_meet.py` runs both services and replaces only Google HTTPS.

Remaining work includes Microsoft calendar sync, CalDAV, event-change webhooks and optional
Google guest invitations. Microsoft Teams and Zoom meeting links are supplied by the host.
They do not create events in those providers. No service account or calendar password belongs in Vaght.

### 1.2 `free_busy` must say which product made an event

`free_busy` entries carry `start`, `end` and `kind` only, so the events Vaght itself wrote come back
as busy time. Vaght ignores a busy period that matches one of its own confirmed bookings within 60 s
(`services/calendars.py`, `BOOKING_TOLERANCE`), which also hides a foreign meeting at exactly that time.

- **Needed (`resana-core`, `api/v1_integrations.py::free_busy`):** an `exclude_product` field in the
  body, or `product` and `ref` on every entry. Nothing personal: the product id and `source_ref`.

### 1.3 `core.calendar.changed` names no person

The event has `event_id`, `product` and `change` and no attendees, so Vaght refreshes the busy time of
every Resana calendar of the organisation. **Needed:** `user_ids` (ids only) of organizer and attendees.

### 1.4 File links last at most 24 hours

Spec §3 promises a signed 7-day link for an export. `GET /files/{id}/url` allows `ttl` of 30 s to 24 h.
Vaght mints a fresh link each time the operation is read (`GET /v1/operations/{id}`), so the file stays
available for 7 days through Vaght. **Needed:** nothing, unless Core wants a longer `ttl` for files a
product owns.

### 1.5 Messenger bots for guests (Bale, Telegram)

A guest's reminders go to Bale or Telegram only after the guest started the bot (spec §3). Core v2's
bot connections belong to an organization and need `messenger.hook_url`, and a reply goes only to a chat
that wrote to that bot. Vaght has no bot connection of its own, so guest reminders use SMS (metered by
Core, plan quota) and e-mail, and host notices use `POST /notifications` (in-app).
**Needed:** either a Resana-run bot that any product can send transactional messages through with a
`start` deep link (`https://ble.ir/<bot>?start=<token>`), or the steps to connect Vaght's own bot as
`kind: messenger_bot` per organization. Vaght will then declare `messenger.hook_url`, keep the
chat-to-guest map and answer the buttons «می‌آیم / جابه‌جا کن / لغو».

### 1.6 Holiday reference data

`GET /reference/holidays` serves Iranian public holidays. Vaght keeps its own versioned `HolidaySet`
with two-person review, because it also needs lunar days marked `tentative` and sudden closures
(spec §3). **Possible later:** seed the ops draft of next year from `core.reference.released`
(`kind: holidays`). No change needed now.

## 2. Other products

### 2.1 Sohbat room reservations

Install both manifests in Core. Set `VAGHT_SOHBAT_ENABLED=true`,
`VAGHT_SOHBAT_URL=http://sohbat-api:8000` and `SOHBAT_VAGHT_ENABLED=true`.
For organisations with multiple published kits, map event types explicitly using
`SOHBAT_VAGHT_KITS={"et_example":"kit_example"}`. With no mapping, one published
kit is required. The selected host must be an interviewer or above in that organisation.

Vaght requests a Core service token for audience `sohbat` and scope
`sohbat.bookings:write`. Only `vaght-api` can reserve a room at
`POST /v1/integrations/vaght/rooms` or cancel it at
`DELETE /v1/integrations/vaght/rooms/{room_id}`. A reservation includes
`booking_id`, optional `previous_booking_id`, `event_type_id`, `interviewer_id`,
`title` and a timezone-aware `scheduled_at`. The response contains only
`id` and `room_url`. Keep both products on the same event bus so created,
rescheduled and cancelled events reach Sohbat even if the direct call times out.

### 2.2 Kadr and Niroo: interview scheduling

Vaght offers: `vaght.create_scheduling_link` (`write`; `event_type_id`, `prefill`, `holds`, `expires_in_days`,
`max_uses`, `external_ref`), `vaght.list_event_types`, `vaght.find_availability`, `vaght.list_bookings`
(each answer echoes `external_ref`), and the events `vaght.booking.created|rescheduled|cancelled|completed|no_show`
and `vaght.scheduling_link.expired` (ids and `external_ref` only; times come from `GET /v1/bookings/{id}`).

- **Needed in Kadr (`kadr-temp`, the "interview" pipeline stage) and Niroo:** call
  `create_scheduling_link` through Core's MCP gateway with `external_ref = "kadr:<application id>"`
  (or `niroo:<id>`), send the returned `url` to the candidate, consume the events above and move the
  card on `completed` and `no_show`.
- **Tested:** `scripts/live_check.py` creates a link with an `external_ref`, books through it, and reads
  `vaght.booking.created` from Redpanda with the same `external_ref`.

### 2.3 Pazira: first-day meetings

Vaght offers the same tools; Pazira calls `create_booking` for an employee with
`external_ref = "employee:pazira:<id>"` as the person (an `outward` tool: a person approves).

### 2.4 Jooya (agent) and Core Copilot

`find_availability` then `create_booking` (`outward`: Core asks the person first). The approval card
text is in the approval's `payload.card` (both time zones, which data is shared).
**Needed in Core Copilot's skills:** a "book an interview time" skill that names these two tools.

## 3. Platform behaviour worth knowing (no change asked)

- `POST /notifications` and `POST /messages` need an `Idempotency-Key` (Vaght always sends one).
- An SMS beyond the plan's `sms_monthly` quota is a `402 quota_exceeded` from `POST /messages`; Vaght
  falls back to the guest's next channel.
- `POST /files` accepts a content type only from Core's allow-list; exports are CSV and JSON.
