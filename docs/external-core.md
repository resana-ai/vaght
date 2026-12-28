# Vaght with external Core

Use `compose.external.yaml` by itself in Coolify or Docker Compose 2.24+. It starts the product, migration job and workers on an existing network. It includes no database, broker, identity server, provider keys or demo data.

1. Attach Core, the reverse proxy and product services to the same private network, named `resana-production`. For a separate deployment, pass a second Compose file overriding `networks.products.name`. Set `CORE_INTERNAL_URL` to Core's reachable origin and `CORE_PUBLIC_URL` to its public issuer. Omit trailing slashes.
2. Load `deploy/resana/product.yaml` into Core. Set `VAGHT_API_URL=http://vaght-api:8000` and the matching public `VAGHT_WEB_URL` in Core. Provision the `vaght-api` client secret. AI requests go through Core.
3. Provide a PostgreSQL migration role and a restricted runtime role with table and sequence grants, no superuser or RLS bypass. Use `postgresql+asyncpg://` DSNs, a dedicated Valkey database and the Core Kafka bootstrap address. Generate independent high-entropy secrets of at least 32 bytes each.
4. Route the web origin to `vaght-web:3000`. Restrict API traffic to the internal network except for explicitly required public routes. Block public access to internal service endpoints. Verify `/readyz`, sign-in and an authenticated product action before enabling traffic.

For Sohbat rooms, see [the cross-product contract](integration-requests.md). Configure calendar OAuth credentials only for providers connected by the operator. Public holidays require an ops submission and a second reviewer to publish the year. Never auto-publish the reference data.

## Required settings

`.env.example` lists every setting. In production the API and the webs do not start with a value from the development files, and the webs also need an https address. Before a release, read [backup, restore and rollback](runbooks/backup-restore-rollback.md).

Set these as deployment environment variables through a secret manager. Optional product flags can be provided via `VAGHT_EXTRA_ENV_FILE` to the API and every worker. Keep secrets outside the build context. See [configuration](configuration.md) for formats.

- `CORE_INTERNAL_URL`
- `CORE_PUBLIC_URL`
- `KAFKA_BOOTSTRAP`
- `VAGHT_DATABASE_URL`
- `VAGHT_MIGRATION_DATABASE_URL`
- `VAGHT_PLATFORM_CLIENT_SECRET`
- `VAGHT_REDIS_URL`
- `VAGHT_SECRET_KEY`
- `VAGHT_WEB_SESSION_SECRET`
- `VAGHT_WEB_URL`

Database connections: the API opens at most `replicas x VAGHT_WEB_WORKERS x (VAGHT_DB_POOL_SIZE + VAGHT_DB_MAX_OVERFLOW)` (15 for one replica with the defaults), and each background service at most 10. Keep the sum over all products that share a PostgreSQL server below its `max_connections`, with room for migrations and backups. Prefer more replicas to more `VAGHT_WEB_WORKERS`: the metrics of `/metrics` belong to one process.

Validate the resolved file with `docker compose -f compose.external.yaml config --quiet`. Never print the fully interpolated configuration in logs.

## Replaying the booking handoff

[The live integration check](../tests/cross_product/booking.py) uses the Core integration harness, two separate product API servers, and Vaght's sync worker. It exercises both immediate room creation and recovery after publishing a missing interview kit. It also checks rejection of overlapping slots, a successful move, the candidate's consent and invalidation after cancellation.

Run in a disposable OpenSandbox with full development installs of Core, Vaght and Sohbat in sibling directories. The current Core test harness uses Kadr's web client for initial sign-up and installs all registered product manifests. Production Vaght and Sohbat use their own clients. Provide Mailpit on the harness's default ports 1025 and 8025.

- Export `CORE_TEST_POSTGRES`, `VAGHT_TEST_POSTGRES` and `SOHBAT_TEST_POSTGRES` as separate fresh PostgreSQL URLs with the `postgresql+asyncpg` scheme. Use database names containing `test`. These test credentials need migration and inspection privileges.
- Export `CORE_TEST_REDIS`, `VAGHT_TEST_REDIS` and `SOHBAT_TEST_REDIS` as separate Valkey URLs.
- From a clean, disposable Core checkout, run the following. The test writes only to sandbox databases and Mailpit. It keeps broker consumers, real messages and media services outside the check.

