# Developing Vaght

[Product overview](README.md) · [Installation](docs/guide/en/deployment.md) · [API and tool inventory](docs/guide/en/interfaces.md)

## About Vaght

Vaght brings a host’s working hours, team coverage, connected calendars and guest-facing booking pages together. For example, a Tehran hiring team and a Berlin candidate can choose a time without manually converting dates or daylight-saving changes.

|                   |                                                                                                                                                                              |
| ----------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Who uses it**   | Hosts (a page of their own), recruiters and coordinators (panels, round-robin, one-time links), interviewers (a fair share, their hours respected). Guests need no account.  |
| **Where it fits** | A shared product of the Resana Hire Stack: people sign in through Resana Core, and Kadr, Niroo, Pazira, Sohbat and Jooya reach it through Core's MCP gateway and its events. |
| **On its own**    | It runs without the other products: pages, calendars, bookings, reminders, teams and reports are all its own.                                                                |
| **Built with**    | Python 3.14 and FastAPI, Next.js 16 and React 19 on `@resana/ui`, PostgreSQL 18 with row-level security, Valkey, Kafka-compatible events, Helm for Kubernetes.               |

## What it does

- **Booking page.** `vaght.resana.ai/negar`: event types (duration, place, questions, buffers, minimum
  notice, window, daily caps), three steps for the guest (type, day and hour, form), no sign-in, server
  rendered and light. Hours are shown in the guest's time zone and calendar (Jalali for Persian,
  Gregorian otherwise), with the host's hour beside it when the zones differ.
- **A free time is the result of rules, not of luck.** Working hours per schedule (several, with date
  ranges), date overrides, Iranian holidays including lunar days that are still `tentative`, sudden
  closures by province, busy time from connected calendars, existing bookings, holds and the five-minute
  reservation while a guest fills the form, all with buffers. Same input, same output; no AI in the path.
  `GET /v1/availability/explain` says why an hour is missing (the guest never sees it).
- **No double booking.** A Postgres exclusion constraint on `host_blocks` (`btree_gist`) is the last word;
  100 concurrent requests for one slot make exactly one booking.
- **Time zones done properly.** Rules are stored in the schedule's IANA zone and converted per day with
  tzdb; the hour that does not exist on a DST day is never offered and the repeated one once.
  `Asia/Tehran` has had no DST since 1402, and its history is honoured.
- **Teams.** Round-robin (`balanced`, `max_availability`, `priority`), panels with required members and
  "at least one of the pool", one-time candidate links with up to three holds and an `external_ref` that
  Kadr and Niroo correlate by, reassignment when a member leaves.
- **Reminders and attendance.** Confirmation at once, reminders 24 h and 1 h before (configurable), quiet
  hours 22:00-08:00 in the guest's zone (moved to 21:00 the evening before), fall-back to the next
  channel, one-tap "I am coming / move / cancel", a "did the guest come?" prompt and automatic completion.
- **Holidays and sudden closures.** An internal `ops` area enters official holidays and closure notices
  with a second person publishing; published closures close the affected days within a minute, never
  cancel a booking, and give hosts a one-click "propose a new time" to the affected guests.
- **Agents.** Core's gateway exposes the [booking and availability tools](docs/agent-actions.md). Reads are free. `create_booking`,
  `reschedule_booking` and `cancel_booking` are `outward` (a person approves in Core), a paid meeting is
  `requires_human`. The guest of an agent booking is always the person the agent acts for.
- **Privacy.** Only free/busy is read from a calendar (`busy_intervals` has no column for a title or an
  attendee); events and the ICS feed carry no phone, e-mail or form answer; guest data is anonymised after
  the retention period or on request, the booking stays for the host as "deleted guest".
- **Embeds.** `<iframe>` or `embed.js` (under 15 KB) with `frame-ancestors` from the owner's allow-list, a
  QR code of the page, `utm_*` kept on the booking. The manage and one-time-link pages are never framed.

## How it fits

