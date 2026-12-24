# Resana Hire Stack

<p align="center"><img src="docs/media/hero.svg" alt="Resana Hire Stack: six products, one hiring system. Kadr, Pazira, Moaref, Fori, Ahanroba and Niroo around Resana Copilot, with one sign-in and shared events." width="100%"></p>

**Six hiring products, one platform, one AI agent.** Kadr (ATS), Pazira (onboarding), Moaref
(referrals), Fori (fast hourly hiring), Ahanroba (talent pools) and Niroo (an AI recruiter for
small businesses) each run on their own — and together, on this stack, they become one hiring
journey: a person found in a talent pool is handed to a job, hired, onboarded and welcomed, with
one sign-in, one AI gateway, one event backbone and **Resana Copilot**, an agent that works
across all of them with your permissions and stops for you where people are affected.

## A connected hiring workflow

Start in a signed-in workspace. Confirm that each connected product is enabled for the selected organization. Review the assistant's proposed action and its destination before granting access. After approval, check the product record and the event history.

| Workspace and hiring stages | AI workflow and evidence |
| --- | --- |
| [![Core workspace in dark mode](docs/media/core-workspace-en.png)](../docs/guide/en/features.md) | [![Core assistant playbook with a sample request](docs/media/core-assistant-en.png)](../docs/guide/en/agents.md) |

[Explore this product](../README.md) · [Check interfaces](../docs/guide/en/interfaces.md) · [Deploy with Kubernetes](../docs/guide/en/deployment.md)

## The six products

Each product is a repository of its own, runs on its own, and has its own README. On the stack
they share one sign-in, one AI gateway and one event backbone.

| Product | What it is | Who uses it | Its place in the journey |
| --- | --- | --- | --- |
| **Kadr** | Applicant tracking system: jobs published to every channel, one pipeline for every applicant, screening with quoted evidence, interviews and offers | Recruiters, hiring managers, interviewers; candidates through careers sites | The hiring pipeline. Receives sourced people from Ahanroba and referrals from Moaref; a hire starts onboarding in Pazira. Its repository also hosts Resana Core and the copilot. |
| **Pazira** | Onboarding and contracts: offer, contract with labour-law checks and e-signature, a portal for the new hire, team checklists, check-ins and probation | HR and people operations, managers, IT, buddies, signatories; the new hire on a phone | The step after hiring. Takes hires from Kadr, Fori and Niroo as drafts; a passed probation makes a Moaref reward due. |
| **Moaref** | Employee referrals: personal links, a two-minute referral page, fair review, rewards and payroll batches | Employees who refer, the friends they refer, HR, payroll | A source of candidates. Takes jobs from Kadr, sends referrals into hiring and follows them to the hire and through probation. |
| **Fori** | High-volume frontline hiring: one requisition for many branches, a two-minute apply without a resume, booked group interviews and trial shifts | HQ recruiters, region and branch managers; applicants on a phone | Hourly and shift hiring. Hands each hire to Pazira through Core's gateway. |
| **Ahanroba** | Sourcing and talent CRM: a consented talent bank from years of CVs, natural-language search, pools, outreach campaigns and a sourcing agent | Sourcers and recruiters at agencies and in-house teams | The top of the funnel. Hands interested people to a job in Kadr with a narrowly scoped partner token. |
| **Niroo** | An AI recruiter for small businesses: the ad, the screening chat, a ranked shortlist with reasons and interview booking, each approved by the owner | Owners of small businesses with no HR team; candidates in a chat | Hiring without an HR team. A hire can continue in Pazira; every model call goes through the stack's AI gateway. |

```mermaid
flowchart LR
  subgraph People
    B[Browser]
    X[Claude · ChatGPT · any MCP or A2A agent]
  end
  subgraph Identity
    KC[Keycloak<br/>realm resana · Organizations · passkeys]
    CORE[Resana Core<br/>Sign in with Resana · Platform API v1]
  end
  subgraph Agents
    COP[Resana Copilot<br/>runs · briefing · automations]
    GW[MCP gateway<br/>/mcp · A2A /a2a]
  end
  subgraph Products
    KADR[Kadr] --- PAZ[Pazira] --- MOA[Moaref] --- FORI[Fori]
    AHA[Ahanroba] -.partner token.-> KADR
    NIR[Niroo]
  end
  subgraph Shared services
    AI[LiteLLM<br/>AI gateway] --> OR[(OpenRouter)]
    RP[(Redpanda<br/>CloudEvents · schema registry)]
    QD[(Qdrant<br/>vectors)]
    S3[(MinIO / S3)]
    PG[(PostgreSQL<br/>DB per product)]
    VK[(Valkey)]
    OT[(OpenTelemetry<br/>Grafana LGTM)]
  end
  B --> KADR & PAZ & MOA & FORI & COP
  X --> GW
  COP --> GW -- agent tokens --> KADR & PAZ & MOA & FORI
  KADR & PAZ & MOA & FORI -- OIDC --> CORE -- brokers --> KC
  CORE --> AI & QD & S3 & PG & VK
  KADR & PAZ & MOA & FORI <--> RP
  RP -- events --> COP
  CORE -- product gateway --> KADR & FORI
  AHA & NIR --> AI
  CORE & KADR & PAZ & MOA & FORI -.traces.-> OT
```