```sh
export VAGHT_TEST_ROOT="$(cd ../vaght-temp && pwd)"
export SOHBAT_TEST_ROOT="$(cd ../sohbat-temp && pwd)"
cp "$VAGHT_TEST_ROOT/tests/cross_product/booking.py" tests/integration/test_shared_smoke.py
.venv/bin/pytest -qs tests/integration/test_shared_smoke.py
```

## Review workflows in Copilot

Hosts can review their appointments on `/app`. No guest details, booking IDs or private meeting links are transferred.

External Compose sets `RESANA_COPILOT_URL` to the public Core URL followed by `/copilot`. Leave it unset for independent deployments. The workflow selector stays hidden without a configured endpoint and an active organization matching the session. Core rechecks membership and product permissions.

Choose `vaght_calendar` for this product or `interview_kit` to review hosted Vaght appointments, open Sohbat interviews and active Tavan assessments in order. The optional `pipeline_insights` view covers 7, 30 or 90 days and requires Core model access for a summary. Opening the link prepares a review in a new tab. The user starts the workflow in Core.

## Calendar and meeting providers

Use the current Core product manifest, run the Vaght migration job to revision `0003` and keep `vaght-sync` running. The Resana calendar and private ICS subscription need no third-party account. Keep the Next server's production `HOSTNAME=0.0.0.0` so locale rewrites remain internal behind the proxy. Keep the server on the application's private network. For calendar subscriptions, route only `GET /api/v1/feeds/<secret>.ics` on the public origin to `GET /v1/feeds/<secret>.ics` on `vaght-api`. Redact feed and guest-management paths from access logs.

### Google Calendar and Google Meet

1. Configure the Google Calendar OAuth client on Core with `CORE_GOOGLE_CALENDAR_CLIENT_ID` and `CORE_GOOGLE_CALENDAR_CLIENT_SECRET`. Register the exact HTTPS callback `<CORE_PUBLIC_URL>/calendar/google/callback`. Use matching public origins in the Core product registry and Vaght. Keep OAuth credentials on Core only.
2. Set `VAGHT_GOOGLE_CALENDAR=true` for Vaght's API and workers in HTTP mode. Sign in again to receive the `vaght-web` grant `core.connections:write`. A service token cannot authorize a personal connection.
3. Choose Google Calendar on the host's calendars page. The default permission is primary-calendar free/busy. Select event writes to add `calendar.events.owned` and choose this calendar as the write target. After consent, Vaght verifies the owner and grant, then refreshes availability before switching the active target.
4. Select Google Meet as a meeting location. The worker creates a conference after confirmation and updates the private guest and host views. An unavailable provider keeps the booking and schedules retries for up to 24 hours. A missing or invalid conference URL stays hidden. Removing the booking queues deletion of its owned event. After a timeout with no event ID, Core resolves the original creation request and verifies event ownership before deletion. Google invitations remain disabled. The event description links to the signed-in host view.
5. Disconnecting removes the personal link and its cached busy intervals. Remove unwanted Google events before disconnecting. A disconnected account cannot complete a pending removal. Disconnecting from one workspace leaves other grants intact.

### Jitsi, Teams and Zoom

Set `VAGHT_JITSI_BASE_URL` to an operator-approved HTTPS Jitsi installation such as `https://video.example.org/interviews`. Leave the variable empty to disable Jitsi. No host-provided URL is accepted for this option. The service generates a fresh random room on confirmation and rotates it on a move. A cancellation removes access through Vaght. The Jitsi server controls moderation, authentication and the lifetime of any room already known to a participant.

Teams and Zoom support host-provided HTTPS meeting links. Supported paths include Zoom `/j/<meeting-id>` on `zoom.us` or its subdomains, Teams `/meet/<id>` on `teams.live.com` or `teams.microsoft.com`, and Microsoft Teams `/l/meetup-join/<meeting>/0`. The host manages access and rotation on those services. These links can be reused across bookings of the same event type. Use Jitsi, Google Meet or managed Zoom for a unique meeting per booking.

Existing workspace location restrictions are preserved. An administrator can enable Jitsi and Zoom in organization settings. Clients check `GET /v1/me` for `allowed_locations` and provider readiness. A guest chooses one location. Selecting Jitsi on an event offering both Jitsi and Meet writes the Jitsi URL to the connected calendar without requesting another conference. The private subscription feed omits join links. Use the current confirmed booking to recover a private join link after an idempotent retry.

### Managed Zoom

