# First session with Vaght

Schedule interviews across calendars, time zones and hiring teams. [Open the interactive guide](explore.html) from a checkout in your browser, or follow the workflow below against a private development environment.

## Install the locked dependencies

Run these commands in the repository root. Use Python 3.14 with `uv`, Node.js 24 and pnpm 12.14.0, GNU Make and Docker Compose with Watch support. Use a clean environment, synthetic people and private development storage. Keep live delivery destinations and provider credentials out of the demo.

```sh
make install
```

[The install target](../Makefile) resolves this repository's Python workspace with `uv sync --locked --all-packages` and its JavaScript workspace with `pnpm install --frozen-lockfile`. The [Python manifest](../pyproject.toml) and [Node manifest](../package.json) specify the toolchain. Reserve the ports below or run just one product stack at a time.

## Start the booking service

```sh
make dev
```

The Makefile creates `.env.dev` from the example if needed and combines [Vaght](../compose.yaml) and [Core](../compose.core.yaml). This path includes the identity service and mail capture. It also starts the calendar worker, scheduler, event relay and consumer.

| Address                        | Purpose                            |
| ------------------------------ | ---------------------------------- |
| `http://localhost:8080/signup` | Register a synthetic host in Core  |
| `http://localhost:8025`        | Read the captured development code |
| `http://localhost:3500`        | Host dashboard and guest pages     |
| `http://localhost:9500/readyz` | API readiness                      |

## Trace one interview

```mermaid
sequenceDiagram
    participant H as Host
    participant W as Booking page
    participant A as Vaght API
    participant D as PostgreSQL
    participant S as Calendar sync
    participant C as Core
    H->>A: Define availability and interview duration
    W->>A: Request available times in the guest zone
    A->>D: Read coverage and existing blocks
    A-->>W: Show eligible times
    W->>A: Confirm one time
    A->>D: Reserve host blocks atomically
    D-->>A: Booking or conflict
    A-->>W: Receipt or available alternatives
    opt Calendar connected
        S->>C: Synchronize authorized calendar changes
    end
```

1. Register a synthetic host in Core, create a workspace and add Vaght to it. Open Vaght, sign in to that workspace and finish setting up the host’s booking page.
2. In Availability, choose Asia/Tehran and enter working hours. Leave closed days blank. In Event types, create a 30-minute interview with a clear title and a location. Set its status to Active and allow enough booking notice. For the first run, choose Email as the required contact and leave phone verification and host approval off.
3. Open the event’s public link in a private window. Choose Europe/Berlin. Check the day and time in the guest zone before selecting a slot. Switching between Jalali and Gregorian dates should preserve the same instant.
4. Enter a synthetic guest name and an address such as `guest@example.test`. Confirm the booking and compare the host and guest views. If someone else claimed the slot, pick one of the available alternatives.
5. Open the guest’s management link on the confirmation page. Use that link to reschedule or cancel before the event’s deadline. A guest can move a booking up to three times. With email enabled in the private environment, check the confirmation in Mailpit. Check reminders separately when they are due. If you connected a calendar for event writes, check the write status separately from the booking.

## Check calendar access

Ask the assistant for upcoming interviews. `vaght.list_bookings` reads the current host's schedule. A booking, move or cancellation requires separate confirmation. Start calendar access with the permissions needed for busy times. Only request calendar writes when event creation is required.

The built-in schedule works without a third-party calendar. The [provider guide](external-core.md#calendar-and-meeting-providers) describes Google Calendar, Google Meet and meeting options including Jitsi, Teams and Zoom. Provider authorization, synchronization and a generated meeting URL are separate checks. For a conflicting reservation, see [booking integrity](runbooks/booking-integrity.md).

## Verify and stop

In a second terminal, check the API readiness endpoint and open the product reference. The first request checks service readiness. The second checks the public documentation route.

```sh
curl -fsS http://localhost:9500/readyz
curl -fsS http://localhost:3500/reference/index.html -o /dev/null
```

Stop the foreground Watch session with Ctrl+C. To stop any remaining Compose services while retaining data, use `docker compose -f compose.yaml -f compose.core.yaml stop`. The Makefile's `make down` removes development volumes. Keep that reset separate from a normal stop.

## Connect to Resana

For a separately managed instance, follow [external Core](external-core.md). Register [the product manifest](../deploy/resana/product.yaml), set the service origins, provision the declared client and check the user's organization and scopes. Use [the configuration table](configuration.md) for environment variables. [Assistant actions](agent-actions.md) maps tools to HTTP operations and approval rules. Browse the [OpenAPI contract](../contracts/openapi/openapi.json) for request and response shapes.

For booking contention, read the [database exclusion rule](adr/0004-exclusion-constraint-for-double-booking.md) and [slot engine](adr/0005-a-pure-slot-engine-in-wall-clock-time.md). [Runbooks](runbooks/README.md) cover recovery and service health.