## How the products connect today

Products never call each other directly: a link is an event on the shared backbone, a read
through Core's product gateway, or a partner token with one scope. This table is taken from the
code.

| From | To | What it does | How |
| --- | --- | --- | --- |
| Kadr | Pazira | A hire starts onboarding | `kadr.candidate.hired`; Pazira reads the hire through Core's product gateway (`kadr.handoffs:read`) |
| Kadr | Moaref | Referable jobs open and close, and a referral follows its application to the outcome | `kadr.job.published`, `kadr.job.closed`, `kadr.application.stage_changed`, `kadr.candidate.hired` |
| Moaref | Kadr | A confirmed referral becomes an application | Moaref delivers it to Kadr and keeps the Resana application id |
| Pazira | Moaref | The end of probation decides the referral reward | `pazira.probation.ended`, `pazira.new_hire.withdrawn` |
| Fori | Pazira | An hourly hire starts onboarding | `fori.candidate.hired` |
| Pazira | Fori | The branch sees that onboarding is done | `pazira.onboarding.completed` |
| Ahanroba | Kadr | Interested people from a pool are handed to a job | partner token with `kadr.transfers:write`, `POST /v1/transfers` |
| Core | Ahanroba | A person on a LinkedIn or GitHub profile joins an Ahanroba pool from the browser companion, and Copilot can search and fill pools | Ahanroba's tools on the MCP gateway; a call runs in the workspace linked to the company (`kadr_org_id`), as the member with the caller's verified e-mail |
| Niroo | Pazira | A small-business hire becomes an onboarding draft | `niroo.candidate.status_changed` |
| every product | Core | Insights, automations, exports and the AI gateway | events of Kadr, Fori, Pazira and Moaref are counted for Insights and start automations; the tools of Kadr, Pazira, Moaref, Fori and Ahanroba are on the MCP gateway, and Niroo's when it runs on Resana Core (`NIROO_API_PLATFORM=resana`) |

Pairs that have no direct link yet meet through Resana Copilot, which holds every product's tools
and can carry a task from one to the next with the person's approval: for example the outcome of
a person Ahanroba handed to Kadr, referrals for Fori's hourly roles, and anything between Niroo
and Kadr, Moaref, Fori or Ahanroba.

## What the stack adds to every product

