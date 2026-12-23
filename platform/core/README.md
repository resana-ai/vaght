# Resana Core

Resana Core is the one platform behind every Resana hire product: **fori**, **ahanroba**, **kadr**,
**moaref**, **pazira** and **niroo**. It provides:

- identity: the only OAuth 2.1 / OpenID Connect server, plus upstream sign-in with Google,
  Microsoft, GitHub, LinkedIn or any OpenID provider;
- organizations, billing and entitlements, consent, and communications (mail, SMS, messengers,
  inbound mail);
- files and documents, the job marketplace, outreach, the talent network, webhooks and audit;
- the AI layer.

Products reach Core through one contract: **OIDC**, the **Platform API** under `/platform/v1` and
**`core.*` CloudEvents** on Kafka. Each product carries the same Core unchanged at `platform/core`
(see [Vendoring](#vendoring-into-a-product)). Products use it in dev, compose and e2e, and point at
the managed Core in production.

- [Contract](docs/contract.md): who may call each endpoint, which product uses it, and the event list.
- [Design brief](docs/design/core-v2.md): why Core v2 exists, the runtime roles and the AI layer.
- OpenAPI on a running Core: `/openapi.json` and `/docs`.

## Architecture

```mermaid
flowchart LR
  subgraph products["Hire products"]
    fori & ahanroba & kadr & moaref & pazira & niroo
  end
  people(["People and agents"])
  idp(["Google · Microsoft · GitHub · LinkedIn · any OIDC"])

  subgraph core["Resana Core (one image)"]
    api["api<br/>OIDC · /platform/v1 · web pages · /mcp"]
    worker["worker<br/>outbox relay · mail/SMS/webhook delivery<br/>file scans · inbound SMTP · event handlers"]
    scheduler["scheduler (one leader)<br/>outreach steps · expiries · cleanup<br/>backlog gauges · AI catalog · approval expiry<br/>account erasure"]
    agents["agents<br/>Core-executed agent runs"]
    migrate["migrate (Job)"]
  end

  pg[("Postgres<br/>schema platform + outbox")]
  kafka[("Kafka / Redpanda<br/>core.* · product topics · core.dlq")]
  valkey[("Valkey<br/>rate limits · caches")]
  s3[("S3 / MinIO<br/>files")]
  smtp(["SMTP · Mailpit in dev"])
  sms(["Kavenegar · SMS.ir · SMTP gateway"])
  clamd(["ClamAV"])
  hooks(["Org webhook endpoints"])
  models(["OpenRouter models"])

  people -- "sign in, consent, account pages" --> api
  products -- "OIDC code flow · client_credentials<br/>Platform API · token exchange" --> api
  api -- "upstream sign-in" --> idp
  api --> pg & valkey & s3
  api -- "MCP, delegated tokens" --> products
  migrate --> pg
  worker --> pg
  worker -- "CloudEvents" --> kafka
  kafka -- "product events" --> worker
  kafka -- "core.* events" --> products
  worker --> smtp & sms & clamd & hooks & s3
  scheduler --> pg
  agents --> pg
  agents -- "MCP tools, delegated tokens" --> products
  api & scheduler & agents -. "AI layer" .-> models
```

| Role | Command | Does | Scales |
|---|---|---|---|
| `api` | `resana-core serve --port 8080` | OAuth/OIDC, Platform API, Core's own pages, `/mcp` | CPU and requests (HPA) |
| `worker` | `resana-core worker --port 8019` | Outbox relay to Kafka, message and webhook delivery, malware scans, inbound SMTP on `:2525`, consumer of product events (group `resana-core`) | Backlog and Kafka lag (KEDA) |
| `scheduler` | `resana-core scheduler --port 8020` | Outreach steps, contact-request expiry, cleanup, `core_backlog{queue}` gauges, AI catalog refresh, expiry of overdue approvals, account erasure when a deletion request's grace window ends. One replica leads through a Postgres advisory lock; the others stand by. | 2 replicas (leader and standby) |
| `agents` | `resana-core agents --port 8029 [--concurrency N]` | Drives Core-executed agent runs. Each run is claimed with `FOR UPDATE SKIP LOCKED` and held under a lease, so replicas run side by side. | Runnable runs, `core_backlog{queue="agent_runs"}` (KEDA) |
| `migrate` | `resana-core migrate` | Alembic upgrade to head | Once per release |

`resana-core make-staff <email>` makes an account Resana staff. `resana-core rotate-keys
[--grace-minutes 60]` rotates the token signing key. The old key stays published until its tokens
expire. `resana-core backfill closed-org-jobs` closes the published and paused
marketplace jobs of organizations closed before closing an org also closed its jobs
(`core.job.closed`, reason `org_closed`), and `resana-core backfill uninstalled-product-jobs`
those of products uninstalled before uninstalling also closed their jobs (reason
`product_uninstalled`); a second run does nothing. Each role serves `/livez`, `/readyz` and `/metrics` on its port. For local work,
`CORE_WORKERS_EMBEDDED=true` runs the worker and the scheduler inside the API process, and
`CORE_AGENTS_EMBEDDED=true` runs an agent worker there.

## Quick start

**Everything in containers.** You need Docker with Compose v2.20 or newer:

```bash
make up          # Postgres, Redpanda, Valkey, Mailpit, MinIO and Core's four roles; key kept in var/
open http://localhost:8080/signup        # sign up; the code arrives in Mailpit, http://localhost:8025
docker compose -p resana-core exec core resana-core make-staff you@example.com
make down        # stop and delete the volumes
```

Behind a TLS-intercepting proxy, also pass `MIRROR=mirror.gcr.io CA_BUNDLE=/path/ca.pem` (trusted
while building) and `CORE_CA_FILE=/path/ca.pem` with `-f compose.ca.yaml` (trusted at runtime).
`make smoke` builds the image, starts the whole stack on free ports and checks every role. It then
signs someone up through the worker's mail, reads `core.org.created` from Redpanda and round-trips a
file through MinIO. A product process in a `python` container on the stack's network then downloads
a file through a `for=service` link on `http://core:8080`. Finally it removes the stack.

**On the host** (Python 3.14, [uv](https://docs.astral.sh/uv/)), with the services from compose:

```bash
make install
docker compose -p resana-core up -d postgres redpanda valkey mailpit minio
export CORE_SECRET_KEY=$(openssl rand -hex 32) CORE_SMTP_HOST=localhost CORE_SMTP_PORT=1025 \
       CORE_SMTP_STARTTLS=false CORE_KAFKA_BOOTSTRAP=localhost:19092 CORE_REDIS_URL=redis://localhost:6379/0
make migrate && make serve        # and, in other shells, make worker / scheduler / agents
```

**Checks.** `make check` runs ruff, strict mypy and the whole test suite in one pytest run. The
integration tests start real Postgres, Valkey, Mailpit and Dex containers through testcontainers.
Nothing is mocked: people sign up through the real forms and read their codes from Mailpit, and
products get tokens from Core's own token endpoint.

## Product manifests

Core learns about a product from its manifest, a YAML file that Core reads at start-up. Core reads
every file in `CORE_PRODUCT_MANIFESTS`; the image carries the six hire products from
`deploy/products/`. A product's own repository is authoritative for its manifest
(`deploy/resana/product.yaml`); the copies here are for development and tests, and
`uv run python scripts/sync_manifests.py [--check] ../moaref@REV ../fori` copies them byte for byte
or reports drift (Moaref and Fori are synced; the other four are still Core's own copies). A product can also send its own with `PUT
/platform/v1/products/{id}` and a service token. `${VAR:-default}` is expanded from the environment, so URLs change per
deployment without editing the file. Registering a manifest emits `core.product.registered`. The
manifest is the single source of truth for:

- the product launcher and the OIDC clients;
- the scopes, and the events the product may publish (and their Kafka topics);
- the MCP gateway's routing and tool classes;
- plans and limits, notification and document templates, and the product roles;
- the bot hook (`messenger.hook_url`) that receives the updates of Telegram and Bale bots the
  product connects. Core takes them by webhook (`setWebhook` with a `secret_token`, at
  `/webhooks/messengers/{connection_id}` under `CORE_PUBLIC_URL`) or by polling `getUpdates`. It stores each
  `update_id` once and posts it to the hook, signed with a Core JWT for the product, with
  retries and dead letters (docs/contract.md, Bot updates). A bot connected with `kind:
  messenger_bot` converses: the product replies through Core to the chats that wrote to it, with
  inline and one-time keyboards, and answers button presses (docs/contract.md, Conversations).
  `setWebhook`, `getUpdates` and a bot accepting replies need a real bot token and are not
  verified by the test suite.

Replace the English placeholders in each `fa` field with the approved Persian translation before registration.

```yaml
id: kadr                                   # namespace for scopes, events and MCP tools
name: { en: Kadr, fa: 'Persian product name' }
public_url: ${KADR_WEB_URL:-http://localhost:3000}
api_url: ${KADR_API_URL:-http://kadr-api:8000}
mcp: { url: "${KADR_API_URL:-http://kadr-api:8000}/mcp", audience: kadr }
oidc_clients:
  - { client_id: kadr-web, type: public, redirect_uris: ["${KADR_WEB_URL:-http://localhost:3000}/api/auth/callback"],
      scopes: [openid, profile, email, offline_access, "kadr.*", core.me:read, core.orgs:write] }
  - { client_id: kadr-api, grant_types: [client_credentials], scopes: [platform, "kadr.*", core.jobs:write] }
roles: [owner, admin, kadr_recruiter, viewer]
scopes: [{ name: kadr.jobs:read, agent: true, description: { en: See jobs, fa: 'Persian permission label' } }]
events: { publishes: [kadr.job.published, kadr.candidate.hired], consumes: ["core.*"], public_data: [kadr.job.published] }
tools: { list_jobs: read, move_application: write, send_offer: outward }
plans: [{ id: free, limits: { jobs: 3 } }, { id: pro, limits: { jobs: -1 } }]
notifications: { interview_booked: { title: { en: Interview booked, fa: 'Persian notification title' } } }
```

| Field | Meaning |
|---|---|
| `id`, `name`, `summary`, `public_url`, `api_url` | Identity and launcher entry. `api_url` is the in-cluster base URL. |
| `mcp` | `url` of the product's streamable-HTTP MCP endpoint and the `audience` of the delegated tokens Core mints for it. |
| `oidc_clients` | `client_id`, `type` (`public`, `confidential`), `grant_types`, `redirect_uris`, `post_logout_redirect_uris`, `scopes` (product scopes with wildcards; Core's `core.*` scopes by name, which become the client's default scopes, see Scopes in `docs/contract.md`), `audience`, `first_party` (skips the consent screen), `actor` (`service`, `agent`). A confidential client's secret comes from `secret_env` or else `CORE_CLIENT_SECRET_<CLIENT_ID>` (upper case, `-` → `_`). In dev, test and e2e it falls back to `dev_secret` or `<client_id>-dev-secret`. |
| `scopes`, `agent_scopes` | The product's scopes, with `en`/`fa` descriptions for the consent screen. `agent: true` lets agents ask for a scope; `staff_only` limits a scope to Resana staff; `accepts_from: [<product>]` lets that product's service clients get the scope in a short token for this product's API, if the client also lists it in its own `scopes` (Kadr's `kadr.transfers:write` from Fori, Fori's `fori.hires:read` from Moaref). |
| `roles` | Product roles that org members can hold. |
| `events` | `publishes` (which `<product>.<noun>.<verb>` events the product may emit), `consumes` (the topics Core's worker subscribes to), `public_data` (events whose data may leave the org). `webhook_events` narrows the events that orgs can subscribe webhooks to. |
| `tools`, `agents` | MCP tool classes (`read`, `write`, `outward`, `critical`), which decide approvals, and product-owned agent definitions. |
| `plans`, `limits`, `unlimited_limit` | Entitlements behind `/entitlements` and usage checks. `-1` (or `unlimited_limit`) means unlimited. |
| `notifications`, `documents` | Localized notification templates (`kind`, `title`, `body`, `link`; they read the call's `data`, `org_name`, and the `date` and `datetime` filters, Jalali in Persian, see Notification templates in `docs/contract.md`) and HTML document templates for `/documents/render`. |
| `status_map`, `handoff_url`, `dsr` | Marketplace status mapping, the import URL for hand-offs, and whether the product answers data-subject requests. |

## Vendoring into a product

```bash
python scripts/vendor.py ../fori                       # export HEAD into ../fori/platform/core
python scripts/vendor.py --dest ../fori/platform/core --ref v2.0.0
python platform/core/scripts/vendor.py --check         # in the product's CI: fails on any drift
python platform/core/scripts/vendor.py --check --core ../resana-core   # lists + added, - removed, ~ changed
```

The copy is exported from a Core commit, never from a working tree. `VENDOR.json` records the
package, version, commit, source and a SHA-256 hash over every file's path and bytes, using the same
scheme as `@resana/ui`'s `vendor-hash.mjs`. Virtualenvs and caches are left out of the hash and kept
when you re-vendor. Change Core here, then re-vendor; never edit `platform/core` in place. A product's
compose file includes `platform/core/deploy/compose/core.yaml` to run Core next to it.

## Configuration

Every setting is an environment variable with the `CORE_` prefix (or a line in `.env`). Nested values
use JSON or `__` (`CORE_LOGIN_PROVIDERS__DEX__ISSUER`). Outside `dev` and `test`, Core refuses to
start without a secret key of at least 32 characters, `CORE_SECURE_COOKIES=true` and an SMTP host.
The full list, with defaults, is `src/resana_core/settings.py`. The AI layer's settings are in
`src/resana_core/ai/config.py`.

| Area | Variables (default) |
|---|---|
| Runtime | `CORE_ENV` (`dev`; `test`, `e2e`, `staging`, `production`), `CORE_PUBLIC_URL` and `CORE_ISSUER` (`http://localhost:8080`), `CORE_INTERNAL_URL` (Core's origin for product servers in the cluster or compose network, for file links asked with `for=service`; defaults to `CORE_PUBLIC_URL`, compose sets `http://core:8080`), `CORE_LOG_LEVEL` (`INFO`), `CORE_LOG_JSON` (`true`), `CORE_OTEL_ENDPOINT`, `CORE_CORS_ORIGINS`, `CORE_WORKERS_EMBEDDED` (`false`), `CORE_DEFAULT_LOCALE` (`fa`), `CORE_TIME_ZONE` (`Asia/Tehran`), `CORE_BRAND_NAME_EN`/`_FA`, `CORE_SUPPORT_EMAIL` |
| Secrets | `CORE_SECRET_KEY` (required, 32+ characters: seals cookies, signs links, keys contact hashes and encrypts the stored signing keys), `CORE_CLIENT_SECRET_<CLIENT>` (manifest clients) |
| Database | `CORE_DATABASE_URL` (`postgresql+asyncpg://core:core@localhost:5432/core`; may point at PgBouncer), `CORE_DATABASE_DIRECT_URL` (Postgres itself, for migrations, LISTEN/NOTIFY and the scheduler lock; defaults to the former), `CORE_DB_POOL_SIZE` (10), `CORE_DB_MAX_OVERFLOW` (10), `CORE_MIGRATIONS_ROOT` |
| Bus and cache | `CORE_KAFKA_BOOTSTRAP` (unset: an in-process bus, for tests), `CORE_REDIS_URL` (Valkey; unset: in-memory rate limits), `CORE_RATELIMIT_LOGIN_PER_MINUTE` (10) |
| Sessions and tokens | `CORE_SESSION_COOKIE` (`resana_session`), `CORE_SESSION_DAYS` (30), `CORE_SECURE_COOKIES`, `CORE_ACCESS_TOKEN_TTL` (900 s), `CORE_REFRESH_TOKEN_DAYS` (30), `CORE_SERVICE_TOKEN_TTL` (3600 s), `CORE_CROSS_PRODUCT_TOKEN_TTL` (300 s, a service token for another product's API), `CORE_LOGIN_CODE_TTL_MINUTES` (10), `CORE_OTP_TTL_MINUTES` (5), `CORE_OTP_PER_DESTINATION` (5 codes per destination and purpose) per `CORE_OTP_WINDOW_SECONDS` (900), `CORE_ALLOW_DYNAMIC_REGISTRATION` (`true`, for MCP clients), `CORE_STAFF_EMAILS`, `CORE_CLIENTS` (extra OAuth clients as JSON) |
| Products | `CORE_PRODUCT_MANIFESTS` (directory; `/app/deploy/products` in the image), `CORE_HANDOFF_HOURS` (72), `CORE_HANDOFF_URL_TEMPLATE`, `CORE_HIRE_RECORD_DAYS` (90) |
| Upstream sign-in | `CORE_GOOGLE_CLIENT_ID`/`_SECRET`, `CORE_MICROSOFT_CLIENT_ID`/`_SECRET`/`_TENANT` (`common`), `CORE_GITHUB_CLIENT_ID`/`_SECRET`, `CORE_LINKEDIN_CLIENT_ID`/`_SECRET`, `CORE_LOGIN_PROVIDERS` (JSON), `CORE_LOGIN_STATE_MINUTES` (10), `CORE_LOGIN_DISCOVERY_SECONDS` (3600) |
| Mail | `CORE_SMTP_HOST`, `CORE_SMTP_PORT` (587), `CORE_SMTP_USERNAME`, `CORE_SMTP_PASSWORD`, `CORE_SMTP_STARTTLS` (`true`), `CORE_SMTP_TLS` (`false`), `CORE_MAIL_FROM`, `CORE_INBOUND_DOMAIN` (`in.localhost`), `CORE_INBOUND_SMTP_HOST`/`_PORT` (`0.0.0.0:2525`), `CORE_INBOUND_MAX_BYTES` (15 MiB) |
| SMS and messengers | `CORE_SMS_PROVIDER` (`kavenegar`, `smsir`, `smtp`), `CORE_SMS_API_KEY`, `CORE_SMS_SENDER`, `CORE_SMS_TEMPLATE`, `CORE_SMS_SMTP_DOMAIN` (`sms.localhost`: each SMS is a mail to `<digits>@` that domain), `CORE_SMS_WEBHOOK_SECRET`, `CORE_SMS_STOP_WORDS`, `CORE_SMS_*_STATUSES`, `CORE_BOT_TOKENS` (JSON per messenger), `CORE_TELEGRAM_API_URL` (`https://api.telegram.org`; a relay's or a self-hosted Bot API server's URL) and `CORE_BALE_API_URL` (`https://tapi.bale.ai`), formerly `CORE_TELEGRAM_API_BASE` and `CORE_BALE_API_BASE` (still read), `CORE_EITAA_API_BASE`; bot updates for products: `CORE_MESSENGER_UPDATES` (`{"telegram": "webhook", "bale": "poll"}`; webhook needs an https `CORE_PUBLIC_URL`), `CORE_MESSENGER_POLL_SECONDS`, `CORE_MESSENGER_POLL_TIMEOUT_SECONDS`, `CORE_MESSENGER_POLL_CONCURRENCY`, `CORE_MESSENGER_HOOK_TOKEN_TTL`, `CORE_MESSENGER_UPDATE_RETENTION_DAYS`, `CORE_MESSENGER_PING_PER_MINUTE` (5 hook pings a minute per org and product) |
| Outreach and network | `CORE_QUIET_HOURS` (`22:00-08:00`), `CORE_SEQUENCE_DAILY_CAP` (200), `CORE_SEQUENCE_STEP_DELAY_DAYS` (3), `CORE_SEQUENCE_BATCH_SIZE` (50), `CORE_SEQUENCE_RETRY_HOURS` (12), `CORE_CONTACT_REQUEST_DAYS` (14), `CORE_CONTACT_REQUEST_MAX_CHARS` (2000), `CORE_NETWORK_SEARCH_POOL` (5000), `CORE_NETWORK_SEMANTIC_WEIGHT`/`_FLOOR`, `CORE_AUDIT_BATCH_MAX` (500), `CORE_REFERENCE_REGION` (`IR`) |
| Scheduler | `CORE_SCHEDULER_STANDBY_SECONDS` (10; also how often the leader checks its lock), `CORE_SCHEDULER_OUTREACH_SECONDS` (30), `CORE_SCHEDULER_CONTACT_REQUESTS_SECONDS` (900), `CORE_SCHEDULER_CLEANUP_SECONDS` (3600; also deletes published outbox rows older than `CORE_OUTBOX_RETENTION_DAYS`, 7), `CORE_SCHEDULER_BACKLOG_SECONDS` (30), `CORE_SCHEDULER_ERASURE_SECONDS` (300), `CORE_SCHEDULER_RETENTION_SECONDS` (3600; deletes files whose retention ended, such as data exports after 30 days, from object storage and the database) |
| Data requests | `CORE_DSR_ERASE_AFTER_HOURS` (72: an account deletion waits this long, cancellable, before the scheduler erases the account and emits `core.user.deleted`; see docs/contract.md, Account erasure) |
| Files | `CORE_STORAGE_BACKEND` (`filesystem`, `s3`), `CORE_STORAGE_PATH`, `CORE_S3_ENDPOINT`, `CORE_S3_BUCKET`, `CORE_S3_REGION`, `CORE_S3_ACCESS_KEY`, `CORE_S3_SECRET_KEY`, `CORE_S3_SERVER_SIDE_ENCRYPTION` (`AES256`; MinIO needs a KMS key for it), `CORE_MAX_UPLOAD_BYTES` (15 MiB), `CORE_UPLOAD_TYPES`, `CORE_CLAMD_HOST`/`_PORT` (3310), `CORE_REQUIRE_MALWARE_SCAN`, `CORE_OCR_COMMAND` (`tesseract`), `CORE_OCR_LANGUAGES` (`fas+eng`) |
| Webhooks | `CORE_WEBHOOK_TIMEOUT_SECONDS` (10), `CORE_WEBHOOK_MAX_AGE_HOURS` (24), `CORE_WEBHOOK_ALLOW_PRIVATE` (`false`: no private, loopback or link-local targets) |
| Payments | `CORE_ZARINPAL_MERCHANT_ID`, `CORE_ZARINPAL_SANDBOX` (`true`) |

## Platform API

All under `/platform/v1`, with a Core access token. Writes accept `Idempotency-Key`, errors are RFC
9457 problems and the org comes from `X-Resana-Org` (or `org_id`, or `tenant`). The
[contract](docs/contract.md#platform-api) lists every route with its token kind, its idempotency and
the products that call it.

| Group | Examples |
|---|---|
| Identity, people, orgs | `GET /me`, `GET /me/orgs`, `POST /me/phone`, `GET /users/{id}`, `POST /orgs`, `GET /orgs/{id}/members`, invitations, member roles |
| Authorization and consent | `POST /authz/check`, `/authz/relations`, `POST /otp`, consent `/grants`, data-subject requests (`/me/dsr`, `/dsr/{id}/result`) |
| Products and billing | `GET /capabilities`, `/entitlements`, `POST /usage`, `/plans`, `PUT /products/{id}`, checkout and payment verification |
| Notifications and messages | `POST /notifications`, `POST /messages` (mail, SMS, messengers, Resana chat), `GET /messages/{id}`, suppressions, inbound addresses |
| Files and documents | `POST /files` (ticket or multipart), signed `PUT`/`GET …/content`, `POST /files/scan`, `POST /documents/parse`, `POST /documents/render` |
| Marketplace, hires, hand-offs | jobs and applications, `PUT /hires/{ref_id}`, `POST /handoffs` |
| Outreach | `POST /sequences` with steps and enrollments, `PATCH` to pause or resume, stop or resume an enrollment |
| Talent network | `PUT /me/network-profile`, `GET /search/talent`, contact requests and decisions, `GET /profiles/{id}` |
| Integrations | calendars and messenger connections, `/webhook-subscriptions` (Fori's `/webhooks` alias) |
| Reference data and audit | holidays, labor-law packs, `POST /audit` batches |
| AI layer | `/platform/v1/ai/*`, `/match/score`, agents, approvals, policies, `/mcp`, sandboxes ([AI layer](#ai-layer)) |

## Events

Every change emits its event through a transactional outbox. The worker relays it to Kafka as a
CloudEvents 1.0 JSON message on the topic named by the type without its verb (`core.org.created` →
`core.org`), keyed by the subject. Data carries identifiers only; read the details from the API with
your own rights. Topics: `core.user`, `core.org`, `core.company`, `core.member`, `core.product`,
`core.subscription`, `core.entitlement`, `core.invoice`, `core.consent`, `core.dsr`, `core.contact`,
`core.profile`, `core.message`, `core.file`, `core.document`, `core.calendar`, `core.connection`,
`core.job`, `core.application`, `core.hire`, `core.handoff`, `core.reference`, `core.ai`,
`core.agent`, `core.approval`, `core.sequence`, plus `core.dlq` for events that could not be handled. The
[contract](docs/contract.md#events) lists each type with its data.

Products publish `<product>.<noun>.<verb>` events declared in their manifests. Core's worker consumes
the topics that manifests list. Orgs subscribe their own HTTPS endpoints with
`/webhook-subscriptions`. Each delivery is signed `Resana-Signature: t=<unix>,v1=<hex HMAC-SHA256
of "<t>." + body>` and retried with backoff.

Each event type has a contract, a JSON Schema 2020-12 for the whole CloudEvent with an example
(`src/resana_core/contracts/events/`, served at `/contracts/events/<type>.json`). Products keep
theirs in `contracts/events/` and check them in CI with the checker Core ships:
`python -m resana_core.tools.check_event_contracts contracts/events --manifest
deploy/resana/product.yaml` ([Event contracts](docs/contract.md#event-contracts)).

## Upstream sign-in

Core's sign-in and sign-up pages offer every configured provider. A product's "Sign in with Resana"
flow gets the same buttons without any change.

1. Register an OAuth app at the provider with the redirect URI
   `{CORE_PUBLIC_URL}/signin/{provider}/callback`, for example
   `https://core.resana.ai/signin/google/callback`.
2. Set the credentials. A provider appears only when both values are set:

   | Provider | Variables |
   |---|---|
   | Google | `CORE_GOOGLE_CLIENT_ID`, `CORE_GOOGLE_CLIENT_SECRET` |
   | Microsoft Entra ID | `CORE_MICROSOFT_CLIENT_ID`, `CORE_MICROSOFT_CLIENT_SECRET`, `CORE_MICROSOFT_TENANT` (`common`, or the tenant GUID); add the optional `email` and `xms_edov` claims |
   | GitHub | `CORE_GITHUB_CLIENT_ID`, `CORE_GITHUB_CLIENT_SECRET` (OAuth app) |
   | LinkedIn | `CORE_LINKEDIN_CLIENT_ID`, `CORE_LINKEDIN_CLIENT_SECRET` ("Sign In with LinkedIn using OpenID Connect") |
   | Any OpenID provider | `CORE_LOGIN_PROVIDERS='{"acme": {"label": "Acme SSO", "issuer": "https://sso.acme.example", "client_id": "…", "client_secret": "…"}}'` |

3. People can also link and unlink providers on `/account/security`.

Core runs one OpenID Connect client, driven by each provider's discovery document, with PKCE, `state`
and `nonce` kept in a sealed cookie. It verifies the id_token against the provider's keys; GitHub,
which has no OpenID sign-in, gets a small adapter instead. An account is linked by (provider, subject),
then by an e-mail address the provider has verified. An unverified Resana account with that address is
taken over: its password is dropped and its sessions are revoked. This defends against someone
registering the address first. The [contract](docs/contract.md#upstream-sign-in-google-microsoft-github-linkedin-any-openid-provider)
has the exact rules. The flow is tested end to end against a real Dex server. The four presets need
real credentials, so tests do not exercise them.

## AI layer

The AI layer is the model router and AI gateway (`resana_core/ai`), the agent runtime, approvals,
policy, ledger and memory (`resana_core/agents`), the MCP gateway (`resana_core/mcp`), sandboxes
(`resana_core/sandbox`) and the Hire Copilot page (`/copilot`). Every endpoint is in the
[contract](docs/contract.md#ai-layer-owned-by-core-ai). The [decision records](docs/adr/ai-layer/README.md)
say why it works this way.

```mermaid
flowchart LR
  subgraph clients["Callers"]
    products(["Products<br/>service tokens"])
    people(["People<br/>/copilot · product UIs"])
    mcpc(["MCP clients<br/>Claude · IDEs"])
  end

  subgraph core["Resana Core"]
    gateway["AI gateway<br/>/platform/v1/ai/* · /match/score<br/>budgets · metering · call log"]
    router["Model router<br/>catalog · routes · scoring<br/>breakers · PII masking"]
    agentsapi["Agents API<br/>/agents/* · /approvals · /policies/check"]
    policy["Policy<br/>tool class × autonomy × caps<br/>one-shot grants"]
    runtime["Agent runtime<br/>resana-core agents<br/>leased runs · steps · ledger"]
    mcp["MCP gateway<br/>/mcp · core.* tools<br/>&lt;product&gt;.* tools"]
    sandboxes["Sandboxes<br/>/sandboxes · core.run_code"]
  end

  openrouter(["OpenRouter models"])
  productmcp(["Products' /mcp"])
  docker(["Docker engine<br/>no network"])
  osb(["OpenSandbox server<br/>per-sandbox egress"])

  products --> gateway & agentsapi
  people --> agentsapi
  mcpc --> mcp
  gateway --> router --> openrouter
  agentsapi --> policy
  agentsapi -- "queue runs" --> runtime
  runtime -- "model turns" --> router
  runtime -- "tool calls" --> mcp
  mcp --> policy
  mcp -- "RFC 8693 token per product" --> productmcp
  mcp --> sandboxes
  sandboxes --> docker & osb
```

### Model router and AI gateway

A request names a route or a model. The routes are `fast`, `smart`, `reasoning`, `vision`,
`long_context` and `embed`. The router reads OpenRouter's catalog (refreshed every
`CORE_AI_CATALOG_REFRESH_HOURS` and kept in Postgres) and filters it in two passes:

- policy: free models only by default, then the allow and deny lists;
- needs: tools, a JSON schema, images and context size.

It scores the models that are left by quality prior × observed latency × price × success rate,
then tries the best few. Each model has a circuit breaker. Answers that must match a schema are
validated and corrected once. Personal data is masked before a request leaves and restored in the
answer. The gateway adds per-org × product budgets (`402` and `core.ai.budget_exceeded`),
metering to billing and the `ai_calls` log.

Products call it in their own shape (`/ai/chat/completions`, `/ai/completions`,
`/ai/embeddings`, `/ai/rerank`, `/ai/audio/transcriptions`, `/match/score`). OpenAI clients use
`/ai/openai/v1`.

### Agents, policy and approvals

```mermaid
sequenceDiagram
  autonumber
  participant P as Person (/copilot)
  participant A as Agents API
  participant W as Agent worker
  participant G as MCP gateway
  participant K as Product /mcp
  P->>A: POST /agents/runs {agent, playbook, inputs}
  A-->>W: run queued (LISTEN/NOTIFY)
  W->>W: claim with FOR UPDATE SKIP LOCKED, take the lease
  W->>G: testprod.list_jobs (read)
  G->>K: tools/call, exchanged token
  K-->>G: result
  W->>G: testprod.send_offer (outward)
  G->>G: policy: approval needed
  G-->>W: pending_approval → run awaiting_approval
  A-->>P: SSE steps · approval card with editable fields
  P->>A: POST /approvals/{id}/decision {approve, edits}
  A-->>W: run queued again (core.approval.decided)
  W->>G: testprod.send_offer with the edited payload
  G->>K: tools/call (idempotency key run:step:n)
  W->>A: run succeeded (core.agent.run_completed)
```

- **Definitions.** Agents are built in (`src/resana_core/agents/builtin`, plus
  `CORE_AGENTS_DEFINITIONS_DIR`) or come from product manifests. A definition has instructions, a
  tool allowlist (globs on `<product>.<tool>`), a route, a default autonomy and playbooks: fixed
  steps or a prompt with named inputs. `GET /agents/definitions?locale=` lists them.
- **Runs.** `POST /agents/runs` queues a Core-executed run. `resana-core agents` workers claim it,
  hold it under a lease and write each step before the next one. The run's steps are available
  as `GET …/steps` and as an SSE stream (`GET …/stream`, resumable with `Last-Event-ID`). `POST
  …/messages` continues a conversation and `POST …/cancel` stops a run. Budgets (steps, tokens,
  USD, tool calls) are checked against the rows the run actually wrote. Products whose agents run
  in their own code register runs and report status with `PATCH /agents/runs/{id}`.
- **Policy.** Every tool has a class: `read`, `write`, `outward` or `critical`. Every agent acts
  under an autonomy mode (`observe`, `suggest`, `act_with_approval`,
  `autonomous_within_limits`) with daily caps. `POST /policies/check` answers `allow`,
  `approval` or `deny`. Core's runtime asks the same question for every tool call.
- **Approvals.** An approval holds the proposed payload and the fields the decider may edit.
  Members who may decide are notified. The decision is `core.approval.decided`. It resumes a Core
  run with the edited payload, or leaves a one-shot grant for a product's next check. Approvals
  expire after `CORE_AGENTS_APPROVAL_TTL_HOURS`.
- **Ledger and memory.** Every action is written to the ledger with masked inputs and outputs, its
  class, its reason and its approval (`/agents/ledger`). Memory is per person and visible to them,
  who can delete it (`/agents/memory`). Autonomy profiles are per org or per person
  (`/agents/autonomy-profiles`).
- **Account erasure.** When an account is erased, its runs and approvals that have not ended are
  cancelled and its grants deleted. Policy, approvals, messages and workers refuse to act for a
  disabled or erased person ([ADR 0008](docs/adr/ai-layer/0008-agents-never-outlive-an-account.md)).

### MCP gateway

`/mcp` (streamable HTTP) gathers Core's tools and the tools of every product active for the
caller's org, named `<product>.<tool>`. Its callers are Resana's agents and outside MCP clients.
Outside clients find Core through `/.well-known/oauth-protected-resource`. They register with
dynamic client registration and sign the person in with the code flow and PKCE. Their token must be
for the resource `{CORE_PUBLIC_URL}/mcp`.

The gateway calls a product's own `/mcp` with a token from RFC 8693 token exchange. That token is
for that product only, names the person and the org, and carries `act = {sub: resana-core, run,
agent}`. Every call goes through policy, approvals, the ledger and a per-call idempotency key. A
product that does not answer is left out for a while, not fatal.

Core's own tools:

| Group | Tools |
|---|---|
| Identity and directory | `core.whoami`, `core.list_products` |
| Search and scoring | `core.search_jobs`, `core.search_talent`, `core.get_profile`, `core.match_score` |
| Approvals | `core.request_approval`, `core.list_approvals` |
| Agent runs | `core.start_agent_run`, `core.get_agent_run` |
| Memory | `core.remember`, `core.recall` |
| Sandboxes | `core.run_code` |

### Sandboxes

`CORE_SANDBOX_PROVIDER` is `disabled` (the default), `docker` or `opensandbox`.

- **docker:** no network, ever. A read-only root with tmpfs `/workspace` and `/tmp`, user
  `nobody`, no capabilities, seccomp, CPU, memory and pids limits, and gVisor `runsc` when the
  engine has it.
- **opensandbox:** the OpenSandbox server at `CORE_SANDBOX_DOMAIN`. Each sandbox has its own egress
  policy, deny by default. The server must run egress in `dns+nft` mode.

Callers may ask for hosts (`egress`), up to the ceiling `CORE_SANDBOX_EGRESS_ALLOW`. `core.run_code`
is `read` without egress and `outward` with it, so code that can reach the network goes through
the same gate as a mail or an offer: a person approves it unless they set
`autonomous_within_limits` and the daily outward cap has room ([ADR 0006](docs/adr/ai-layer/0006-run-code-is-classed-by-its-network.md)). Agent tokens
cannot ask the REST API for egress at all.

The API is `/platform/v1/sandboxes` (create, exec, files, stop) and the one-shot `/sandboxes/run`.
Limits are enforced per org, monthly seconds per org and product (`core:sandbox_seconds`), TTLs and
output sizes, and every action is audited. The scheduler ends expired sandboxes.

### Hire Copilot

`resana.hire_copilot` is a built-in agent that runs hiring across the products through the
gateway: open a role, publish it, source, screen with evidence, schedule, offer and hand over to
onboarding. Every outward step waits for a person under its default autonomy.

The page `/copilot` lets a person start a run of any Core agent or playbook, watch its steps
stream, and approve, edit or reject proposed actions inline. It works in English and Persian
(`?lang=fa`, right to left). The page is a first-party public OIDC client (`resana-copilot`,
code flow with PKCE) that calls the public Platform API with the person's token
([ADR 0007](docs/adr/ai-layer/0007-copilot-is-an-oidc-client.md)).

### Configuration

All settings are in `src/resana_core/ai/config.py`, with the `CORE_` prefix.

| Area | Variables (default) |
|---|---|
| Model access | `CORE_AI_OPENROUTER_API_KEY`, or else the variable that `CORE_AI_OPENROUTER_API_KEY_ENV` names (`OPENROUTER_API_KEY`), `CORE_AI_OPENROUTER_BASE_URL`, `CORE_AI_APP_URL`, `CORE_AI_APP_TITLE`, `CORE_AI_OPENROUTER_DATA_COLLECTION` (`deny`), `CORE_AI_OPENROUTER_FALLBACK_MODELS` (`false`) |
| Model choice | `CORE_AI_FREE_MODELS_ONLY` (`true`), `CORE_AI_MODEL_ALLOW`, `CORE_AI_MODEL_DENY`, `CORE_AI_MODEL_PRIORS`, `CORE_AI_ROUTE_MODELS` (pin models to a route), `CORE_AI_ROUTES`, `CORE_AI_MAX_CANDIDATES` (4), `CORE_AI_EXPLORE_RATE` (0.05), `CORE_AI_CATALOG_SEED`, `CORE_AI_CATALOG_REFRESH_HOURS` (6) |
| Calls | `CORE_AI_TIMEOUT_SECONDS` (90), `CORE_AI_CONNECT_TIMEOUT_SECONDS` (10), `CORE_AI_JSON_RETRIES` (1), `CORE_AI_CACHE_TTL_SECONDS` (86400), `CORE_AI_BREAKER_*` (failures 3, cooldown 60 s, rate-limit 60 s, unavailable 6 h, auth 1 h) |
| Budgets and tracing | `CORE_AI_DEFAULT_MONTHLY_TOKENS`, `CORE_AI_DEFAULT_MONTHLY_USD` (unset: the plan decides), `CORE_AI_TRACE_CONTENT` (`false`: spans carry no prompts or answers; when `true`, only the masked text) |
| Speech and matching | `CORE_AI_TRANSCRIPTION_URL`, `CORE_AI_TRANSCRIPTION_MODEL` (`whisper-1`), `CORE_AI_TRANSCRIPTION_API_KEY`, `CORE_AI_MAX_AUDIO_BYTES` (25 MiB), `CORE_AI_MATCH_SIMILARITY_FLOOR` (0.2) / `_FULL` (0.6) |
| Agent runtime | `CORE_AGENTS_EMBEDDED` (`false`), `CORE_AGENTS_DEFINITIONS_DIR`, `CORE_AGENTS_CONCURRENCY` (4), `CORE_AGENTS_LEASE_SECONDS` (90), `CORE_AGENTS_POLL_SECONDS` (2), `CORE_AGENTS_MAX_RECOVERIES` (3), `CORE_AGENTS_SHUTDOWN_SECONDS` (15), `CORE_AGENTS_TOOL_RESULT_CHARS` (12000), `CORE_AGENTS_MAX_OUTPUT_TOKENS` (8192), `CORE_AGENTS_MIN_OUTPUT_TOKENS` (512), `CORE_AGENTS_MEMORY_MAX_ITEMS` (200) |
| Budgets and autonomy | `CORE_AGENTS_DEFAULT_AUTONOMY` (`act_with_approval`), `CORE_AGENTS_DEFAULT_MAX_STEPS` (40), `_MAX_TOKENS` (400000), `_MAX_USD` (0: free models), `_MAX_TOOL_CALLS` (80), `CORE_AGENTS_DEFAULT_OUTWARD_PER_DAY` (10), `CORE_AGENTS_DEFAULT_WRITE_PER_DAY` (200) |
| Approvals | `CORE_AGENTS_APPROVAL_TTL_HOURS` (72), `CORE_AGENTS_GRANT_TTL_MINUTES` (1440), `CORE_AGENTS_STEP_UP_SECONDS` (900), `CORE_AGENTS_SWEEP_SECONDS` (30: the scheduler expires overdue approvals) |
| MCP gateway | `CORE_MCP_DELEGATED_TOKEN_TTL` (300 s), `CORE_MCP_TOOLS_CACHE_SECONDS` (300), `CORE_MCP_PRODUCT_TIMEOUT_SECONDS` (30), `CORE_MCP_PRODUCT_RETRY_SECONDS` (30), `CORE_MCP_ALLOWED_HOSTS` (Host headers `/mcp` accepts besides the public one), `CORE_MCP_INSTRUCTIONS` |
| Sandboxes | `CORE_SANDBOX_PROVIDER` (`disabled`), `CORE_SANDBOX_DOMAIN`, `CORE_SANDBOX_API_KEY`, `CORE_SANDBOX_PROTOCOL` (`https`), `CORE_SANDBOX_EGRESS_ALLOW` (empty: no host), `CORE_SANDBOX_DOCKER_HOST` (`unix:///var/run/docker.sock`), `CORE_SANDBOX_RUNTIME`, `CORE_SANDBOX_IMAGE` (`python:3.13-slim`), `CORE_SANDBOX_IMAGES`, `CORE_SANDBOX_CPUS` (1), `CORE_SANDBOX_MEMORY_MB` (512), `CORE_SANDBOX_PIDS` (128), `CORE_SANDBOX_TMPFS_MB` (64), `CORE_SANDBOX_TTL_SECONDS` (600), `CORE_SANDBOX_READY_SECONDS` (120), `CORE_SANDBOX_EXEC_TIMEOUT_SECONDS` (60), `CORE_SANDBOX_MAX_OUTPUT_BYTES` (256 KiB), `CORE_SANDBOX_MAX_FILE_BYTES` (5 MiB), `CORE_SANDBOX_MAX_PER_ORG` (3), `CORE_SANDBOX_MONTHLY_SECONDS` (36000), `CORE_SANDBOX_REAP_SECONDS` (30) |
| Copilot | `CORE_COPILOT_ENABLED` (`true`), `CORE_COPILOT_CLIENT_ID` (`resana-copilot`), `CORE_COPILOT_DEFAULT_AGENT` (`resana.hire_copilot`) |

### Observability

Each role exports Prometheus metrics on `/metrics`:

| Area | Metrics |
|---|---|
| Model calls | `core_ai_requests_total`, `core_ai_latency_seconds`, `core_ai_time_to_first_token_seconds`, `core_ai_tokens_total`, `core_ai_cost_usd_total`, `core_ai_fallbacks_total`, `core_ai_breaker_open_total`, `core_ai_cache_total`, `core_ai_budget_rejected_total`, `core_ai_pii_masked_total`, `core_ai_catalog_models` |
| Agents | `core_agent_runs_total`, `core_agent_runs_runnable`, `core_agent_steps_total`, `core_agent_tool_calls_total`, `core_approvals_total` |
| MCP and sandboxes | `core_mcp_tool_calls_total`, `core_mcp_product_up`, `core_sandbox_execs_total`, `core_sandbox_seconds_total`, `core_sandboxes_live` |

With `CORE_OTEL_ENDPOINT` set, model calls, agent runs and tool calls are also OpenTelemetry spans
with the GenAI semantic conventions (`gen_ai.*`), sent over OTLP/HTTP to any backend. An agent run
is one trace, however long it waits for approvals and whichever workers drive it
([ADR 0009](docs/adr/ai-layer/0009-an-agent-run-is-one-trace.md)):

```
invoke_agent resana.hire_copilot            the run, from creation to its end (status, usage)
├─ agent_turn resana.hire_copilot           one worker turn (worker, attempt)
│  ├─ chat <model>                          a model call (tokens, cost, finish reason)
│  └─ execute_tool kadr.list_jobs           a tool call (class, outcome)
└─ agent_turn resana.hire_copilot           the turn after a person decided an approval
   └─ execute_tool kadr.send_offer
```

The trace id is stored on the run and shown as `trace_id` in `GET /agents/runs/{id}`. The root
span's id follows from the run id, so a turn names its parent before the root is exported at the
end. Spans carry no prompts or answers unless `CORE_AI_TRACE_CONTENT=true`, and then only the
masked text. The compose profile
`observability` runs Grafana, Tempo, Prometheus and Langfuse next to Core; see
[Development](#observability-stack).

## Deploy

**Image.** `make image` builds one image for every role: Python 3.14 slim with uv, running as a
non-root user (uid 10001). It includes the OCR and PDF libraries and carries `alembic.ini`,
`migrations/`, `prompts/` and the product manifests. `CA_BUNDLE` is trusted only while the image is
built.

**Compose.** `compose.yaml` runs Core with its dependencies. Products include
`deploy/compose/core.yaml`, which expects services named `postgres` (with a `core` database, see
`deploy/docker/postgres-init-core.sql`), `redpanda`, `valkey`, `mailpit` and `minio`. Point the
`CORE_*` variables elsewhere to use other hosts.

**Kubernetes.** The Helm chart in [`deploy/helm/resana-core`](deploy/helm/resana-core) deploys:

- the `api`, `worker`, `scheduler` and `agents` Deployments;
- a pre-install/pre-upgrade migration Job;
- an HPA for the API, and KEDA ScaledObjects for workers (Kafka lag and `core_backlog`) and
  for agents (runnable runs);
- PodDisruptionBudgets, NetworkPolicies, a ServiceMonitor and PrometheusRules, with
  [runbooks](docs/runbooks) for the alerts;
- optionally, a CloudNativePG cluster with a PgBouncer pooler.

`values-production.yaml` sizes it for about a million users. The chart's README explains the values
and the sizing.

**Operations.**
- Rotate signing keys with `resana-core rotate-keys`.
- Make staff with `resana-core make-staff`.
- Find the scheduler's leader in `pg_stat_activity` (`application_name = resana-core-scheduler`).
- `core_backlog{queue}` shows what is waiting: `outbox`, `messages`, `webhooks`, `scans`,
  `outreach` and `agent_runs`.

## Development

```
src/resana_core/
  main.py, cli.py, runtime.py, settings.py   app factory, commands, wiring, configuration
  api/        Platform API and OAuth routes          web/      Core's own pages (en/fa)
  services/   domain logic (accounts, oauth, federation, orgs, billing, comms, files, outreach, …)
  providers/  mail, SMS, messengers, storage, scanner, payments, models
  workers/    runner (worker role), scheduler, inbound SMTP, event handlers
  models/     SQLAlchemy models (schema platform)       kit/   ids, events, bus, telemetry
  ai/         the AI layer
migrations/   Alembic, one linear history            deploy/   compose, products, helm
tests/        unit, integration (testcontainers), smoke (a compose stack)
```

Rules: RFC 9457 problems; `Idempotency-Key` on writes; events through the outbox only; English and
Persian strings for everything people see; no mocks or fakes in any test.

### Observability stack

```
CORE_SECRET_KEY=$(openssl rand -hex 32) CORE_OTEL_ENDPOINT=http://otel-collector:4318 \
  docker compose --profile observability up --build
```

The profile (`deploy/compose/observability.yaml`, configs in `deploy/observability/`) adds:

| Service | Image | What it does |
|---|---|---|
| `otel-collector` | `otel/opentelemetry-collector-contrib` | takes OTLP from every Core role and sends it to Tempo and Langfuse |
| `tempo` | `grafana/tempo` | stores traces for 72 hours (`localhost:3200`) |
| `prometheus` | `prom/prometheus` | scrapes `/metrics` of the api, worker, scheduler and agents roles (`localhost:9090`) |
| `grafana` | `grafana/grafana` | Prometheus and Tempo data sources and the "Resana Core · AI layer" dashboard, which opens on start (`localhost:3000`) |
| `langfuse-web`, `langfuse-worker` | `langfuse/langfuse`, `langfuse/langfuse-worker` | agent runs, model generations and tool calls as Langfuse traces (`localhost:3001`), with their own Postgres, ClickHouse and MinIO; the Redis is Core's Valkey (database 1) |

Langfuse starts with an organisation, a project and a user (`LANGFUSE_ADMIN_EMAIL`,
`LANGFUSE_ADMIN_PASSWORD`), and the collector writes to that project with
`LANGFUSE_PUBLIC_KEY`/`LANGFUSE_SECRET_KEY`. Langfuse shows a run's root and turns as agents, its
model calls as generations (with tokens) and its tool calls as tools, grouped in a session named
after the run. Langfuse v4 stores events only, so read a run back with
`GET /api/public/v2/observations?traceId=<trace_id>`; the v3 `/api/public/traces` endpoints answer
404. Langfuse v4 needs ClickHouse 25.12 or later; the profile runs 26.3. Langfuse keeps each batch in
MinIO before ClickHouse, and MinIO refuses writes when the disk is nearly full: if Langfuse shows only
part of a run, look for `XMinioStorageFull` in the `langfuse-web` log (the collector logs the batch
as dropped with HTTP 500); Tempo still has the whole trace. The defaults are for a developer's
machine; the UIs listen on 127.0.0.1 only. A product's stack gets the same services by including the file next to
`deploy/compose/core.yaml`. In production, point `CORE_OTEL_ENDPOINT` at your own collector (or
straight at Langfuse Cloud's `/api/public/otel` with `OTEL_EXPORTER_OTLP_HEADERS`).

`tests/integration/test_agent_traces.py` runs an agent run through an approval against a real Tempo
with this profile's config and checks the trace it reads back.