The separate `zoom_managed` location provisions a new meeting for each confirmed personal booking. Deploy Core with migration `0022`, configure `CORE_ZOOM_ACCOUNTS` in Core for the organization and map each authorized Resana user ID to a Zoom host ID. Store the account secret in Core only. Enable `VAGHT_ZOOM_MANAGED_ENABLED=true` on the API and sync worker. Existing explicit organization location policies must allow `zoom_managed`. The feature defaults off and is unavailable for team events.

1. Check `GET /v1/me` after onboarding. The active host must have `providers.zoom_managed` and a matching allowed location.
2. Set `locations` to `[{"kind":"zoom_managed"}]` on a personal event type. Omit the URL. Vaght checks enrollment when the host selects the option and when a guest books.
3. Once confirmed, the worker uses the stable booking identifier, host ID and start and end instants. Guest details and management links stay in Vaght. The booking carries `calendar_write: pending` during provisioning. Refresh the authenticated booking or guest management route for the participant URL. Calendar copies wait until the room exists.
4. Moving a booking requests a new meeting. The old URL immediately disappears from Vaght and the worker requests deletion. On a timeout the same request ID lets Core reconcile an earlier creation. Keep the Core account and host mapping configured until pending removals finish. A deployment flag change still allows cleanup. The worker retries provider outages for up to 24 hours. Inspect failed calendar writes and confirm cancellation with the provider if the retry window expires.

### Cross-product checks in OpenSandbox

Use disposable PostgreSQL and Redis databases as described above, a clean Core checkout, Mailpit, and a Vaght API development install. Use new databases for each run. The Core and Vaght test database names must contain `test`. Set `VAGHT_WEB_URL=https://vaght.example.test` for these synthetic checks. The invitation case also needs Node 24 and a Vaght Next standalone build with static assets. Set `VAGHT_TEST_NEXT_SERVER` to the absolute path to its `apps/web/server.js`. The script binds an isolated port in the sandbox and uses loopback HTTP.

```sh
export VAGHT_TEST_ROOT="$(cd ../vaght-temp && pwd)"
export VAGHT_WEB_URL=https://vaght.example.test
cp "$VAGHT_TEST_ROOT/tests/cross_product/booking.py" tests/integration/shared_product.py
cp "$VAGHT_TEST_ROOT/tests/cross_product/google_meet.py" tests/integration/test_vaght_meet.py
cp "$VAGHT_TEST_ROOT/tests/cross_product/managed_zoom.py" tests/integration/test_vaght_zoom.py
cp "$VAGHT_TEST_ROOT/tests/cross_product/invitation.py" tests/integration/test_vaght_invite.py
.venv/bin/pytest -qs tests/integration/test_vaght_meet.py tests/integration/test_vaght_zoom.py tests/integration/test_vaght_invite.py
```

The Zoom test checks host enrollment, creation, rescheduling, participant visibility and deletion with an isolated Zoom HTTPS peer. The Google test uses the real Core consent, credential vault, connector and Vaght worker. Only the outbound Google HTTPS peer is simulated. The invitation test creates a vacancy and application, shares a Vaght scheduling link through Core, then books through the Next guest endpoint. It verifies the same Jitsi URL on both sides, rotates the room on reschedule, rejects repeat booking and removes the join action on cancellation. It makes no media call. Verify provider accounts, DNS, browser permissions and audio/video separately against the intended deployment.

## Core federation across the five Shared APIs

[The shared MCP check](../tests/cross_product/shared_mcp.py) boots one API at a time alongside Core, checks discovery and a product-specific read with a signed delegation, then checks rejection when the workspace header conflicts. On a fresh Shafaf database the expected outcome is privacy suppression for a valid role with no reportable salaries.

Use the isolated integration setup above, including a fresh PostgreSQL database, dedicated Redis and a synced Python environment for each service. Set `<PRODUCT>_TEST_ROOT`, `<PRODUCT>_TEST_POSTGRES` and `<PRODUCT>_TEST_REDIS` for each upper-case product name. Reserve port 8000 and map the five aliases `vaght-api`, `sohbat-api`, `tavan-api`, `tik-api` and `shafaf-api` to IPv4 loopback in the isolated sandbox only. Add them to `NO_PROXY` alongside localhost and 127.0.0.1.

```sh
cp "$VAGHT_TEST_ROOT/tests/cross_product/booking.py" tests/integration/shared_product.py
cp "$VAGHT_TEST_ROOT/tests/cross_product/shared_mcp.py" tests/integration/test_shared_mcp.py
.venv/bin/pytest -qs tests/integration/test_shared_mcp.py
```

The hostnames match the private Compose services. The test verifies internal MCP access and permissions without a model, external provider or public DNS.