| Capability | How it works |
| --- | --- |
| **One sign-in** | Keycloak is the identity provider (MFA, passkeys, Organizations, the Resana login theme). Resana Core brokers it (PKCE + nonce, JWKS-verified ID tokens), links people by verified email, turns Keycloak organizations into Resana companies, and issues each product its own audience-scoped token. Signing out of a product signs out of Core and Keycloak. |
| **Insights** | Core counts every product event once per company and day and shows one dashboard (`/insights`): applications, interviews, offers, hires, onboardings and referrals across products for 7, 30 or 90 days, the funnel from job to first day, and the copilot's activity; also as JSON, an export and the `resana.get_insights` tool. |
| **Your brand everywhere** | Owners pick a brand color and formats once (`/orgs/{id}/workspace`); Kadr, Pazira, Moaref and Fori restyle their buttons, links and active items in it, in light and dark mode, with Core keeping text readable (WCAG AA), and exports follow the company's language, calendar and digits (`/platform/v1/public/orgs/{id}/appearance`). |
| **Exports** | Any list a person can read in any product, plus Core's members, copilot activity, approvals and audit log, as Excel, CSV, PDF or JSON — now, or emailed on a schedule (`/exports`). |
| **An AI agent everywhere** | Resana Copilot acts in Kadr, Pazira, Moaref, Fori and Ahanroba through their MCP tools, on demand (a goal in plain Persian or English), on events (automations), from inside every product (a launcher in each product's UI), and for any outside agent (MCP at `/mcp`, Agent2Agent at `/a2a`). Every call carries a five-minute token for that person with the agent named in `act`, and lands in the audit trail. |
| **AI in every part** | Every page has an AI side: a Copilot chat that opens beside the work and knows the page, an AI read of what the page shows with next steps, "Explain this" on charts, and a classifier that sorts lists (check-in answers, recruiter notes, applicant messages) and says why. Pages call `POST /platform/v1/ai/assist` and `/ai/classify` through their own server; answers come only from what the page sent, a number that is not there fails the check, and without a model the answer is written by rules and says so. Ahanroba and Niroo serve the same two routes natively. |
| **AI gateway** | Products never call a model provider. They call Core's AI module (registered, versioned prompts; budgets; PII masking; an audit trail), and Core calls LiteLLM's stable aliases: `resana-chat`, `resana-reasoning`, `resana-fast`, `resana-chat-free`, `resana-embed`. Every call tells LiteLLM the company (end user) and the product, prompt and feature (tags), so the gateway reports AI spend per company and feature. Swapping a model is one line in `config/litellm/config.yaml`. Valkey caches answers. |
| **Semantic search** | Core's vector API (`/platform/v1/vectors/{collection}`) chunks and embeds documents (multilingual `resana-embed`, Persian and English in one space) into Qdrant, isolated per product and organization. Without Qdrant it falls back to PostgreSQL, and without a model to a deterministic hashing embedder — standalone installs still search. |
| **Events** | Every product publishes structured CloudEvents (tenant in `tenantid`, ids only) through an outbox to Redpanda, one topic per `<product>.<entity>` (`config/redpanda/topics.txt`). `kadr.candidate.hired` becomes a Pazira onboarding draft; Moaref follows referrals by Resana application id; Core's worker turns events into copilot runs. `bin/resana-hire schemas` registers all 36 event JSON Schemas in Redpanda's schema registry (Redpanda Console shows them). |
| **Product gateway** | A product reads another product's data through Core, never directly: Pazira asks Core for a Kadr hire, Core calls Kadr with a short-lived token scoped to `kadr.handoffs:read`, and Kadr answers for that organization only. |
| **Partner scopes** | Tier B products keep their own Core edition and sign-in; on the stack they get a shared-Core client whose scopes come from an allow-list (`ahanroba-api` → `kadr.transfers:write`). A partner token cannot reach anything else. Ahanroba also registers its tools on the MCP gateway with that client; it serves a gateway call in the workspace linked to the company, as the member with the caller's verified e-mail and that member's role, and refuses anyone else. |
| **Human in the loop** | Every MCP tool a product exposes has an authority class (`read`, `write`, `outward`, `critical`) in its manifest; Core's policies send outward actions to an approval and refuse critical ones to agents. Companies tighten it per tool. |
| **Observability** | `bin/resana-hire up --observability` starts Grafana's LGTM stack (Tempo, Loki, Mimir behind one OpenTelemetry collector) and points Core and every service at it. Core passes W3C trace context to the products it calls, so one copilot run is one trace across products. |

## Resana Copilot — one AI agent across the products

Core serves every product's MCP tools behind **one URL** (`http://core.localhost:8080/mcp`, tools
named `<product>.<tool>`) and runs **Resana Copilot** on top of them (`/copilot`): describe the
goal, and the agent plans, calls the tools with your permissions, and stops for you where people
are affected.

| Class | What happens | Examples |
| --- | --- | --- |
| read · write | runs at once | list jobs, create a draft job, add a note, list branches, ask the handbook |
| outward | waits for your approval; the approved call runs once, exactly as approved | publish a job or an hourly opening, send a contract, schedule an interview |
| critical | never done by an agent: the product returns a draft for a person | reject, offer, end a probation |

- **Today's briefing.** The copilot reads every product's read tools (as you, audited), masks
  personal data and writes a headline and up to four next steps, each with a goal you can hand
  back in one click. Cached in Valkey for 15 minutes per person and language.
- **Automations.** Owners and admins tell the copilot what to do when something happens: a new
  application in Kadr, a hire, a referral in Moaref, an applicant in Fori, a signed contract in
  Pazira. Core's worker starts a run as the automation's owner under the same rules, and notifies
  them (in the app, and by email for approvals) when it needs them or finishes. Four ready-made
  recipes, in Persian and English, ship with it.
- **Your rules.** Each company chooses its autonomy (ask, or trusted for outward actions), the
  products, a step limit, standing instructions, the model (balanced, deep reasoning or fast) and
  a rule for any tool (always ask, or off). The rules hold for the copilot, for every MCP client
  and for the products' own policy checks.