```mermaid
flowchart LR
  subgraph Users
    HOST["Host / recruiter"]
    GUEST["Guest / candidate (no account)"]
    AGENT["Agents: Jooya, Copilot"]
  end
  subgraph Vaght["namespace: vaght"]
    WEB["vaght-web<br/>Next.js: booking pages + dashboard"]
    API["vaght-api<br/>REST /v1 · MCP /mcp/ · jobs"]
    SYNC["vaght-sync<br/>calendar busy + event writes"]
    PG[("Postgres 18<br/>RLS + exclusion constraint")]
    RD[("Valkey<br/>slot cache, reservations, limits")]
    KF{{"Kafka<br/>outbox relay"}}
  end
  subgraph CORE["Resana Core v2"]
    IDP["OIDC · Platform API"]
    GW["MCP gateway · approvals"]
    CAL["calendar · files · messages · notifications"]
  end
  HOST --> WEB
  GUEST --> WEB
  WEB --> API
  AGENT --> GW
  GW -->|"exchanged token"| API
  API --> PG
  API --> RD
  API --> KF
  SYNC --> PG
  SYNC --> CAL
  API --> IDP
  API --> CAL
  KF -.->|"vaght.booking.* · vaght.scheduling_link.expired"| OTHERS["Kadr · Niroo · Sohbat · Pazira"]
```

| Service                    | Kind       | What it does                                                                                                                                                                                                                                                                    |
| -------------------------- | ---------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `vaght-web` (`apps/web`)   | Next.js 16 | Public booking pages (SSR, Jalali/Gregorian, fa/en, light and dark), the host dashboard, the `ops` area, the embed widget. Signs in through Core with a PKCE code flow (a BFF: tokens stay in httpOnly cookies `vaght_session`, `vaght_refresh`).                               |
| `vaght-api` (`apps/api`)   | FastAPI    | REST `/v1`, the MCP server at `/mcp/`, the slot engine, bookings, teams, links, holds, reminders, privacy and reports; the outbox relay, the event consumer and the scheduled jobs (`jobs/`) are entry points of the same package. The scheduler of the spec is a module of it. |
| `vaght-sync` (`apps/sync`) | worker     | Reads busy time from calendars every 5 or 30 minutes, writes and cancels events with retries for 24 hours, detects conflicts, expires data of revoked connections.                                                                                                              |

Products never call each other: Kadr and Niroo make candidate links through Core's MCP gateway and read
Vaght's events; Core's gateway calls `/mcp/` with an RFC 8693 exchanged token (`aud: vaght`).

## API, MCP and events

REST: `contracts/openapi/openapi.json` (generated, 120+ operations; RFC 9457 problems with
`https://vaght.resana.ai/problems/<slug>`, cursor pagination, `Idempotency-Key`, `ETag`/`If-Match`,
`RateLimit-*` headers). Scopes are `vaght.<resource>:<read|write>`.

| Area                | Routes (prefix `/v1`)                                                                                                                                                                                                                                                                                                                                                                                                                         |
| ------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Public (no sign-in) | `public/pages/{username}`, `public/teams/{org}`, `public/event-types/{id}[/days\|/slots]`, `public/slot-reservations`, `public/bookings[/{token}[/reschedule\|/cancel\|/confirm-attendance\|/guest-data\|/ics]]`, `public/links/{token}[/select\|/preferences]`, `public/otp[/verify]`, `public/challenge`, `public/abuse-reports`, `public/embeds/{id}`, `holidays`, `sudden-closures`, `holidays/{year}/{region}.ics`, `feeds/{secret}.ics` |
| Host                | `host`, `host/settings`, `host/username`, `host/notices`, `event-types`, `schedules` (+ overrides), `calendars`, `calendar-feeds`, `bookings` (+ reschedule, cancel, no-show, reassign, request-reschedule), `availability/{query,explain}`, `embeds`, `reports/*`, `exports`, `operations/{id}`                                                                                                                                              |
| Team                | `pools`, `org/settings`, `org/closures`, `org/team-page`, `scheduling-links`, `holds`                                                                                                                                                                                                                                                                                                                                                         |
| Ops (staff)         | `ops/holiday-sets`, `ops/sudden-closures`, `ops/abuse-reports`, `ops/usernames/{u}/release`                                                                                                                                                                                                                                                                                                                                                   |

