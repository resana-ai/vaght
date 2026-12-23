# Resana Core v2 — self-hosted edition, AI first

Status: in progress · Owner: platform · Applies to: fori, ahanroba, kadr, moaref, pazira, niroo

## Why

Each hire product carried its own idea of Core: Kadr a `kadr-platform` service, Ahanroba a
`platform/core` edition, Fori/Moaref/Pazira an in-process `FakePlatform` plus a mock OIDC server,
Niroo its own identity service. They could not run together, agents could not reach more than one
product, and three products were tested against mocks. Core v2 is **one** Core edition, vendored
unchanged into every product at `platform/core` (like `@resana/ui`, ADR "vendored platform
packages"), that every product uses in dev, compose, e2e and, in production, points at the managed
Core through the same contract.

## Contract

- OIDC + Platform API `/platform/v1/*` + `core.*` CloudEvents on Kafka (outbox). The union of what
  the six products call today (see each product's `platform` client) is implemented with real
  state: no endpoint returns canned data.
- Products are registered by manifest (`deploy/products/<product>.yaml`): OIDC clients, scopes,
  event types, MCP endpoint, tool classes, webhooks. The registry is the product launcher, the
  event router and the MCP gateway's source of truth.

## Runtime roles (one image)

| Role | Command | Scales on |
|---|---|---|
| `api` | `resana-core serve` | CPU / RPS (HPA) |
| `worker` | `resana-core worker` | Kafka lag (KEDA): outbox relay, deliveries, sequences, inbound |
| `agents` | `resana-core agents` | runnable agent runs (KEDA on Postgres query) |
| `scheduler` | `resana-core scheduler` | single leader: reapers, digests, catalog refresh |

## AI layer

### Model router (`resana_core/ai/router`)
- Catalog synced from OpenRouter `GET /api/v1/models` (snapshot persisted in Postgres, seed file for
  offline dev, refresh every 6 h): context length, prices, `supported_parameters`
  (tools, response_format/structured_outputs), input modalities, `:free`.
- Requests name a **route** (`fast`, `smart`, `reasoning`, `vision`, `long_context`, `embed`) or a
  model. Requirements come from the request (tools, JSON schema, images, estimated tokens).
- Candidates are filtered (free-only policy, deny list, data region, capabilities) and scored by
  quality prior × observed latency (EWMA) × price × success rate. Per-model circuit breaker opens on
  429 until the provider's reset time and on consecutive 5xx; half-open probe.
- Fallback across the top candidates (and OpenRouter's `models` list), retries once with JSON-schema
  validation errors, streaming (SSE), tool calling, temperature-0 response cache in Valkey.
- Budgets per org × product (tokens, USD) from entitlements; `402` problem and
  `core.ai.budget_exceeded`. Usage metered to billing.
- Reversible PII masking before any external model: Iranian national code (checksum), mobile,
  card (Luhn), SHEBA/IBAN, email, phone → `[[PHONE_1]]` placeholders restored in the answer.
- Prometheus metrics per route/model/product; every call carries `product`, `org`, `prompt_id`.

### Agent runtime (`resana_core/agents`)
- `AgentDefinition` (built in, or from product manifests): instructions, tool allowlist
  (glob on namespaced tool names), default autonomy, budgets, route.
- `AgentRun` state machine persisted after every step:
  `queued → running → awaiting_approval → running → succeeded | failed | cancelled | budget_exhausted`.
  Workers claim runs with `FOR UPDATE SKIP LOCKED` and a lease; a crashed worker's run is resumed.
- Loop: router (`smart`, tools) → tool calls → policy → execute through the MCP gateway → observe.
- Tool classes `read | write | outward | critical`; autonomy profiles `observe | suggest |
  act_with_approval | autonomous_within_limits` with caps (e.g. outward actions/day). Policy:
  `critical` always needs a human; `outward` needs one unless autonomous and within caps; `write`
  needs one under `suggest`; `observe` allows only `read`.
- Approvals with an editable payload; decision resumes the run (`core.approval.decided`).
- Ledger (masked inputs/outputs, reason, approval link) → audit; user-visible, deletable memory.
- Idempotency key per tool call (`run:step:seq`) so retries never double-act.
- SSE stream of run steps for UIs; product-owned agents (Ahanroba, Niroo) keep their logic and
  register runs, ledger and approvals here.

### MCP gateway (`resana_core/mcp`) — `/mcp`, streamable HTTP
- One endpoint for Resana agents and external MCP clients (Claude, IDEs). Bearer = Core token.
- Tools = Core tools + the tools of every product active for the caller's org, namespaced
  `<product>.<tool>` (`kadr.move_application`, `ahanroba.search_talent`). The gateway calls a
  product's own `/mcp` with a short-lived delegated token for that product audience carrying the
  caller's subject and the intersection of scopes. Product tool lists are cached; a product that is
  down is omitted, not fatal.
- Core tools: `core.whoami`, `core.list_products`, `core.search_jobs`, `core.search_talent`,
  `core.get_profile`, `core.match_score`, `core.request_approval`, `core.list_approvals`,
  `core.run_code`, `core.start_agent_run`, `core.get_agent_run`, `core.remember`, `core.recall`.

### Sandboxes (`resana_core/sandbox`)
- Providers: `opensandbox` (OpenSandbox server, official SDK; production server configured by
  `CORE_SANDBOX_DOMAIN`), `docker` (no network, read-only root, tmpfs, CPU/memory/pids limits,
  dropped capabilities, gVisor `runsc` when present), `disabled`.
- API `POST /platform/v1/sandboxes`, `POST …/{id}/exec`, `PUT|GET …/{id}/files`, `DELETE …/{id}`,
  one-shot `POST /platform/v1/sandboxes/run`. TTL reaper, quotas (`core:sandbox_seconds`),
  metering, audit. Used by agents (`core.run_code`): pipeline analytics, spreadsheet
  transformations, grading take-home code.

### Hire Copilot (`resana.hire_copilot`)
- Built-in agent that runs hiring end to end across products through the gateway: open a role
  (Kadr, Niroo for small businesses, Fori for frontline), publish, source (Ahanroba, Moaref
  referrals), screen with evidence, schedule, offer, hand over to onboarding (Pazira), report
  (sandbox analytics). Every outward step waits for a human under the default autonomy.
- Core web page `/copilot`: start a run, watch steps stream, approve or edit inline.

## Cross-product flows (events, all optional)

| From | Event | To | Effect |
|---|---|---|---|
| Kadr, Niroo, Fori | `*.job.published` / `closed` | Core `jobs` | Job appears in the Resana marketplace |
| Ahanroba | hand-off of a pool member | Kadr | Application in the pipeline, provenance kept |
| Moaref | `moaref.referral.submitted` | Kadr / Ahanroba | Referred candidate enters the pipeline or a pool |
| Fori | transfer to Kadr | Kadr | Applicant moved with consent |
| Kadr, Niroo, Fori | `*.candidate.hired` | Pazira | Onboarding case opens |
| Core | `core.application.*` | Kadr, Niroo, Fori | Status sync with the marketplace |

## Hire stack

`platform/core/stack/compose.hire.yaml` runs one Core, one Kafka, one Postgres, Mailpit and every
product checked out side by side (`../kadr`, `../ahanroba`, …) — the integration and the e2e
"hire from beginning to end" scenario run there.

## Rules for everyone changing this

- No mocks in dev, compose or e2e: real Postgres, Kafka, Valkey, S3, SMTP, real models (free
  OpenRouter models), real sandboxes. No mocks, fakes, stubs or hand-written responses in any test:
  pure functions are called directly, everything else runs against real services (testcontainers).
- Rules decide, models suggest: every AI output is validated and has a rule-based fallback.
- Never commit secrets; keys come from the environment.

## Product manifest (each product repo: `deploy/resana/product.yaml`)

Core loads every manifest it is given (`CORE_PRODUCT_MANIFESTS`, a directory; Core carries copies of
the six hire products under `deploy/products/`). Shape:

```yaml
id: kadr                                  # namespace for events, scopes and MCP tools
name: { en: Kadr, fa: کادر }
summary: { en: "…", fa: "…" }
public_url: https://kadr.resana.ai        # launcher link
api_url: http://kadr-api:8000             # in-cluster base URL
mcp:
  url: http://kadr-api:8000/mcp           # streamable HTTP
  audience: kadr                          # aud of the delegated token Core mints
oidc_clients:
  - { client_id: kadr-web, type: public, redirect_uris: ["http://localhost:3000/api/auth/callback"], scopes: [openid, profile, "kadr.*"] }
  - { client_id: kadr-api, type: confidential, grant_types: [client_credentials], scopes: [platform, "kadr.internal"] }
scopes: [kadr.jobs:read, kadr.jobs:write, kadr.applications:write, kadr.offers:send]
events:
  publishes: [kadr.job.published, kadr.candidate.hired]
  consumes: [core.approval.decided, ahanroba.handoff.requested]
tools:                                    # class per MCP tool; default from MCP annotations
  send_offer: outward                     # read | write | outward | critical
  hire_candidate: critical
agents: []                                # optional AgentDefinitions run by Core's runtime
```

MCP tool annotations map to classes when the manifest is silent: `readOnlyHint` → read,
`openWorldHint` → outward, `destructiveHint` → critical, otherwise write.
Calls from the gateway carry `Authorization: Bearer <delegated token>` (aud = product, `sub` =
caller, `scope` = caller scopes ∩ product scopes, `act` = `{sub: "resana-core", run: <agent run>}`)
and `X-Resana-Org`.