- **Agents talking to agents.** The same tools answer any MCP client at `/mcp`. Other agents hand
  the copilot whole tasks over Agent2Agent: the card is at `/.well-known/agent-card.json` and
  `message/send` / `tasks/get` at `/a2a`; an outward step comes back as `input-required` with the
  link where the person approves it. Products' own agents are tools too: `pazira.ask_handbook`
  is Ask Pazira's grounded answer from the company handbook.
- **Everywhere you work.** In every product's web app Copilot opens beside the page as a chat
  (the dock): the ask bar, a strip of questions that fit the page, the navigation entry and ⌘K
  all ask in place. The run knows which page it was asked from, each step is shown, and an
  approval is answered right there. "Brief me on this page" is on every page
  (`RESANA_COPILOT_URL` switches it on).
- **The runtime.** A run is a LangGraph state graph (think, act, approve, resolve, finish) whose
  tools are the gateway's tools, with a Postgres checkpointer: a run that waits for a person
  resumes exactly where it stopped, also after a restart. A native tool-calling engine and "deep
  runs" (a plan, notes and one sub-agent per specialist, built from deepagents' middleware) are
  settings away. See `apps/platform/README.md` in the Kadr repository.

## Exports — every list, as a file, now or on a schedule

Core's Export Center (`/exports`, API at `/platform/v1/exports`) exports any read tool a person can
use on the gateway, plus Core's own records (members, copilot activity, approvals, the audit log):

| Format | What you get |
| --- | --- |
| Excel | a filter row, frozen headers, real dates, right-to-left sheets and Persian headers for Persian, an About sheet with the source and filters |
| CSV | UTF-8 with a BOM so Excel opens Persian correctly; spreadsheet formulas are neutralised |
| PDF | a clean A4 report in Vazirmatn or Sora with Persian digits and Jalali dates (up to 2,000 rows) |
| JSON | column labels and values for scripts |