| MCP tool                                                 | Class   | Scope                                                                   |
| -------------------------------------------------------- | ------- | ----------------------------------------------------------------------- |
| `find_availability`                                      | read    | `vaght.availability:read`                                               |
| `list_bookings`, `list_event_types`                      | read    | `vaght.bookings:read`, `vaght.event_types:read`                         |
| `search_records`                                         | read    | `vaght.bookings:read`, `vaght.event_types:read` (each for its own kind) |
| `create_scheduling_link`                                 | write   | `vaght.links:write`                                                     |
| `create_booking`, `reschedule_booking`, `cancel_booking` | outward | `vaght.bookings:write`                                                  |
| `update_booking_page`                                    | outward | `vaght.event_types:write`                                               |

After a booking page change, the assistant receipt shows the page ID, status, version and the edited public fields. The authenticated profile page remains the place to see the complete host record.

Every tool that has one takes and echoes `external_ref`. Events (CloudEvents, ids and `external_ref`
only; contracts in `contracts/events/`, checked with Core's `check_event_contracts`):
`vaght.booking.{created,rescheduled,cancelled,completed,no_show}` and `vaght.scheduling_link.expired`.
Consumed: `core.user.deleted`, `core.dsr.requested`, `core.member.removed`, `core.org.closed`,
`core.product.{installed,uninstalled}`, `core.entitlement.changed`, `core.consent.revoked`,
`core.connection.{revoked,failed}`, `core.calendar.changed`, `core.message.failed`,
`core.approval.decided`, each once (`processed_events`).

### Reconcile booking counts with a CSV

Under **Reports**, choose the last 7, 30 or 90 days, the chart grouping and the
calendar. **Export chart CSV** produces one row per nonempty period, with a total
and a count for each booking status. Sum the `total` column to reconcile the
booking count. The upcoming figure counts confirmed bookings in the next 30
days separately. The CSV contains no guest information.

For an API client, send the same `from`, `to`, `group_by` and `cal` values to
`GET /v1/reports/overview` and `POST /v1/exports`. An example export body is

```json
{
  "format": "csv",
  "from": "2026-09-01T00:00:00+03:30",
  "to": "2026-10-01T00:00:00+03:30",
  "group_by": "week",
  "cal": "jalali"
}
```

The range includes booking starts at `from` and excludes starts at `to`.
Use timestamps with UTC offsets and a range of at most 400 days. The CSV
records UTC limits and the time zone used for day, week or month labels.
Weeks start on Saturday. Choose `jalali` or `gregorian` for both requests.
The report runs again when exported, so a booking edited since the page
loaded can affect the result. Refresh to reconcile any intervening changes.

The export requires a human member with `vaght.reports:read`. Admins can
export team counts and hosts can export their own. The operation returns
a download URL when ready. Omitting `group_by` requests the separate
booking-level CSV or JSON export. Only that mode accepts contact columns
and status filters.

## Configuration

Every setting is an environment variable with the `VAGHT_` prefix (web: see
[docs/configuration.md](docs/configuration.md), generated from the code and checked in CI). The API
table:

<!-- config:start -->

| Variable                          | Default                                                                                                                                                         | Meaning                                                                                       |
| --------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------- |
| `VAGHT_ENV`                       | `'dev'`                                                                                                                                                         | stricter checks in staging and prod                                                           |
| `VAGHT_ROOT_PATH`                 | `'/api'`                                                                                                                                                        | HTTPRoute rewrites /api → /                                                                   |
| `VAGHT_PUBLIC_URL`                | `'https://vaght.resana.ai'`                                                                                                                                     | links in messages and events                                                                  |
| `VAGHT_WEB_URL`                   | `'https://vaght.resana.ai'`                                                                                                                                     | vaght-web: booking pages, /b manage links, /l candidate links, the host dashboard             |
| `VAGHT_DATABASE_URL`              | `required`                                                                                                                                                      | postgresql+asyncpg://…                                                                        |
| `VAGHT_DB_POOL_SIZE`              | `10`                                                                                                                                                            | connections kept open per web worker                                                          |
| `VAGHT_DB_MAX_OVERFLOW`           | `5`                                                                                                                                                             | extra connections in a rush                                                                   |
| `VAGHT_WEB_WORKERS`               | `1`                                                                                                                                                             | API processes in one container                                                                |
| `VAGHT_REDIS_URL`                 | `None`                                                                                                                                                          | Valkey; idempotency keys, caches, short-lived state                                           |
| `VAGHT_KAFKA_BOOTSTRAP`           | `None`                                                                                                                                                          | None disables the outbox relay and consumers (local runs)                                     |
| `VAGHT_OIDC_ISSUER`               | `required`                                                                                                                                                      | Resana identity ("Sign in with Resana")                                                       |
| `VAGHT_OIDC_JWKS_URL`             | `required`                                                                                                                                                      | signing keys of the identity provider                                                         |
| `VAGHT_OIDC_AUDIENCE`             | `'vaght'`                                                                                                                                                       | `aud` of exchanged (MCP) and service tokens                                                   |
| `VAGHT_OIDC_USER_AUDIENCES`       | `['resana', 'vaght', 'vaght-web']`                                                                                                                              | `aud` accepted on a person's token: Core v2 issues those for "resana" (and the client)        |
| `VAGHT_PLATFORM_MODE`             | `'http'`                                                                                                                                                        | "fake" = in-process stand-in for Resana Core in dev, tests and the compose stack              |
| `VAGHT_PLATFORM_API_URL`          | `'https://api.resana.ai/platform/v1'`                                                                                                                           | Core Platform API                                                                             |
| `VAGHT_PLATFORM_TOKEN_URL`        | `None`                                                                                                                                                          | client-credentials token endpoint of identity                                                 |
| `VAGHT_PLATFORM_CLIENT_ID`        | `'vaght-api'`                                                                                                                                                   | the manifest's API client (client_credentials) in Core                                        |
| `VAGHT_PLATFORM_CLIENT_SECRET`    | `''`                                                                                                                                                            | from Vault                                                                                    |
| `VAGHT_CORE_REGISTER`             | `False`                                                                                                                                                         |                                                                                               |
| `VAGHT_MANIFEST_PATH`             | `'deploy/resana/product.yaml'`                                                                                                                                  | the manifest that `core_register` sends                                                       |
| `VAGHT_GATEWAY_BASE_URL`          | `None`                                                                                                                                                          | where Core's product gateway reaches this API                                                 |
| `VAGHT_PLATFORM_TIMEOUT_SECONDS`  | `5.0`                                                                                                                                                           | per call to Core                                                                              |
| `VAGHT_SECRET_KEY`                | `required`                                                                                                                                                      | HMAC contact keys and field encryption (Vault in staging/prod)                                |
| `VAGHT_OTEL_ENDPOINT`             | `None`                                                                                                                                                          | OTLP/HTTP, e.g. http://otel-collector:4318                                                    |
| `VAGHT_LOG_LEVEL`                 | `'INFO'`                                                                                                                                                        | DEBUG, INFO, WARNING, ERROR                                                                   |
| `VAGHT_CORS_ORIGINS`              | `[]`                                                                                                                                                            | browsers call the API through the web BFF, so usually empty                                   |
| `VAGHT_MCP_ALLOWED_HOSTS`         | `['vaght.resana.ai', 'vaght-api.vaght.svc', 'vaght-api.vaght.svc:8000', 'localhost', 'localhost:8000', 'vaght-api:8000', 'localhost:9500', 'api:8000', 'test']` | Host headers the MCP endpoint accepts (DNS-rebinding protection)                              |
| `VAGHT_AUTHZ_CACHE_SECONDS`       | `60`                                                                                                                                                            | cache of Core authorisation answers                                                           |
| `VAGHT_RATE_LIMITS`               | `True`                                                                                                                                                          | false: no per-user, token or IP rate limits (CI's contract fuzzing); refused in staging/prod  |
| `VAGHT_RESANA_CALENDAR`           | `True`                                                                                                                                                          | Core v2's own calendar: other products' events + time off                                     |
| `VAGHT_ZOOM_MANAGED_ENABLED`      | `False`                                                                                                                                                         | Allow Core-managed Zoom meetings for enrolled hosts.                                          |
| `VAGHT_JITSI_BASE_URL`            | `''`                                                                                                                                                            | Trusted HTTPS origin, optionally with an installation path.                                   |
| `VAGHT_GOOGLE_CALENDAR`           | `False`                                                                                                                                                         | Enable after provisioning Google's OAuth client in Core.                                      |
| `VAGHT_MICROSOFT_CALENDAR`        | `False`                                                                                                                                                         | not in Core's hub yet: see docs/integration-requests.md                                       |
| `VAGHT_CALDAV_CALENDAR`           | `False`                                                                                                                                                         | not in Core's hub yet: see docs/integration-requests.md                                       |
| `VAGHT_TEST_CALENDAR`             | `False`                                                                                                                                                         | an in-process CalDAV-like provider ("fake") so sync can be exercised without any account      |
| `VAGHT_BUSY_HORIZON_DAYS`         | `60`                                                                                                                                                            | how far ahead free/busy is cached                                                             |
| `VAGHT_BUSY_POLL_ACTIVE_SECONDS`  | `300`                                                                                                                                                           | hosts with a booking page in use                                                              |
| `VAGHT_BUSY_POLL_IDLE_SECONDS`    | `1800`                                                                                                                                                          |                                                                                               |
| `VAGHT_LIVE_BUSY_TIMEOUT_SECONDS` | `1.5`                                                                                                                                                           | re-check of a calendar right before a booking                                                 |
| `VAGHT_STALE_ACCEPT_HOURS`        | `12`                                                                                                                                                            | "accept" books on busy data up to this old                                                    |
| `VAGHT_STALE_BLOCK_HOURS`         | `2`                                                                                                                                                             | "block" (panels) refuses beyond this                                                          |
| `VAGHT_SLOT_CACHE_SECONDS`        | `60`                                                                                                                                                            |                                                                                               |
| `VAGHT_SOHBAT_ENABLED`            | `False`                                                                                                                                                         | --- Sohbat room as a meeting place (spec §9; Sohbat is built in parallel) ------------------- |
| `VAGHT_SOHBAT_URL`                | `None`                                                                                                                                                          | e.g. http://sohbat-api.localhost:9300                                                         |
| `VAGHT_SOHBAT_TIMEOUT_SECONDS`    | `2.0`                                                                                                                                                           |                                                                                               |
| `VAGHT_SEND_MESSAGES`             | `True`                                                                                                                                                          | false: reminders are planned and logged but nothing is sent                                   |
| `VAGHT_SMS_OTP_DAILY_PER_HOST`    | `50`                                                                                                                                                            |                                                                                               |
| `VAGHT_POW_BITS`                  | `16`                                                                                                                                                            | proof-of-work "captcha" (no third-party service; reCAPTCHA is unreliable in Iran)             |
| `VAGHT_GUEST_RETENTION_MONTHS`    | `12`                                                                                                                                                            | a guest's contact data lives this long after the meeting unless the host chooses otherwise    |

<!-- config:end -->

## Quick start

Use Python 3.14 with `uv`, Node.js 24, pnpm 12.14.0 and Docker Compose. [Installation and first booking](docs/getting-started.md) covers the host, guest and reminder flow.

```sh
make install
make test-unit
make dev
```

`make dev` combines [Vaght](compose.yaml) with the [bundled Core services](compose.core.yaml). Register at `http://localhost:8080/signup`, retrieve the development code from Mailpit at `http://localhost:8025` and sign in at `http://localhost:3500`. The API listens on port 9500. Run `make test-integration` separately for database integration tests.

## On the stack

For an existing Core installation, register [the product manifest](deploy/resana/product.yaml) and configure both `vaght-web` and `vaght-api` using the [external Core instructions](docs/external-core.md). The manifest declares clients, scopes, tools, events, plans and quotas. [Scope tests](apps/api/tests/unit/test_core_scopes.py) compare the requested scopes with Core’s route table.

The optional `uv run python scripts/live_check.py` exercise requires a private test account and isolated calendars.

`scripts/live_check.py` signs Negar in through Core, makes her page and event type, connects her Resana
calendar, books as a guest from Berlin, replays the booking with the same `Idempotency-Key`, loses a race
for the same slot (409 with alternatives), calls `vaght.find_availability` and `vaght.create_booking`
through Core's MCP gateway (the second waits for approval, a person approves it in Core, the repeated call
books it) and reads `vaght.booking.created` from Redpanda. See the ADR "runs on Resana Core v2".

## Tests

Unit (domain, slot engine, time zones, platform client), integration against PostgreSQL 18, contract tests
of the OpenAPI, Vitest for the web, Playwright e2e and axe checks for the main flows. `make test` runs
them; `docs/status.md` has the counts and coverage of the last run.

## Security

OIDC through Core (PKCE, `vaght_`-prefixed httpOnly cookies, same-origin return paths only); RLS on
`tenant_id` with `FORCE` for a non-superuser role; guest manage and candidate tokens are 128-bit and stored
as hashes; rate limits keyed by IP and device cookie (mobile networks put thousands behind one IP);
proof-of-work instead of a third-party captcha; `frame-ancestors 'none'` on the manage, link and
dashboard pages. Threat model: [docs/threat-model.md](docs/threat-model.md). Runbooks:
[docs/runbooks/](docs/runbooks/README.md). Decisions: [docs/adr/](docs/adr/README.md).

## License

Proprietary, © 2026 Resana AI. See [LICENSE](LICENSE).

### Guest times and team leave

The guest selects a calendar and time zone before moving a booking. The review shows both local
dates. Use the downloaded iCalendar file for the UTC start and end. Existing integrations can
still omit `time_zone`, `calendar` and `locale` from a reschedule to preserve guest preferences.
If a hold expires, the form keeps the guest's answers and offers up to three available starts.
Retry the same submission with the same idempotency key. Choose a fresh key for a different start.

In **Team → Pools**, pause an interviewer until their return and open the review next to their
name. The review lists future meetings starting before that return in the interviewer's time
zone. A personal appointment shows a busy interval, with no guest, title, booking link or action.
For an eligible team interview, choose a free substitute and confirm. The booking keeps its ID.
Refresh after a conflict. Previously issued external calendar copies and host-bound video rooms
require a separate invitation review.

- `GET /v1/pools/{pool_id}/members/{host_id}/coverage` requires team management and booking read
  permissions. Follow `next_cursor` as the next request's `cursor`.
- `POST /v1/bookings/{booking_id}/reassign` also requires booking write permission. For a leave
  review, send `from_host_id`, `to_host_id`, `coverage_pool_id` and the row's `version` as
  `expected_version`. A stale version, changed team or cancelled pause causes a conflict.

### Checking a calendar before an interview

Choose **Calendars → Test connection** to check the current grant and read availability. Vaght
keeps the last successful time in the host's time zone. A successful check verifies the read.
Meet additionally requires permission to write events and selection as the booking calendar.
The check never creates a test event or sends an invitation.

- After a temporary failure, test the connection again. Previously cached busy times remain
  subject to your stale-calendar policy. An older successful check does not override a failure.
- After access ends, choose **Reconnect Google Calendar** and approve through Resana. To use
  a meeting link you already have, open the event type and select the Teams or Zoom shortcut
  next to Google Meet. Enter the meeting link, review the event type and save. The shortcuts
  respect the organization's meeting policy. Changing an event type does not move past bookings.
- For integrations, read `check_result` on calendar rows and
  `POST /v1/calendars/{link_id}/resync`. Values are `passed`, `failed`, `untested`, `consent` or
  `reconnect`. A temporary failure can leave a grant active. Check both values. If the latest
  Google authorization was lost, `GET /v1/calendars` may also return `google_reconnect` with
  the calendar label and last successful sync time. Revoked grants are omitted from `items`.