Core reads each product as the person (the token's `act` is `resana-exports`), follows every page
up to 50,000 rows, and writes each export into the audit chain; the company's tool rules apply.
Schedules run daily, weekly or monthly at a Tehran hour and email the file to chosen members.
Resana Copilot and any MCP client export with `resana.export_data` and find datasets with
`resana.list_export_datasets`. Files are kept for 7 days.

## Quick start (Docker Compose)

Needs Docker with Compose v2, 12 GB of RAM for everything (6 GB for the platform alone).
Browsers resolve `*.localhost` by themselves; for command-line tools run `bin/resana-hire doctor`.

```bash
cp .env.example .env    # put your OPENROUTER_API_KEY in it (AI falls back to rules without it)
```

```bash
bin/resana-hire up      # platform + Kadr, Pazira, Moaref and Fori from their published images
```

```bash
bin/resana-hire join ahanroba ../ahanroba-temp   # Tier B products, from their own checkouts
```

```bash
uv run --with httpx python tests/e2e/seed_demo.py   # a realistic company in every product
```

Then sign in at <http://core.localhost:8080/copilot> or <http://kadr.localhost:3100> as
`negar@diginow.example` (password `Resana-Demo-2026!`) — every person and company in the demo realm
is fictional. `bin/resana-hire urls` lists every address; `bin/resana-hire infra` starts only the
shared services, for running products from source on the host; `bin/resana-hire up
--observability` adds Grafana on <http://localhost:3001>; `bin/resana-hire schemas` registers the
event schemas.

| Service | Address |
| --- | --- |
| Resana Core · Copilot | http://core.localhost:8080 · http://core.localhost:8080/copilot |
| MCP · A2A | http://core.localhost:8080/mcp · http://core.localhost:8080/.well-known/agent-card.json |
| Keycloak | http://sso.localhost:8180 (admin: `admin` / `dev-only-keycloak-admin`) |
| LiteLLM | http://ai.localhost:4000/ui |
| Kadr · Pazira · Moaref · Fori | http://kadr.localhost:3100 · http://pazira.localhost:3200 · http://moaref.localhost:3300 · http://fori.localhost:3400 |
| Mailpit · MinIO · Qdrant | http://localhost:8025 · http://localhost:9001 · http://localhost:6333/dashboard |
| Grafana · schema registry | http://localhost:3001 · http://localhost:18081/subjects |

Behind a proxy that only the host can use (and inside Iran with `MIRROR` set to a Harbor proxy),
add `compose/overrides/litellm-host-network.yaml`: LiteLLM then runs on the host network with the
host's proxy and CA bundle.

## End-to-end journeys

`tests/e2e/journey.py` walks one hire across every boundary on a running stack and stops at the
first broken link:

1. Negar signs in once — Kadr → Core → Keycloak (identity-first login) → Core → Kadr; Core
   creates her company from the Keycloak organization.
2. Kadr drafts the job ad from a Persian brief with AI (Core → LiteLLM → OpenRouter).
3. Ahanroba hands a person from its talent pool to the job with a one-scope partner token; the
   same token is refused anywhere else in Kadr.
4. Kadr records the hire; `kadr.candidate.hired` reaches Pazira over Redpanda and Pazira reads the
   hand-over package through Core's gateway — name, contact, role and start date.
5. HR confirms the draft, writes the handbook (indexed in Qdrant), gets an AI welcome kit in
   Persian, and an English question finds the Persian parking article and a grounded answer.

```bash
uv run --with httpx python tests/e2e/journey.py   # needs Node.js with Playwright for the sign-in
```

`tests/e2e/agent_journey.py` does the same for the agent, with the real model: it checks the
contract (which tools ran, what waited, what a person decided, what the products hold
afterwards), not the wording.

1. 31 tools from four products behind Core's gateway, each with its authority class.
2. "Draft and publish a job": drafting runs at once, publishing waits for Negar.
3. Negar approves; the copilot publishes exactly that and reports back.
4. A rejection comes back as a draft for a person; the application stays open.
5. One sentence about a hire becomes an onboarding plan in Pazira.
6. Fori: the agent finds the branch, drafts an hourly opening and waits before publishing it.
7. Moaref: Kadr's published job reaches the referral program; the copilot hands out the link.
8. Automations: an Ahanroba hand-over becomes a Kadr event, crosses Redpanda to Core, and the
   copilot reads the application and leaves a note in Kadr on its own.
9. The same tools answer any MCP client at one URL.

```bash
uv run --with httpx python tests/e2e/agent_journey.py
```

`tests/e2e/demo_copilot.cjs` records the media above from a seeded stack (screenshots at 2x and a
video of one real run): `node tests/e2e/demo_copilot.cjs docs/media en light`.

## Kubernetes

`helm/resana-hire` installs the platform — Core (API, worker, migrations, HPA, PDB), Keycloak
(realm and theme), LiteLLM, PostgreSQL, Valkey, Redpanda (with the topic catalog and the schema
registry), MinIO (with the buckets; Pazira's with object lock), Qdrant and Mailpit — with Ingress
or Gateway API routes and network policies. Every product then installs its own chart with
`values-ecosystem.yaml` (`deploy/helm/<product>/values-ecosystem.yaml` in each repository), which
also turns on the copilot launcher. `otlpEndpoint` sends Core's traces to your OpenTelemetry
collector.

```bash
kind create cluster --config kind/cluster.yaml && kind/up.sh --load
```

```bash
helm upgrade --install resana-hire helm/resana-hire -n resana-hire --create-namespace \
  --set domain=resana.example --set scheme=https --set core.environment=production \
  --set secrets.create=false --set secrets.existingSecret=resana-hire-platform
```

For staging and production, disable the bundled stores and point `external.*` at managed ones
(CloudNativePG, the Redpanda operator, S3, a Qdrant cluster). The existing secret needs the keys
of `templates/secrets.yaml` plus `PLATFORM_DATABASE_URL`.

## Layout

| Path | What |
| --- | --- |
| `bin/resana-hire` | the launcher |
| `compose/platform.yaml`, `compose/products/*.yaml` | the platform and one overlay per product (`*.join.yaml` for Tier B) |
| `compose/observability.yaml`, `compose/products/*.otel.yaml` | traces to the LGTM stack (`up --observability`) |
| `compose/env/core.env` | Core's configuration (generated by `scripts/gen_core_env.py`) |
| `config/` | Keycloak realm and theme, LiteLLM, PostgreSQL init, Redpanda topics |
| `helm/resana-hire`, `kind/` | Kubernetes |
| `tests/e2e/` | the cross-product journey, the agent journey, the demo seed and the demo recorder |
| `docs/media/` | screenshots and demos of Resana Copilot |
| `scripts/` | generators: realm, Core env, Helm files (`sync_helm_files.py`); `register_schemas.py` |

Every secret here is a fictional development value. Staging and production read secrets from
Vault (ExternalSecrets); `secrets.create=false` makes the chart refuse to write any.
