# Resana Core contract

This is the contract every Resana product builds on. It covers the OAuth 2.1 / OpenID Connect server,
the upstream sign-in connector, the Platform API `/platform/v1/*` and the `core.*` events. It is the
union of what the six hire products (fori, ahanroba, kadr, moaref, pazira, niroo) call. Every endpoint
listed here keeps real state; none returns canned data. The AI layer's endpoints (`/platform/v1/ai/*`,
`/match/score`, agents, approvals, policies, MCP, sandboxes) are owned by the AI layer and listed in
their own section below.

The OpenAPI document of a running Core (`/openapi.json`, `/docs`) is the machine-readable form of the
Platform API. This page adds who may call what, which product uses it, and the event contract.

## Conventions

| Topic | Rule |
|---|---|
| Base URL | `CORE_PUBLIC_URL` (one origin for OAuth, pages and the API). The Platform API lives under `/platform/v1`. |
| Tokens | `Authorization: Bearer <Core access token>`, an RS256 JWT with `aud` containing `resana`, verified against `/.well-known/jwks.json`. |
| Token kinds | **user**: authorization-code flow for a person (`resana_actor: user`, or `agent` for a third-party/agent client). **service**: `client_credentials` of a product's manifest client (`token_type: service`, `product`). **cross-product service**: `client_credentials` for another product's API (see below). **exchanged**: RFC 8693 token Core mints for a product audience (`token_type: exchanged`, `act`). |
| Caller rule | Each route accepts a user token, a service token, or either; the "Token" column says which. On org-scoped calls a user token must belong to a member of the org (others get `404`). A service token acts only in an org that **installed** its product (`/orgs/{org_id}/products`, below); naming any other org answers `403 org_not_installed` with `org_id` and `product`, on every route, whether the org comes from the header, a query parameter or the body. People's own tokens do not depend on installation. |
| Ownership | A record named by id (path, query or body) must belong to the org the call names and, where records are a product's own (files, messages, jobs and their applications, webhook subscriptions, sequences, runs, approvals, agent memory, sandboxes, prompts, calendar events, channel postings, one-time codes, grants), to the calling product. Anything else answers `404`, exactly as an id that does not exist, so ids cannot be probed. `tests/integration/test_ownership.py` walks the route table and fails for a route that takes an id without such a check (or a documented exemption). |
| Scopes | Every Platform API route needs the Core scopes listed under Scopes (below), from user and service tokens alike; a token without them gets `403 insufficient_scope` with `WWW-Authenticate: Bearer error="insufficient_scope", scope="…"`. Tokens get the `core.*` scopes their manifest client lists (asking for `platform`, or for no core scope, gets all of them) and the product scopes the client may hold (wildcards like `kadr.*`), with the person's consent. |
| Organization | The org a call is about: `X-Resana-Org` header (Kadr, Ahanroba, Pazira), else the `org_id` query parameter (Fori, Moaref), else `tenant` (Niroo). Bodies that carry `org_id` are honoured first. A missing org is `400 org_required`. |
| Idempotency | `Idempotency-Key` on every write marked "yes": the first answer is stored per route and caller and replayed for the same key (with `Idempotent-Replayed: true`), so a retry never acts twice. A key answers one request: Core stores a SHA-256 of the canonical request (method, path and query, org, caller, JSON body with sorted keys) with it. The same key with another request is `422 idempotency_key_reused`; the same key while its first request is still running is `409 idempotency_key_in_flight` (retry shortly). A request that fails frees its key. Use one key per distinct request (per recipient, per item), as draft-ietf-httpapi-idempotency-key-header asks. On `POST /messages` the key names one message: Core stores a SHA-256 of what it names (product, org, channel, recipient, subject, text, buttons, connection), and the key with another message, such as a second recipient, is `422 idempotency_key_reused`; it is never taken as the first message again. `POST /agents/runs` and `POST /approvals` work the same way: the key (header or `idempotency_key` in the body) names one run or approval in the org, the same request again answers `200` with it, and another request under the key is `422 idempotency_key_reused`. A second request with a key whose first is still being made waits for it rather than racing it. |
| Errors | RFC 9457 `application/problem+json`: `type` (`https://docs.resana.ai/problems/<code>`), `title`, `status`, `detail`, `code` (`CORE_<CODE>`), plus fields such as `field` or `retry_after`. 429 answers carry `Retry-After`. |
| Lifetimes | Access tokens `CORE_ACCESS_TOKEN_TTL` (900 s); service tokens `CORE_SERVICE_TOKEN_TTL` (3600 s); refresh tokens `CORE_REFRESH_TOKEN_DAYS` (30) with rotation; delegated MCP tokens `CORE_MCP_DELEGATED_TOKEN_TTL` (300 s). |
| Product APIs | Validate Core JWTs yourself via JWKS: `iss` = `CORE_ISSUER`, `aud` contains your product id (service and exchanged tokens) or `resana`, `exp`, `scope`, and the org (`orgs` claim, or `org_id` on exchanged tokens). |

## OAuth 2.1 and OpenID Connect

Core is the only authorization server. Products never run their own.

| Method | Path | Notes |
|---|---|---|
| GET | `/.well-known/openid-configuration`, `/.well-known/oauth-authorization-server` | Discovery (RFC 8414 / OIDC). Lists the token-exchange grant. |
| GET | `/.well-known/jwks.json`, `/oauth/jwks` | Signing keys. Keys rotate; the previous key stays published until its tokens expire. |
| GET | `/oauth/authorize` | Authorization code with PKCE (required, S256 only), `state`, `nonce`, `prompt` (`login`, `none`), `ui_locales` (`en`, `fa`), RFC 8707 `resource`. Signed-out browsers go to `/signin?next=…`; first-party manifest clients skip the consent screen. |
| POST | `/oauth/consent` | The consent screen's form (CSRF protected). |
| POST | `/oauth/token` | `authorization_code`, `refresh_token` (rotation; reuse revokes the family), `client_credentials`, `urn:ietf:params:oauth:grant-type:token-exchange` (RFC 8693). `resource` must be `{CORE_PUBLIC_URL}/mcp` or a product's `mcp.url` (for `client_credentials`, also another product's `api_url`, below), else `invalid_target`; it is added to `aud` and kept on refresh. A replayed code revokes what it issued. |
| GET/POST | `/oauth/userinfo` | `sub`, `name`, `email`, `email_verified`, `phone_number`, `phone_number_verified`, `locale`, `zoneinfo`, `avatar_color`, `orgs`. |
| POST | `/oauth/revoke` | RFC 7009: a refresh token and its whole rotation family. Access tokens are short-lived JWTs and simply expire. |
| POST | `/oauth/introspect` | RFC 7662, for registered confidential clients only (`client_secret_basic` or `client_secret_post`; anything else is 401 `invalid_client`). `token` and optional `token_type_hint`. An access token is reported to the client it was issued to and to the product in its `aud`; a refresh token only to its own client. Active tokens answer `{active: true, token_type, scope, client_id, sub, aud, iss, exp, iat, jti, act?}` (refresh: `token_type: refresh_token`). Revoked, expired, unknown or foreign tokens, tokens of a disabled or erased account, and access tokens of a browser session that was signed out answer exactly `{"active": false}`. |
| POST | `/oauth/register` | RFC 7591 dynamic registration for MCP clients (when `CORE_ALLOW_DYNAMIC_REGISTRATION`). Redirect URIs are https, or plain http on `127.0.0.1` or `localhost` (RFC 8252 loopback: any port is then accepted at authorize). A host CSP cannot name is refused (`http://[::1]` or any IPv6 literal, a non-ASCII host: use punycode). The consent and sign-in pages' Content-Security-Policy `form-action` names `'self'` plus the origin of the redirect_uri the authorization request resumes at (a private-use scheme as `scheme:`), so the browser may follow the redirect after the form; every other Core page is `form-action 'self'` (the billing page adds the payment gateway). |
| GET | `/oauth/logout` | RP-initiated logout: ends the browser session; `client_id`, `post_logout_redirect_uri` (must be registered) and `state`. |

**One product calling another product's API.** A product's service client asks Core's token
endpoint with `grant_type=client_credentials`, the target's scopes, and the target named by
`audience=<product id>` or `resource=<its api_url>` (RFC 8707). For example, Fori asks for Kadr
`scope=kadr.transfers:write&audience=kadr`.

The target's manifest says which products may ask for which of its scopes
(`scopes: [{name: kadr.transfers:write, accepts_from: [fori]}]`). The calling client must also list
the scope in its own `scopes` (`fori-api: scopes: [platform, "fori.*", kadr.transfers:write]`).

The token has:
- `aud` = `[<target id>]`, plus the `resource` URL when one was given. It never includes `resana`,
  so Core's own API refuses it.
- `sub`, `client_id` and `azp` = the calling client, and `product` = the calling product.
- `token_type: service`.
- the granted scopes only.
- a lifetime of `CORE_CROSS_PRODUCT_TOKEN_TTL` (300 s).

Scopes the target does not accept from the caller are dropped. If none are left, the answer is
`invalid_scope`. Asking for two products' scopes at once is `invalid_target`.

The target checks the token as it checks any Core token: JWKS signature, `iss`, its own id in
`aud`, `exp` and `scope`. A product's ordinary service token never carries another product's
scopes.

**Token exchange (RFC 8693).** `grant_type=urn:ietf:params:oauth:grant-type:token-exchange` with
`subject_token` (a Core access token), `audience` or `resource` (a registered product), optional
`scope` and `actor_token`. The answer carries `issued_token_type`. The new token has `aud` = the
product's `mcp.audience`, the intersection of scopes (or the agent's scopes), an `act` claim
(`{sub: "resana-core", run, agent}`, nested for chains), `token_type: exchanged`, and a TTL of
`CORE_MCP_DELEGATED_TOKEN_TTL`. An exchanged token cannot be exchanged again. In process, Core's gateway
calls `resana_core.services.oauth.exchange(session, rt, subject=…, audience=…, scope=…, actor=…)`.

**Products sign people in** with "Sign in with Resana": a BFF authorization-code flow using the web
client from their manifest. Service-to-service calls use `client_credentials` of the manifest's
confidential client.

## Upstream sign-in (Google, Microsoft, GitHub, LinkedIn, any OpenID provider)

People can sign in to Core with an account at another identity provider. Products need no change:
"Sign in with Resana" shows the same buttons, and the person returns to the product's authorization
request afterwards.

| Method | Path | Notes |
|---|---|---|
| GET | `/signin/{provider}?next=` | Sends the browser to the provider. `next` must be a local path (an `/oauth/authorize?…` URL keeps a product's sign-in going); anything else is dropped. Rate limited like password sign-in. |
| GET | `/signin/{provider}/callback` | The provider's redirect URI. Register exactly `{CORE_PUBLIC_URL}/signin/{provider}/callback` at the provider. |
| POST | `/account/linked/{id}/unlink` | The security page's unlink form (CSRF protected). |

**How it works.** One OpenID Connect client drives every provider from its discovery document
(`{issuer}/.well-known/openid-configuration`, cached `CORE_LOGIN_DISCOVERY_SECONDS`). Each attempt uses
PKCE (S256), `state` and `nonce`. They are kept in a sealed (AES-GCM) cookie `resana_federation`
(HttpOnly, SameSite=Lax, path `/signin/`, lifetime `CORE_LOGIN_STATE_MINUTES`) that the callback
deletes. The code is redeemed with the client secret (`client_secret_basic` or `client_secret_post`).
The id_token is verified against the provider's JWKS: asymmetric algorithms only, issuer (plus aliases),
audience, `azp` when there are several audiences, expiry with 60 s leeway, and nonce. Outside dev and
test, every provider URL must be https. GitHub has no OpenID sign-in; a small adapter reads `/user` and
the verified primary address from `/user/emails`.

**Linking rules.**
1. A known (provider, `sub`) signs in to its linked account.
2. Otherwise the provider must vouch for the e-mail: `email_verified: true`, or Entra's `xms_edov`.
   An address the provider has not verified never creates or links an account (`federation_email_unverified`).
3. A verified address that matches a Resana account links to it, unless the provider sets
   `link_by_email: false` (`federation_link_required`).
4. **Pre-registration defence.** If that Resana account was never verified, whoever proved the address
   at the provider takes it over. The account is marked verified, its password is removed and all its
   sessions and refresh tokens are revoked. Someone who registered the address first, without being
   able to read its mail, keeps nothing.
5. With no match, a new verified account is created (no password; the person can set one later)
   and `core.user.created` is emitted.

Links and unlinks are recorded in the audit chain (`user.identity_linked`, `user.identity_unlinked`).
A link is stored in `platform.federated_identities`, unique on (provider, subject). Sign-ins show up
on the security page as "Linked account" sessions.

**Configuration.** A provider is offered only when its credentials are set.

| Provider | Variables | Notes |
|---|---|---|
| Google | `CORE_GOOGLE_CLIENT_ID`, `CORE_GOOGLE_CLIENT_SECRET` | Issuer `https://accounts.google.com` (alias `accounts.google.com`). |
| Microsoft (Entra ID) | `CORE_MICROSOFT_CLIENT_ID`, `CORE_MICROSOFT_CLIENT_SECRET`, `CORE_MICROSOFT_TENANT` (`common`) | Multi-tenant issuers are checked against the id_token's `tid`. Use a tenant GUID (not a domain) for single-tenant apps. Add the optional `email` and `xms_edov` claims, or work accounts cannot link by e-mail. |
| GitHub | `CORE_GITHUB_CLIENT_ID`, `CORE_GITHUB_CLIENT_SECRET` | OAuth app; scopes `read:user user:email`. |
| LinkedIn | `CORE_LINKEDIN_CLIENT_ID`, `CORE_LINKEDIN_CLIENT_SECRET` | "Sign In with LinkedIn using OpenID Connect"; `client_secret_post`, no PKCE. |
| Any OpenID provider | `CORE_LOGIN_PROVIDERS` | JSON keyed by provider id (`[a-z][a-z0-9-]{1,31}`): `{label, client_id, client_secret, issuer, issuer_aliases?, scopes?, token_auth?, pkce?, link_by_email?}`, or `kind: github` with `authorize_url`, `token_url`, `api_url`. Entries override presets with the same id. |

Tested end to end against a real Dex in the integration suite. The Google, Microsoft, GitHub and
LinkedIn presets are not exercised by tests, because they need real credentials.

## Platform API

"Used by" lists the products whose Core client calls the route today. It was found by scanning each
product's `platform` client, so web apps calling with user tokens are not counted. "—" means no
product client calls it yet; Core's own pages or product web apps may.

Token: **service** = a product's `client_credentials` token; **user** = a person's token; **user or service** = either. Idem. = honours `Idempotency-Key`.

One route sits outside `/platform/v1`: `POST /webhooks/sms/kavenegar?secret=` (no token; the shared secret `CORE_SMS_WEBHOOK_SECRET`) receives Kavenegar delivery reports and incoming SMS.

### Identity, people and organizations

| Method | Path | Token | Idem. | Used by | Notes |
|---|---|---|---|---|---|
| GET | `/me` | user |  | — | OIDC userinfo claims plus `orgs`. |
| GET | `/me/orgs` | user |  | — | Organizations and roles of the signed-in person. |
| POST | `/me/phone` | user |  | — | `{phone, locale?}` → `{otp_id, expires_at}`; SMS code. |
| POST | `/me/phone/verify` | user |  | — | `{code}`; sets `phone_number_verified`. |
| POST | `/orgs` | user |  | — | Creates an org with the caller as owner; `core.org.created`. Created through a product's client (its web app's token), the org starts with that product installed. |
| GET | `/users/{user_id}` | user or service |  | moaref | A person in the caller's org (user token) or known to the calling product (service token). |
| GET | `/orgs/{org_id}` | user or service |  | ahanroba, fori, kadr, moaref |  |
| GET | `/orgs/{org_id}/members` | user or service |  | ahanroba, fori, kadr, moaref, pazira | Members and roles; `department` and `avatar_url` are null until Core stores them. |
| POST | `/orgs/{org_id}/invitations` | user |  | kadr | Mails an invitation page; `core.user.invited`. |
| DELETE | `/orgs/{org_id}/invitations/{invitation_id}` | user |  | — |  |
| PATCH | `/orgs/{org_id}/members/{user_id}` | user |  | — |  |
| DELETE | `/orgs/{org_id}/members/{user_id}` | user |  | — |  |
| POST | `/orgs/{org_id}/close` | user (owner) |  | — | Closes the org for everyone: it answers 404 from then on, open invitations are revoked, its published and paused marketplace jobs close in the same transaction (`core.job.closed`, `reason: org_closed`, one each, before `core.org.closed`), and `core.org.closed` goes out. Rows stay for the audit trail and billing records. |
| POST | `/orgs/{org_id}/verification` | user (owner or admin) |  | — | Ask Resana to verify the company: `{legal_name, national_id (11 digits with its check digit), registration_number?, website?, domain_email?, document_file_ids?}` (files of this org; any other id is 404). 422 for an invalid national ID, 409 while a request is pending. Answers the verification view below. |
| GET | `/orgs/{org_id}/verification` | user (member or staff) |  | — | `{org_id, company_verified, verified_at, request: {id, status, legal_name, submitted_at, reviewed_at, decision_note} \| null}`. |
| POST | `/admin/orgs/{org_id}/verification` | user (Resana staff) |  | — | `{approve, note?}` decides the pending request (404 if none); approving sets `verified_at` and emits `core.company.verified`. Products seed verified companies this way. |

### Authorization and consent

| Method | Path | Token | Idem. | Used by | Notes |
|---|---|---|---|---|---|
| POST | `/authz/check` | user or service |  | ahanroba, fori, kadr, moaref, pazira | Kadr `{user, relation, object}`, Ahanroba `{user, org, relation}`, Fori/Moaref/Pazira `{subject: "user:<id>", relation, object: "org:<id>"}` → `{allowed, role}`. |
| POST | `/authz/relations` | service |  | fori, kadr, moaref, pazira | `{tuples: [{user, relation, object}]}` (Kadr) or one `{subject, relation, object}`. |
| DELETE | `/authz/relations` | service |  | fori, kadr, moaref, pazira | `{tuples: [{user, relation, object}]}` (Kadr) or one `{subject, relation, object}`. |
| POST | `/otp` | service |  | ahanroba, fori, kadr, moaref, niroo, pazira | `{destination, channel?, purpose, locale}`; SMS or e-mail code. |
| POST | `/otp/{otp_id}/verify` | service |  | ahanroba, fori, kadr, moaref, niroo, pazira | `{code}` → `{verified, reason?, attempts_left?}`. |
| POST | `/grants` | service | yes | fori, moaref, niroo, pazira | Kadr `{org_id, purpose, user_id\|contact, resource, scope}`; Fori/Moaref/Pazira `{subject, audience, purpose, data}`; Niroo `{subject, purpose, audience: tenant}`. `subject` is `user:<id>` (or a bare user id) for a Resana account, which must exist (404). Any other `kind:…` subject (`hire:fori:<id>`, `transfer:fori:<id>`) is the product's own reference for someone who may have no account; it needs `contact` (422 without it). A grant naming `hire:<product>:<id>` lets the audience product read that hire. Answers `{id, grant_id, subject, created_at}`. |
| DELETE | `/grants/{grant_id}` | service |  | fori, moaref, pazira |  |
| GET | `/grants/check` | service |  | kadr | `?grant_id=` → `{grant_id, valid, purpose}`; valid only for the product the grant names. |
| POST | `/dsr/{dsr_id}/result` | service |  | ahanroba, fori, kadr, moaref, niroo, pazira | A product reports its part of a data-subject request. |
| POST | `/me/dsr` | user | yes | — | `{kind: access\|delete}` only: the subject is always the caller's own verified e-mail and mobile number, and any other field (`email`, `phone`) is ignored, so nobody can request someone else's data. `access` fans out `core.dsr.requested` at once. `delete` answers `status: scheduled` with `erase_after` (now + `CORE_DSR_ERASE_AFTER_HOURS`, 72 h): nothing is erased and products hear nothing until then (account erasure, below). Asking again while one is scheduled answers the same request. 409 `sole_owner` with `orgs: [{id, name}]` while the caller is an org's only owner: make another member an owner or close the org first. |
| GET | `/me/dsr` | user |  | — | `{items: [{id, kind, status, created_at, erase_after, cancelled_at, completed_at, export_url, products, note}]}`. `status`: `scheduled`, `cancelled`, `blocked`, `open` (products answering), `completed`. An access request's export is kept 30 days: then the scheduler deletes it and `export_url` is `null`. |
| POST | `/me/dsr/{dsr_id}/cancel` | user |  | — | Cancels a `scheduled` deletion (409 otherwise). The account page offers the same button. |

### Products, plans and billing

| Method | Path | Token | Idem. | Used by | Notes |
|---|---|---|---|---|---|
| GET | `/capabilities` | user or service |  | kadr | What this deployment runs: channels, AI, payments, malware scan, OCR, storage. |
| GET | `/entitlements` | user or service |  | ahanroba, fori, kadr, moaref, niroo, pazira | `{plan, plan_id, plan_name, status, limits, features, seats, usage, period, …}` of the org in the calling product; A count the plan leaves out or sets to null is written as the manifest's `unlimited_limit` (`-1` for Fori, Moaref and Pazira, `null` for Kadr), so treat any negative value as unlimited. Flags are `0` or `1`. |
| POST | `/usage` | service | yes | ahanroba, fori, kadr, moaref, niroo, pazira | `unit` (Kadr, Ahanroba, Moaref), `metric` (Fori, Pazira) or `meter` (Niroo) with `quantity` → `{accepted, replayed}`. |
| GET | `/plans` | none |  | — | Plans of every product (or `?product=`). |
| PUT | `/products/{product_id}` | service |  | kadr | Register or update a product manifest (plans, limits, roles, notifications, documents); `core.product.registered`. |
| GET | `/products/{product_id}` | none |  | — | A product's public manifest (launcher data). |
| GET | `/products` | user or service |  | pazira | Registered products; `?status=active` for the org's. |
| GET | `/products/{product}/hires/{ref_id}` | service |  | pazira | Read another product's hire; needs the person's grant to the reader. |
| POST | `/products/{product}/handoffs` | user or service |  | pazira | `{user_id?, file_id, purpose}`: send a file to another product's import page; `core.handoff.created`. |
| PUT | `/orgs/{org_id}/members/{user_id}/product-roles` | user |  | — | Owner/admin sets a member's roles in a product (manifest `roles`). |
| GET | `/orgs/{org_id}/members/{user_id}/product-roles` | user or service |  | — |  |
| POST | `/orgs/{org_id}/subscription` | user |  | — | Resana staff move an org to a plan; the plan's product is installed for the org. |
| GET | `/orgs/{org_id}/products` | user or service |  | — | Installed products: `{items: [{org_id, product, installed_at, installed_by, source}]}`; `source` is `org_created`, `owner`, `checkout`, `plan_change` or `subscription` (installed by migration 0013 from an active subscription). |
| PUT | `/orgs/{org_id}/products/{product}` | user (owner or admin) |  | — | Installs a registered product: `201` the first time, `200` after; `core.product.installed` and an audit entry. 404 for an unknown product. |
| DELETE | `/orgs/{org_id}/products/{product}` | user (owner or admin) |  | — | Uninstalls: the product's service token is refused (`403 org_not_installed`) from its very next call in the org; `core.product.uninstalled` and an audit entry. `204`, or `404` if it was not installed. |
| POST | `/checkout-sessions` | service | yes | niroo | Zarinpal checkout for a plan or item → `{id, url}`. |

### Notifications and messages

| Method | Path | Token | Idem. | Used by | Notes |
|---|---|---|---|---|---|
| POST | `/notifications` | service | yes | ahanroba, fori, kadr, moaref, pazira | Kadr: rendered `{user_ids, kind, title, body, link}`. Fori, Moaref, Pazira: `{recipient, template, data, channels, failover, connection_id, org_id, respect_quiet_hours}`. `recipient` is `{user_id}` or addresses (`email`, `phone`, `chat_id`) with an optional `ref`, the product's reference for someone without an account (`employee:pazira:emp_7`, at most 120 characters). Each e-mail, SMS or messenger part is the calling product's message (`X-Resana-Product` on e-mail), so `core.message.delivered` and `core.message.failed` go to that product, each naming the `notification_id` and the person as `recipient_ref` (`user:<id>` or the `ref`). With `failover: true` the channels other than `in_app` are tried in their order, one at a time: the first goes out and the rest wait as `standby`; when one fails for good (a hard bounce, retries used up, an opt-out, no bot connection), the next goes out, and once one is delivered the rest are `skipped`. Only when every channel has failed does `core.message.failed` come, once, for the last channel, with `attempts` listing each `{message_id, channel, reason}`. `connection_id` names the org's bot connection the `telegram` or `bale` part goes through, under the rule of `POST /messages`: a connection of that org (else 404) and of that messenger (else 422), and a chat that is the bot's own channel or one whose update Core delivered to the calling product, which takes the bot's updates (else `403 chat_not_reached`). Without `connection_id`, when the calling product takes a conversational bot (`messenger_bot`) of that messenger in the org, the part is not sent from another bot: it fails with reason `no_connection`. The answer is `{id, notification_id, accepted, deliveries}`. |
| GET | `/notifications` | user |  | pazira | The signed-in person's notifications across every org; naming an org (`X-Resana-Org` or `org_id`) narrows them to that org. `product` filter. |
| POST | `/notifications/read` | user |  | — |  |
| POST | `/messages` | service | yes | ahanroba, fori, kadr, moaref, niroo, pazira | Kadr `{channel, to, subject, body}`; Ahanroba `to: {email\|phone\|profile_id}` with `kind`, `ref`, `from_name`, `headers`, `contact_hashes`; Fori `{channel, chat_id, text, buttons}`; Niroo `{channel, to, text, buttons, priority}`. Quiet hours and suppressions apply. |
| GET | `/messages/{message_id}` | service |  | ahanroba | Status of an outgoing message, or the text of an inbound reply (`text`). |
| POST | `/inbound-addresses` | service |  | kadr | A reply-to mailbox for a `ref` (Kadr resume intake). |

#### Notification templates

A `template` names copy the product declares in its manifest (`notifications:`). Core renders it
in a sandboxed Jinja environment, in the recipient's language (`recipient.locale`, else the
person's own, else `CORE_DEFAULT_LOCALE`). The template reads:

- every key of `data`;
- `product`, the calling product;
- `org_name`, Core's name for the org of the call (`org_id`, `X-Resana-Org`), in the recipient's
  language. It takes the place of a `data.org_name`, which is used only when the call names no
  org.

Two filters print dates for the reader:

- `{{ reply_by | date }}`: a Jalali date in Persian (`۱۹ آذر ۱۴۰۵`), a Gregorian one in English
  (`December 10, 2026`).
- `{{ starts_at | datetime }}`: the same date and the time in the recipient's time zone (the
  person's own, else `CORE_TIME_ZONE`): `۱۷ آذر ۱۴۰۵، ۱۴:۰۰`, `December 8, 2026, 14:00`.

Values are ISO 8601 dates (`2026-12-10`) or date-times. A date-time without an offset is the
recipient's local time. A value that is not a date prints as it was sent.

### Files and documents

| Method | Path | Token | Idem. | Used by | Notes |
|---|---|---|---|---|---|
| POST | `/files` | user or service |  | fori, kadr, moaref, niroo, pazira | `name` (Kadr, Moaref) or `filename` (Fori, Pazira), `content_type`, `size`, `purpose?` → upload ticket; PUT the bytes to `upload_url`. `?for=service` (service tokens) puts `upload_url` on `CORE_INTERNAL_URL`. Scanned before use. |
| POST | `/files/direct` | user or service |  | — | Multipart upload in one call → `{file_id, scan}`. |
| POST | `/files/scan` | service |  | ahanroba | Scan bytes without storing them → `{verdict, signature, engine}`. |
| PUT | `/files/{file_id}/content` | none |  | — | Upload target of a ticket (signed `exp`/`sig`). |
| GET | `/files/{file_id}/content` | none |  | niroo | Signed link, or a service bearer token. |
| GET | `/files/{file_id}` | user or service |  | kadr, pazira | `{id, name, content_type, size, sha256, scan_status, source_encoding, ...}`. |
| GET | `/files/{file_id}/url` | user or service |  | fori, kadr, moaref, niroo, pazira | `?ttl=` signed download URL → `{url, ttl, for}`. `?for=browser` (default) signs it on `CORE_PUBLIC_URL`; `?for=service` (service tokens only, else 422) on `CORE_INTERNAL_URL`, for the product's own server to fetch. |
| GET | `/files/{file_id}/text` | user or service |  | moaref | A text file's content decoded to UTF-8 (no byte-order mark); `Resana-Source-Encoding` names what it was stored in. A view: the stored bytes do not change. |
| DELETE | `/files/{file_id}` | user or service |  | fori, kadr, moaref, niroo, pazira |  |
| POST | `/documents/parse` | user or service |  | ahanroba, fori, kadr, moaref, niroo, pazira | Resume/ID/contract text and fields; `core.document.parsed`. |
| POST | `/documents/render` | user or service | yes | fori, kadr, niroo, pazira | Kadr `{html, title}`; Niroo `{html, file_name}` (answers with the PDF); Fori, Moaref, Pazira `{template, data}` with a manifest template. `core.document.rendered`. |

Text files (`text/csv`, `text/plain`, `text/calendar`, `text/html`, `application/json`) may arrive
as UTF-8 (with or without a byte-order mark) or UTF-16 with a byte-order mark (Excel's "Unicode
Text"). A declared `text/csv` or `text/plain` file may also arrive in Windows-1256 (Excel's "CSV
(Comma delimited)" on Persian or Arabic Windows) if it reads as Persian or Arabic text. Latin-1 and
other code pages are refused with 415. Core records what a text file arrived in as
`source_encoding` (`utf-8`, `utf-8-sig`, `utf-16le`, `utf-16be`, `windows-1256`; `null` for binary
files) and **never changes the bytes it stores**: a file downloads byte for byte as it was
uploaded, a byte-order mark included, so `size` and `sha256` are the uploaded file's. The download
names the stored charset (`text/csv; charset=windows-1256`, `charset=utf-16`, `charset=utf-8`).
Readers decode: `/documents/parse` reads text in its `source_encoding`, and `GET
/files/{file_id}/text` gives any text file as UTF-8. Code page 1256 has no Persian yeh, so Excel's
1256 files carry the Arabic yeh (U+064A) and Core keeps it as it is.

Signed file links name an origin; the signature does not depend on it. Links for people's browsers
are on `CORE_PUBLIC_URL`. A product's server inside the cluster or compose network often cannot
reach that origin, so it asks with `?for=service` and gets the link on `CORE_INTERNAL_URL`
(compose: `http://core:8080`; the Helm chart: the API Service; unset: `CORE_PUBLIC_URL`). Never
hand a `for=service` link to a browser.

### Marketplace, hires and hand-offs

| Method | Path | Token | Idem. | Used by | Notes |
|---|---|---|---|---|---|
| POST | `/jobs` | service |  | kadr, moaref | Publish a job to the Resana marketplace; `core.job.published`. Only verified companies (403 `company_not_verified`); a closed org answers 409 `org_closed`. Answers `{id, status, url, published_at}`. |
| GET | `/jobs/{job_id}` | service |  | moaref | The calling product's own job, whatever its status (`external_id`, `status`, full salary, `questions`, `closed_at`), in an org that installed it; or the board's public fields of any job open on the board (`title`, `title_en`, descriptions, `city`, `org_name`, `remote_type`, `employment_type`, `seniority`, `skills`, the salary if shown, `published_at`, `url`). Any other job answers 404. `core.jobs:read` (`core.jobs:write` includes it). |
| PATCH | `/jobs/{job_id}` | service |  | kadr | Update, pause, republish or close; `core.job.updated` (an edit or a pause), `core.job.published` (paused back to published) or `core.job.closed`. On a closed org only `{"status": "closed"}` is accepted (a no-op if the job is closed already); publishing, pausing or editing answers 409 `org_closed`. |
| GET | `/applications/{application_id}` | service |  | kadr | A marketplace application to one of the product's jobs. |
| POST | `/applications/{application_id}/status` | service |  | — | Status back to the applicant; `core.application.status_changed`. |
| PUT | `/hires/{ref_id}` | service |  | — | Record a hire made in the calling product (`name`, `position_title`, `start_date`, `resana_user_id`, `consent_grant_id`, …); `core.hire.recorded`. |
| GET | `/handoffs/{handoff_id}` | user or service |  | — | The receiving product claims a hand-off. |
| POST | `/applications` | service | yes | moaref | Moaref hands a consented referral to the organization's application pipeline; `core.application.created`. Only a published job takes one: a paused or closed job answers 409 `job_not_open` (with `job_status`). |
| GET | `/search/jobs` | user or service |  | niroo | Open marketplace jobs; `fields=salary` adds the published range. A closed org's jobs never appear (nor on the board, a job page or the company page, which answer 404). |

### Outreach

| Method | Path | Token | Idem. | Used by | Notes |
|---|---|---|---|---|---|
| POST | `/sequences` | service | yes | ahanroba | Multi-step e-mail/SMS outreach with its enrollments → `{id, sequence_id, status, enrollments: [{ref, enrollment_id}]}`. Replies stop an enrollment. |
| GET | `/sequences/{sequence_id}` | service |  | — |  |
| PATCH | `/sequences/{sequence_id}` | service |  | ahanroba | Pause, resume or edit steps. |
| POST | `/sequences/{sequence_id}/enrollments/{enrollment_id}/stop` | service |  | ahanroba |  |
| POST | `/sequences/{sequence_id}/enrollments/{enrollment_id}/resume` | service |  | ahanroba |  |
| POST | `/suppressions` | service |  | ahanroba | `{contact_hash or contact_hashes, channel?, reason}` → `{suppressed, org_id, contact_hashes}`; stops enrollments that reach them. |
| POST | `/skills/normalize` | service |  | ahanroba | Map free-text skills to the Resana skill list. |

### Talent network

| Method | Path | Token | Idem. | Used by | Notes |
|---|---|---|---|---|---|
| GET | `/search/talent` | service |  | ahanroba | Opt-in talent network search (visible fields only). |
| GET | `/profiles/{profile_id}` | service |  | ahanroba | A network profile as its owner lets this org see it. |
| GET | `/me/network-profile` | user |  | — |  |
| PUT | `/me/network-profile` | user |  | — | The person's opt-in profile and visible fields. |
| DELETE | `/me/network-profile` | user |  | — |  |
| GET | `/me/contact-requests` | user |  | — |  |
| POST | `/me/contact-requests/{request_id}/decision` | user |  | — | `{decision}` `accept` or `decline`; accepting grants the org contact. |

### Integrations, calendar and webhooks

| Method | Path | Token | Idem. | Used by | Notes |
|---|---|---|---|---|---|
| GET | `/connections` | user or service |  | ahanroba, fori, kadr | Connected calendars and messengers of the person or org. |
| POST | `/connections` | user |  | kadr | `{provider, bot_token, channel}` connects a channel the bot posts to (`kind: messenger_channel`, the default; checked with `getMe`, `getChat`, `getChatMember`). `{provider, bot_token, kind: "messenger_bot"}` connects a bot that converses and has no channel (Telegram or Bale; checked with `getMe` only); only a product that declares `messenger.hook_url` connects one, else 422 `messenger_hook_required`. A product whose manifest declares `messenger.hook_url` takes the bot's updates (below). |
| DELETE | `/connections/{connection_id}` | user |  | kadr |  |
| POST | `/connectors/calendar/free_busy` | service |  | fori, kadr, niroo | Busy slots across connected calendars. |
| POST | `/connectors/{connection_id}/messages` | service | yes | fori, kadr, niroo | Post to the channel of a connected Telegram/Bale bot (409 `not_a_channel` for a `messenger_bot`). |
| POST | `/connectors/{connection_id}/replies` | service | yes | moaref | A bot's reply to one chat, `{chat_id \| update_id, text, reply_to?, buttons? \| keyboard? \| remove_keyboard?}` → 202 `{message_id, status, chat_id}`. Only to a chat that wrote to the bot (Bot updates, Conversations). |
| POST | `/connectors/{connection_id}/callback-answers` | service |  | moaref | `{callback_query_id, text?, show_alert?, cache_time?}` answers a button press (`answerCallbackQuery`) the product took. |
| POST | `/connectors/{provider}/{action}` | service | yes | fori, kadr, niroo | Calendar events, meeting links and other provider actions. |
| POST | `/messenger/hook/ping` | user or service |  | moaref | A test delivery `{type: "ping"}` to a product's bot hook → 202 `{id, product, org_id, status}` (Bot updates, Ping). |
| GET | `/messenger/hook/pings/{ping_id}` | user or service |  | moaref | How the ping went: `status` (`pending`, `delivered`, `dead`), `attempts`, `response_status`, `error`. |
| GET | `/webhooks` | user or service |  | fori | Fori's alias of `/webhook-subscriptions`. |
| GET | `/webhook-subscriptions` | user or service |  | kadr, moaref, pazira |  |
| POST | `/webhooks` | user or service |  | fori |  |
| POST | `/webhook-subscriptions` | user or service |  | kadr, moaref, pazira | `{url, events, description?}`; deliveries signed with `Resana-Signature`. |
| PATCH | `/webhooks/{sub_id}` | user or service |  | — |  |
| PATCH | `/webhook-subscriptions/{sub_id}` | user or service |  | moaref, pazira |  |
| DELETE | `/webhooks/{sub_id}` | user or service |  | fori |  |
| DELETE | `/webhook-subscriptions/{sub_id}` | user or service |  | kadr, moaref, pazira |  |
| POST | `/webhooks/{sub_id}/test` | user or service |  | fori |  |
| POST | `/webhook-subscriptions/{sub_id}/test` | user or service |  | kadr, moaref, pazira |  |
| POST | `/webhook-subscriptions/{sub_id}/rotate-secret` | user or service |  | moaref, pazira |  |
| GET | `/webhook-subscriptions/{sub_id}/deliveries` | user or service |  | kadr, moaref, pazira |  |
| GET | `/calendar/availability` | user |  | — | The person's working hours for scheduling. |
| PUT | `/calendar/availability` | user |  | — |  |

#### Bot updates

A product that declares a bot hook in its manifest receives the updates of the Telegram and Bale
bots it connects through `POST /connections`:

```yaml
messenger:
  hook_url: ${FORI_BOT_URL:-http://fori-bot:8000}/resana/updates
```

- **How Core gets them.** `CORE_MESSENGER_UPDATES` chooses per provider (default
  `{"telegram": "webhook", "bale": "poll"}`). *Webhook*: when the connection is created Core
  calls `setWebhook` with `{CORE_PUBLIC_URL}/webhooks/messengers/{connection_id}` and a random
  `secret_token`, and keeps only its SHA-256. Telegram's requests must carry it in
  `X-Telegram-Bot-Api-Secret-Token`; a wrong or missing secret, or an unknown or revoked
  connection, gets 401 `invalid_secret_token`. Telegram calls only https URLs, so where
  `CORE_PUBLIC_URL` is not https Core polls instead. *Poll*: Core calls `deleteWebhook`, and the
  scheduler's `messenger_poll` job long-polls `getUpdates` (`CORE_MESSENGER_POLL_TIMEOUT_SECONDS`)
  from the connection's offset. The scheduler has one leader, so each bot has one poller. Bale
  polls by default because whether Bale sends the secret header back is not verified.
- **Once per update.** Core stores each update once per `(connection_id, update_id)`, in the same
  transaction as `core.messenger.update_received`. A resent or replayed update is answered 200
  (`{"ok": true, "duplicate": true}`) and is not stored or delivered again.
- **Delivery.** The worker POSTs JSON to `hook_url`, at least once:
  `{type: "update", id, connection_id, org_id, provider, update_id, update}`, where `update` is
  the provider's Update object as sent. It adds the headers `Resana-Event` (`update`),
  `Resana-Delivery` (the `id`) and `Resana-Update-Id`, and `Authorization: Bearer <JWT>` signed
  by Core. The JWT's header has `typ: resana-hook+jwt`. Its claims are `iss` (Core's issuer),
  `aud` (your product id), `sub: resana-core`, `token_type: messenger_update`,
  `purpose: messenger.update`, `type` (`update`), `org_id`, `connection_id`, `update_id`,
  `delivery_id`, `body_sha256` (hex SHA-256 of the exact body) and `jti`, with
  `CORE_MESSENGER_HOOK_TOKEN_TTL` (300 s). The hook MUST:
  - verify the JWT against `/.well-known/jwks.json` with `iss`, `aud` and `typ`;
  - compare `body_sha256` with the body it received;
  - act on the body's `type`: `update`, or `ping` (below); ignore a type it does not know;
  - dedupe on `(connection_id, update_id)`;
  - answer 2xx once it has the update.

  Your API MUST refuse a token whose `typ` is `resana-hook+jwt`: it is not an access token and
  carries no scope. Updates are not strictly ordered across retries, so sort by `update_id` if
  order matters.
- **Retries and dead letters.** A non-2xx answer or a network error is retried on the webhook
  backoff (1 min, 5 min, 15 min, 1 h, 3 h, 6 h, 12 h). After the last attempt, after
  `CORE_WEBHOOK_MAX_AGE_HOURS`, or at once when the product declares no hook or is no longer
  installed in the org, the update is dead-lettered and `core.messenger.update_dead_lettered`
  goes out. A delivered update's content is cleared at once. Delivered and dead-lettered rows
  are deleted after `CORE_MESSENGER_UPDATE_RETENTION_DAYS` (7).
- **Not verified here.** `setWebhook`, `deleteWebhook` and `getUpdates` against the live Telegram
  and Bale APIs need a real bot token, which the test suite does not have. The suite tests the
  webhook by posting a real Telegram Update with the secret header to Core's endpoint, and checks
  that the test product's process receives the signed update once. Against the live Bot API it
  covers only Telegram refusing a revoked token: registering answers 422
  `connection_invalid_token`, and polling marks the connection `error` and sends
  `core.connection.failed`.
- **One taker per bot.** A bot has one webhook and one `getUpdates` reader. If another live
  connection already takes a bot's updates, connecting it as a `messenger_bot` answers 409
  `bot_in_use`, and a channel connection with it only posts.
- **Ping.** `POST /messenger/hook/ping` asks Core for a test delivery to a product's hook, as
  GitHub's ping webhook does, so the product can check its hook against Core itself. The
  product's own service token pings its own hook; an owner or admin of an org that installed the
  product pings it with `{product}` (a person's token from the product's own client may leave it
  out). The worker posts `{type: "ping", id, org_id, product}` with the same JWT (`purpose:
  messenger.update`, `type: ping`, `body_sha256`, no `connection_id` or `update_id`) and the
  header `Resana-Event: ping`. The body is Core's own: whatever the caller sends, a ping never
  carries an update, a chat or a connection, and it opens no chat for replies. A ping is tried
  once, is not retried or dead-lettered, and sends no event; `GET
  /messenger/hook/pings/{ping_id}` tells how it went (`delivered` with `response_status`, or
  `dead` with `error`, for example `HTTP 503`). Each ping is audited
  (`messenger.hook_pinged`) and limited to `CORE_MESSENGER_PING_PER_MINUTE` (5) per org and
  product, else 429 `rate_limited` with `retry_after`. A product with no hook answers 409
  `no_hook`; a product the org has not installed answers 404.

#### Conversations

A `messenger_bot` connection (or a channel connection whose updates a product takes) lets that
product talk with the people who write to the bot.

- **Who may be written to.** Only the product the connection hands its updates to, only in the
  connection's org, and only to a chat whose update Core delivered to that product through that
  connection (Core records the chat when the delivery succeeds). Any other chat answers 403
  `chat_not_reached`; another product, org or connection answers 404. `POST /messages` naming
  the connection (`connection_id`) follows the same rule, apart from the connection's own
  channel. A product cannot write to arbitrary chats through a connected bot.
- **Replies.** `POST /connectors/{connection_id}/replies` with `chat_id`, or with the
  `update_id` of a delivered update (its chat), and `text` (1 to 4096 characters). `reply_to` is
  the chat's `message_id` the reply answers. The reply is queued as a message (`kind:
  bot_reply`) and sent by the messages worker with its retries; `GET /messages/{message_id}`
  tells how it went. A permanent refusal fails the message with the provider's own error and
  sends `core.message.failed`. A revoked token also marks the connection `error` and sends
  `core.connection.failed` once. A person who blocked the bot fails only that message.
- **Buttons.** One of:
  - `buttons`: an inline keyboard, rows of `{text, callback_data}` or `{text, url}`.
    `callback_data` is 1 to 64 bytes of UTF-8 (Telegram's limit: 32 Persian letters), and a
    press comes back as a `callback_query` update. `url` is an http, https or `tg://` link.
  - `keyboard`: a one-time reply keyboard, rows of `{text}` or `{text, request_contact: true}`
    (asks for the person's phone number; private chats only, else 422).
  - `remove_keyboard: true`: removes a reply keyboard.

  A button's text is 1 to 64 characters, a row has at most 8 buttons and a keyboard at most 100
  (Core's caps). A keyboard Telegram would refuse is a 422 naming the `field` (for example
  `buttons[0][1].callback_data`), before anything is queued.
- **Button presses.** `POST /connectors/{connection_id}/callback-answers` answers a press at once
  (Telegram expects an answer within seconds): `text` (up to 200 characters) as a notice, or an
  alert with `show_alert`. Only a `callback_query_id` Core delivered to the product through this
  connection, else 404 `callback_not_found`. A provider refusal answers 422
  `provider_<reason>` (502 when worth retrying).
- **Not verified here.** A bot accepting replies, keyboards and answers needs a real bot token.
  Against the live Telegram API the suite covers a revoked token: connecting a `messenger_bot`
  answers 422 `connection_invalid_token`, answering a press answers 422
  `provider_invalid_token`, and a queued reply fails with Telegram's `Unauthorized`. Bale's API
  is not reachable from the test network.

### Reference data and audit

| Method | Path | Token | Idem. | Used by | Notes |
|---|---|---|---|---|---|
| GET | `/reference/holidays` | user or service |  | kadr, niroo, pazira | Iranian public holidays, Gregorian or Jalali `year`. |
| POST | `/audit/events` | service |  | kadr | One audit event into the org's hash chain. |
| GET | `/audit/events` | user or service |  | — | The org's audit trail (admins). |
| GET | `/reference/labor-law/packs` | user or service |  | pazira | Newest effective labor-law pack (`?year` Jalali, `as_of`); 404 when none applies. |
| GET | `/reference/labor-law/packs/{version}` | user or service |  | — |  |
| POST | `/reference/labor-law/packs` | user |  | — | Staff publish a reviewed pack `{year, effective_from, source_ref, reviewed_by, values}`; `core.reference.released`. |
| POST | `/audit` | service |  | ahanroba | Batch of up to `CORE_AUDIT_BATCH_MAX` events. |

### AI layer (owned by core-ai)

The README's [AI layer](../README.md#ai-layer) section explains the design, and
[`docs/adr/ai-layer`](adr/ai-layer) records the decisions. Every model call is routed by Core over
free OpenRouter models by default (`CORE_AI_FREE_MODELS_ONLY`), with personal values masked before
they leave, and is metered against the org × product budget of the plan (402 `ai_budget_exceeded`
and `core.ai.budget_exceeded` when it runs out).

**Models**

| Method | Path | Token | Idem. | Used by | Notes |
|---|---|---|---|---|---|
| PUT | `/ai/prompts/{prompt_id}` | service |  | — |  |
| GET | `/ai/prompts/{prompt_id}` | service |  | — |  |
| POST | `/ai/chat/completions` | user or service |  | ahanroba, kadr, niroo | Every product shape of `/ai/chat/completions`. With `prompt_id` a registered prompt runs: `input` (Kadr) or `variables` (Ahanroba) fill its template and `messages` (Niroo) follow it. Without it the call is a raw chat over `messages` routed by `route` or `model`, like the OpenAI-compatible endpoint. |
| POST | `/ai/openai/v1/chat/completions` | user or service |  | — | OpenAI Chat Completions, routed: `model` is a route (`fast`, `smart`, …) or a model id. |
| GET | `/ai/openai/v1/models` | user or service |  | — |  |
| POST | `/ai/completions` | service |  | fori | Fori: `{"prompt": "fori.polish_text", "input": {...}}` runs `prompts/fori/polish_text`. `output` is the prompt's `text` (or `output`) field when its schema has one, otherwise the whole structured output. |
| POST | `/ai/embeddings` | user or service |  | ahanroba |  |
| POST | `/ai/rerank` | user or service |  | ahanroba | Order documents by relevance: embedding cosine when an embedding model answers, BM25 otherwise (`method` says which). |
| POST | `/ai/audio/transcriptions` | user or service |  | fori, niroo | Speech to text. |
| POST | `/match/score` | user or service |  | ahanroba, kadr, niroo | Niroo `{criteria, text}` or Ahanroba `{requirements: {must_have, nice_to_have}, candidate}` → evidence-based score. |

**Policy and approvals.** Every action has a class: `read`, `write`, `outward` (reaches someone
outside the org: a mail, an offer, a post) or `critical` (money, contracts, deletion). The class is
the stricter of the one the product's manifest declares for the tool and the one the caller names.
An agent acts under an autonomy mode (`observe`, `suggest`, `act_with_approval`,
`autonomous_within_limits`) with daily caps per class. `critical` actions always wait for a
person. `outward` actions wait for one too, unless a person (signed in again, see
`/agents/autonomy-profiles`) set `autonomous_within_limits` and the daily outward cap has room.
`write` waits under `suggest` or once its daily cap is used up, and `observe` only reads. A person whose account is disabled or erased gets
nothing done in their name: `deny` from policy, 422 for a new approval, 409 for a message to a run.

| Method | Path | Token | Idem. | Used by | Notes |
|---|---|---|---|---|---|
| POST | `/policies/check` | user or service |  | fori, moaref, niroo, pazira | `{agent, action: "<product>.<tool>" (or product + tool), subject: "user:<id>" (or on_behalf_of), tool_class (or Niroo's class), profile?}` → `{decision: allow \| approval \| deny, reason, autonomy, tool_class, approval_id?}`. A product checks only its own actions. An earlier approved approval leaves a one-shot grant that the next matching check uses. |
| POST | `/approvals` | user or service | yes (header or `idempotency_key`) | ahanroba, moaref, niroo, pazira | The union of the products' shapes: `action` or `tool` (or `kind`), `tool_class`/`class`, `subject`/`on_behalf_of`, `title`, `summary` (text or `{en, fa}`), `payload`, `editable` (the fields a decider may change), `approver_ids` or `approver_role`/`required_role`, `review_url`, `callback_ref`, `run_id`, `expires_at`. 201 when created, 200 for a replay. Deciders are notified; `core.approval.requested`. |
| GET | `/approvals` | user or service |  | ahanroba | `status`, `product`, `subject`, `agent`, `run_id`, `limit`. A service sees its product's approvals; a person sees those they may decide (`can_decide`), those for them and those they asked for. |
| GET | `/approvals/{approval_id}` | user or service |  | — | Same visibility as the list; others get 404. |
| POST | `/approvals/{approval_id}/decision` | user or service |  | ahanroba, niroo | `{decision: approve \| reject \| request_changes, edits?, note?}`. A service decides only for a person it verified (`on_behalf_of: usr_…`, Niroo's bot buttons); an agent token never decides. Nobody decides their own request. 409 once decided. `core.approval.decided`; a Core run waiting on it is queued again with the edited payload. |
| PUT, POST | `/approvals/{approval_id}/outcome` | service |  | — | What happened after the approval: `{status, result?}`. |

**Agent runs.** Core runs its own agents (`executor: core`, like `resana.hire_copilot`) in the
`agents` role. Products whose agents run in their own code register runs and report them here, so a
person sees every agent in one place.

| Method | Path | Token | Idem. | Used by | Notes |
|---|---|---|---|---|---|
| GET | `/agents/definitions` | user or service |  | — | Agents, their tools, autonomy and playbooks (`?locale=en\|fa`). |
| POST | `/agents/runs` | user or service | yes (header or `idempotency_key`) | ahanroba, niroo | A person starts a Core agent for themselves: `{agent, message? \| goal? \| playbook + inputs?, title?, autonomy?, budget?}`. A service registers a run of its own agent (`agent` or Ahanroba's `kind`, `subject_ref`, `status`, `on_behalf_of`/`requested_by`, a member of the org). 201, or 200 for a replay. |
| GET | `/agents/runs` | user or service |  | — | `status`, `agent`, `limit`. Owners and admins see the org's runs, others their own; a service sees its product's. |
| GET | `/agents/runs/{run_id}` | user or service |  | — | The run with `pending_approvals`, `trace_id` (its OpenTelemetry trace) and, unless `steps=false`, `step_list`. |
| PATCH | `/agents/runs/{run_id}` | service |  | ahanroba | A product reports its run: `status`, `output`, `error`, `usage`, `title`, `reason`. A terminal status emits `core.agent.run_completed`. |
| POST | `/agents/runs/{run_id}/cancel` | user or service |  | — | Stops the run at its next step. |
| POST | `/agents/runs/{run_id}/messages` | user or service |  | — | `{content}` continues a conversation (a finished Core run is queued again); 409 once the run was cancelled or the person is gone. |
| GET | `/agents/runs/{run_id}/steps` | user or service |  | — | Steps after `?after=<seq>`, with the run's `status`. |
| GET | `/agents/runs/{run_id}/stream` | user or service |  | — | Server-sent events: `step` (id = seq) until the run ends or waits for a person, then `end`. Resumes from `Last-Event-ID`. |
| GET | `/agents/ledger` | user or service |  | — | Every action an agent took, with masked input and output, class, reason, approval and cost (`run_id`, `agent`, `limit`). |
| POST | `/agents/ledger` | service |  | ahanroba | One entry or `{entries: [...]}` (up to 500) of the product's own actions. |
| GET | `/agents/memory` | user or service |  | niroo | What agents remember: a person reads their own; a service reads its agents' memory of `subject` or of the org. `agent`, `q`. |
| PUT, POST | `/agents/memory` | user or service |  | niroo | `{agent, key, value, subject?, scope: me \| org}`. Org-wide memory is for owners and admins. |
| DELETE | `/agents/memory/{item_id}` | user or service |  | niroo | People delete what agents remember about them; a product deletes only its agents' org-wide items. |
| GET | `/agents/autonomy-profiles` | user or service |  | — | The org's and the person's profiles, the default mode and caps, and the modes. |
| PUT | `/agents/autonomy-profiles/{agent}` | user (signed in within `CORE_AGENTS_STEP_UP_SECONDS`) |  | — | `{mode, caps, scope: me \| org}`; otherwise 401 `step_up_required` with `max_age`. Org scope is for owners and admins. |

**MCP gateway.** `POST /mcp` (outside `/platform/v1`) is a stateless streamable-HTTP MCP server.
It lists Core's tools and the tools of every product active for the org, named
`<product>.<tool>`, and calls them through policy, approvals and the ledger. Its token is a user
token (a person, or an agent client acting for one) whose audience includes
`{CORE_PUBLIC_URL}/mcp`: clients ask for it with the RFC 8707 `resource` parameter after RFC 7591
registration and the code flow with PKCE. Without one it answers 401 with `WWW-Authenticate:
Bearer resource_metadata=…`, which points to `/.well-known/oauth-protected-resource` (RFC 9728).
The org is `X-Resana-Org`, else the person's first org. Core calls a product's own `/mcp` with an
RFC 8693-exchanged token for that product only (`token_type: exchanged`, `org_id`, the person as
`sub`, `act: {sub: resana-core, run, agent}`) and an idempotency key per call. A tool's class comes
from the manifest, else from its MCP annotations; Core's tools carry the annotations of their class. `core.run_code` is `read` without network
and `outward` (approval first) when it asks for `egress`.

**Sandboxes.** `CORE_SANDBOX_PROVIDER` is `disabled`, `docker` or `opensandbox`. A sandbox has no
network unless `egress` names hosts within `CORE_SANDBOX_EGRESS_ALLOW` (an agent token may not ask
here; it uses `core.run_code`). Each org has at most `CORE_SANDBOX_MAX_PER_ORG` live sandboxes and
`CORE_SANDBOX_MONTHLY_SECONDS` a month. A sandbox is seen by whoever created it, by its product's
service and by the org's owners and admins.

| Method | Path | Token | Idem. | Used by | Notes |
|---|---|---|---|---|---|
| POST | `/sandboxes` | user or service |  | — | `{image?, ttl_seconds?, env?, limits?: {cpus, memory_mb, pids, disk_mb}, egress?}` → 201. |
| GET | `/sandboxes` | user or service |  | — | The caller's live sandboxes. |
| GET | `/sandboxes/{sandbox_id}` | user or service |  | — |  |
| POST | `/sandboxes/run` | user or service |  | — | One shot: `{code (python \| shell) or command, files?, outputs?, timeout_seconds?, env?, image?, egress?}` → `{sandbox_id, exit_code, stdout, stderr, …, outputs}` with the files named in `outputs`; the sandbox is gone afterwards. |
| POST | `/sandboxes/{sandbox_id}/exec` | user or service |  | — | `{command, timeout_seconds?, env?, cwd?}`. |
| PUT | `/sandboxes/{sandbox_id}/files` | user or service |  | — | `{path, content, encoding: utf-8 \| base64}` or `{files: [...]}`. |
| GET | `/sandboxes/{sandbox_id}/files` | user or service |  | — | `?path=` → `{path, size, encoding, content}`: UTF-8 text, or base64 for binary files. |
| DELETE | `/sandboxes/{sandbox_id}` | user or service |  | — | Stops it. |

**Hire Copilot.** `/copilot` is a Core page, not an API: an OIDC client of this Core
(`CORE_COPILOT_CLIENT_ID`, public, code flow with PKCE, redirect `/copilot/callback`) that starts
Core agents, streams their steps and shows approval cards with the editable fields. It uses the
routes above with the person's own token.

## Scopes

Every Platform API route and every Core MCP tool needs OAuth scopes, for user and service tokens
alike. `src/resana_core/scopes.py` holds the one table below: `deps.caller` enforces it, the MCP
gateway enforces the tool column, `/openapi.json` publishes it (an `oauth2` security scheme and
each operation's `security`), and `tests/integration/test_scopes.py` walks the app's routes so no
`/platform/v1` route ships without an entry.

- **Names.** `core.<resource>:<action>`. `:write` includes `:read` of the same resource.
- **Refusal.** A token without a route's scopes gets `403 insufficient_scope` with
  `WWW-Authenticate: Bearer error="insufficient_scope", scope="<the route's scopes>"` and `scope`
  in the problem body. Over MCP, a Core tool answers a tool error (`isError`) whose content is
  `{status: denied, error: insufficient_scope, scope}`, and `tools/list` leaves out the Core tools
  the token may not call.
- **Granting.** A manifest client lists Core scopes by name in its `scopes` (a pattern such as
  `core.*` lists none; an unknown `core.` name is a manifest error). Those are the client's default
  scopes: a token request that names no `core.*` scope, or asks for `platform`, gets all of them;
  a request that names some gets exactly those it may hold. Staff-only scopes (`core.admin`) are
  never defaults: a staff member's request must name them, and Core drops them for anyone else.
  Third-party and agent clients (dynamic registration) may hold only the Core tools' scopes,
  which `/.well-known/oauth-protected-resource/mcp` lists in `scopes_supported`. `CORE_CLIENTS`
  entries take a `scopes` list the same way; the Copilot's client lists the Core tools' scopes.
- **Agent runs.** A run keeps the scopes of the token that started it and may call only the Core
  tools those cover.
- **Signed links.** `GET /files/{file_id}/content` takes a signed link instead of a token; with a
  bearer token it needs `core.files:read`. `PUT /files/{file_id}/content`, `GET /plans` and
  `GET /products/{product_id}` take no token.

| Scope | Grants |
|---|---|
| `core.me:read` | Read your Resana account; خواندن حساب رسانای شما (agent clients may hold it) |
| `core.me:write` | Change your Resana account; تغییر حساب رسانای شما |
| `core.people:read` | Read people's account details; خواندن مشخصات حساب افراد |
| `core.orgs:read` | Read your organizations and their members; خواندن سازمان‌ها و اعضای آن‌ها |
| `core.orgs:write` | Create and manage your organizations; ساختن و مدیریت سازمان‌های شما |
| `core.admin` | Resana staff administration; مدیریت کارکنان رسانا (staff only) |
| `core.authz:read` | Check permissions; بررسی دسترسی‌ها |
| `core.authz:write` | Record permission relations; ثبت روابط دسترسی |
| `core.otp:write` | Send and check one-time codes; ارسال و بررسی کدهای یک‌بارمصرف |
| `core.grants:read` | Check consent grants; بررسی رضایت‌نامه‌ها |
| `core.grants:write` | Record and revoke consent grants; ثبت و لغو رضایت‌نامه‌ها |
| `core.dsr:write` | Report the results of data requests; گزارش نتیجهٔ درخواست‌های داده |
| `core.billing:read` | Read plans and entitlements; خواندن طرح‌ها و سهمیه‌ها |
| `core.billing:write` | Report usage and start payments; ثبت مصرف و شروع پرداخت |
| `core.products:read` | Read the product catalog; خواندن فهرست محصولات (agent clients may hold it) |
| `core.products:write` | Register a product; ثبت محصول |
| `core.notifications:read` | Read your notifications; خواندن اعلان‌های شما |
| `core.notifications:write` | Send notifications; ارسال اعلان |
| `core.messages:read` | Read message status and replies; خواندن وضعیت و پاسخ پیام‌ها |
| `core.messages:write` | Send email and SMS; ارسال ایمیل و پیامک |
| `core.files:read` | Read files; خواندن فایل‌ها |
| `core.files:write` | Upload and delete files; بارگذاری و حذف فایل‌ها |
| `core.documents:use` | Read and render documents; خواندن و ساختن سندها |
| `core.ai:use` | Use Resana's AI models; استفاده از مدل‌های هوش مصنوعی رسانا (agent clients may hold it) |
| `core.ai:read` | Read registered prompts; خواندن پرامپت‌های ثبت‌شده |
| `core.ai:write` | Register prompts; ثبت پرامپت |
| `core.approvals:read` | Read approval requests; خواندن درخواست‌های تأیید (agent clients may hold it) |
| `core.approvals:write` | Ask for and decide approvals; درخواست و تصمیم دربارهٔ تأییدها (agent clients may hold it) |
| `core.agents:read` | Read agent runs; خواندن اجراهای عامل‌ها (agent clients may hold it) |
| `core.agents:write` | Start and steer agent runs; شروع و هدایت اجرای عامل‌ها (agent clients may hold it) |
| `core.sandboxes:read` | Read sandboxes; خواندن سندباکس‌ها |
| `core.sandboxes:write` | Run code in sandboxes; اجرای کد در سندباکس‌ها (agent clients may hold it) |
| `core.connections:read` | Read connected accounts; خواندن حساب‌های متصل |
| `core.connections:write` | Connect and disconnect accounts; اتصال و قطع حساب‌ها |
| `core.connectors:use` | Act through connected accounts; اقدام از طریق حساب‌های متصل |
| `core.webhooks:read` | Read webhook subscriptions; خواندن اشتراک‌های وب‌هوک |
| `core.webhooks:write` | Manage webhook subscriptions; مدیریت اشتراک‌های وب‌هوک |
| `core.jobs:read` | Search and read marketplace jobs; جست‌وجو و خواندن آگهی‌های بازار کار (agent clients may hold it) |
| `core.jobs:write` | Publish and close marketplace jobs; انتشار و بستن آگهی‌های بازار کار |
| `core.applications:read` | Read job applications; خواندن درخواست‌های شغلی |
| `core.applications:write` | Send and update job applications; ارسال و به‌روزرسانی درخواست‌های شغلی |
| `core.hires:read` | Read hires another product recorded; خواندن استخدام‌های ثبت‌شده |
| `core.hires:write` | Record hires; ثبت استخدام |
| `core.handoffs:read` | Claim hand-offs; دریافت انتقال‌ها |
| `core.handoffs:write` | Hand files to another product; انتقال فایل به محصول دیگر |
| `core.outreach:read` | Read outreach sequences; خواندن توالی‌های تماس |
| `core.outreach:write` | Run outreach sequences; اجرای توالی‌های تماس |
| `core.talent:read` | Search the talent network; جست‌وجوی شبکهٔ استعدادها (agent clients may hold it) |
| `core.calendar:read` | Read your availability; خواندن زمان‌های آزاد شما |
| `core.calendar:write` | Change your availability; تغییر زمان‌های آزاد شما |
| `core.reference:read` | Read reference data; خواندن داده‌های مرجع |
| `core.audit:read` | Read the audit trail; خواندن رد ممیزی |
| `core.audit:write` | Write to the audit trail; ثبت در رد ممیزی |

| Core MCP tool | Scope |
|---|---|
| `core.whoami` | `core.me:read` |
| `core.list_products` | `core.products:read` |
| `core.search_jobs` | `core.jobs:read` |
| `core.search_talent` | `core.talent:read` |
| `core.get_profile` | `core.talent:read` |
| `core.match_score` | `core.ai:use` |
| `core.request_approval` | `core.approvals:write` |
| `core.list_approvals` | `core.approvals:read` |
| `core.start_agent_run` | `core.agents:write` |
| `core.get_agent_run` | `core.agents:read` |
| `core.remember` | `core.agents:write` |
| `core.recall` | `core.agents:read` |
| `core.run_code` | `core.sandboxes:write` |

Routes under `/platform/v1` (the token must hold every scope listed; "none" takes no token):

| Method | Path | Scopes |
|---|---|---|
| GET | `/me` | `core.me:read` |
| GET | `/me/orgs` | `core.me:read` |
| POST | `/me/phone` | `core.me:write` |
| POST | `/me/phone/verify` | `core.me:write` |
| POST | `/me/dsr` | `core.me:write` |
| GET | `/me/dsr` | `core.me:read` |
| POST | `/me/dsr/{dsr_id}/cancel` | `core.me:write` |
| GET | `/me/network-profile` | `core.me:read` |
| PUT | `/me/network-profile` | `core.me:write` |
| DELETE | `/me/network-profile` | `core.me:write` |
| GET | `/me/contact-requests` | `core.me:read` |
| POST | `/me/contact-requests/{request_id}/decision` | `core.me:write` |
| POST | `/orgs` | `core.orgs:write` |
| GET | `/users/{user_id}` | `core.people:read` |
| GET | `/orgs/{org_id}` | `core.orgs:read` |
| GET | `/orgs/{org_id}/members` | `core.orgs:read` |
| POST | `/orgs/{org_id}/invitations` | `core.orgs:write` |
| DELETE | `/orgs/{org_id}/invitations/{invitation_id}` | `core.orgs:write` |
| PATCH | `/orgs/{org_id}/members/{user_id}` | `core.orgs:write` |
| DELETE | `/orgs/{org_id}/members/{user_id}` | `core.orgs:write` |
| POST | `/orgs/{org_id}/close` | `core.orgs:write` |
| POST | `/orgs/{org_id}/verification` | `core.orgs:write` |
| GET | `/orgs/{org_id}/verification` | `core.orgs:read` |
| GET | `/orgs/{org_id}/products` | `core.orgs:read` |
| PUT | `/orgs/{org_id}/products/{product}` | `core.orgs:write` |
| DELETE | `/orgs/{org_id}/products/{product}` | `core.orgs:write` |
| PUT | `/orgs/{org_id}/members/{user_id}/product-roles` | `core.orgs:write` |
| GET | `/orgs/{org_id}/members/{user_id}/product-roles` | `core.orgs:read` |
| POST | `/admin/orgs/{org_id}/verification` | `core.admin` |
| POST | `/orgs/{org_id}/subscription` | `core.admin` |
| POST | `/authz/check` | `core.authz:read` |
| POST | `/authz/relations` | `core.authz:write` |
| DELETE | `/authz/relations` | `core.authz:write` |
| POST | `/otp` | `core.otp:write` |
| POST | `/otp/{otp_id}/verify` | `core.otp:write` |
| POST | `/grants` | `core.grants:write` |
| DELETE | `/grants/{grant_id}` | `core.grants:write` |
| GET | `/grants/check` | `core.grants:read` |
| POST | `/dsr/{dsr_id}/result` | `core.dsr:write` |
| GET | `/capabilities` | `core.products:read` |
| GET | `/entitlements` | `core.billing:read` |
| POST | `/usage` | `core.billing:write` |
| GET | `/plans` | none |
| POST | `/checkout-sessions` | `core.billing:write` |
| GET | `/products` | `core.products:read` |
| PUT | `/products/{product_id}` | `core.products:write` |
| GET | `/products/{product_id}` | none |
| POST | `/notifications` | `core.notifications:write` |
| GET | `/notifications` | `core.notifications:read` |
| POST | `/notifications/read` | `core.notifications:read` |
| POST | `/messages` | `core.messages:write` |
| GET | `/messages/{message_id}` | `core.messages:read` |
| POST | `/inbound-addresses` | `core.messages:write` |
| POST | `/files` | `core.files:write` |
| POST | `/files/direct` | `core.files:write` |
| POST | `/files/scan` | `core.files:write` |
| PUT | `/files/{file_id}/content` | none |
| GET | `/files/{file_id}/content` | `core.files:read` (or a signed link) |
| GET | `/files/{file_id}` | `core.files:read` |
| GET | `/files/{file_id}/url` | `core.files:read` |
| GET | `/files/{file_id}/text` | `core.files:read` |
| DELETE | `/files/{file_id}` | `core.files:write` |
| POST | `/documents/parse` | `core.documents:use` |
| POST | `/documents/render` | `core.documents:use` |
| POST | `/jobs` | `core.jobs:write` |
| GET | `/jobs/{job_id}` | `core.jobs:read` |
| PATCH | `/jobs/{job_id}` | `core.jobs:write` |
| GET | `/search/jobs` | `core.jobs:read` |
| POST | `/applications` | `core.applications:write` |
| GET | `/applications/{application_id}` | `core.applications:read` |
| POST | `/applications/{application_id}/status` | `core.applications:write` |
| PUT | `/hires/{ref_id}` | `core.hires:write` |
| GET | `/products/{product}/hires/{ref_id}` | `core.hires:read` |
| POST | `/products/{product}/handoffs` | `core.handoffs:write` |
| GET | `/handoffs/{handoff_id}` | `core.handoffs:read` |
| POST | `/sequences` | `core.outreach:write` |
| GET | `/sequences/{sequence_id}` | `core.outreach:read` |
| PATCH | `/sequences/{sequence_id}` | `core.outreach:write` |
| POST | `/sequences/{sequence_id}/enrollments/{enrollment_id}/stop` | `core.outreach:write` |
| POST | `/sequences/{sequence_id}/enrollments/{enrollment_id}/resume` | `core.outreach:write` |
| POST | `/suppressions` | `core.outreach:write` |
| POST | `/skills/normalize` | `core.talent:read` |
| GET | `/search/talent` | `core.talent:read` |
| GET | `/profiles/{profile_id}` | `core.talent:read` |
| GET | `/connections` | `core.connections:read` |
| POST | `/connections` | `core.connections:write` |
| DELETE | `/connections/{connection_id}` | `core.connections:write` |
| POST | `/connectors/calendar/free_busy` | `core.connectors:use` |
| POST | `/connectors/{connection_id}/messages` | `core.connectors:use` |
| POST | `/connectors/{connection_id}/replies` | `core.connectors:use` |
| POST | `/connectors/{connection_id}/callback-answers` | `core.connectors:use` |
| POST | `/messenger/hook/ping` | `core.connections:write` |
| GET | `/messenger/hook/pings/{ping_id}` | `core.connections:read` |
| POST | `/connectors/{provider}/{action}` | `core.connectors:use` |
| GET | `/calendar/availability` | `core.calendar:read` |
| PUT | `/calendar/availability` | `core.calendar:write` |
| GET | `/webhooks` | `core.webhooks:read` |
| POST | `/webhooks` | `core.webhooks:write` |
| PATCH | `/webhooks/{sub_id}` | `core.webhooks:write` |
| DELETE | `/webhooks/{sub_id}` | `core.webhooks:write` |
| POST | `/webhooks/{sub_id}/test` | `core.webhooks:write` |
| GET | `/webhook-subscriptions` | `core.webhooks:read` |
| POST | `/webhook-subscriptions` | `core.webhooks:write` |
| PATCH | `/webhook-subscriptions/{sub_id}` | `core.webhooks:write` |
| DELETE | `/webhook-subscriptions/{sub_id}` | `core.webhooks:write` |
| POST | `/webhook-subscriptions/{sub_id}/test` | `core.webhooks:write` |
| POST | `/webhook-subscriptions/{sub_id}/rotate-secret` | `core.webhooks:write` |
| GET | `/webhook-subscriptions/{sub_id}/deliveries` | `core.webhooks:read` |
| GET | `/reference/holidays` | `core.reference:read` |
| GET | `/reference/labor-law/packs` | `core.reference:read` |
| GET | `/reference/labor-law/packs/{version}` | `core.reference:read` |
| POST | `/reference/labor-law/packs` | `core.admin` |
| POST | `/audit/events` | `core.audit:write` |
| GET | `/audit/events` | `core.audit:read` |
| POST | `/audit` | `core.audit:write` |
| PUT | `/ai/prompts/{prompt_id:path}` | `core.ai:write` |
| GET | `/ai/prompts/{prompt_id:path}` | `core.ai:read` |
| POST | `/ai/chat/completions` | `core.ai:use` |
| POST | `/ai/openai/v1/chat/completions` | `core.ai:use` |
| GET | `/ai/openai/v1/models` | `core.ai:use` |
| POST | `/ai/completions` | `core.ai:use` |
| POST | `/ai/embeddings` | `core.ai:use` |
| POST | `/ai/rerank` | `core.ai:use` |
| POST | `/ai/audio/transcriptions` | `core.ai:use` |
| POST | `/match/score` | `core.ai:use` |
| POST | `/approvals` | `core.approvals:write` |
| GET | `/approvals` | `core.approvals:read` |
| GET | `/approvals/{approval_id}` | `core.approvals:read` |
| POST | `/approvals/{approval_id}/decision` | `core.approvals:write` |
| POST | `/approvals/{approval_id}/outcome` | `core.approvals:write` |
| PUT | `/approvals/{approval_id}/outcome` | `core.approvals:write` |
| POST | `/policies/check` | `core.approvals:read` |
| GET | `/agents/definitions` | `core.agents:read` |
| POST | `/agents/runs` | `core.agents:write` |
| GET | `/agents/runs` | `core.agents:read` |
| GET | `/agents/runs/{run_id}` | `core.agents:read` |
| PATCH | `/agents/runs/{run_id}` | `core.agents:write` |
| POST | `/agents/runs/{run_id}/cancel` | `core.agents:write` |
| POST | `/agents/runs/{run_id}/messages` | `core.agents:write` |
| GET | `/agents/runs/{run_id}/steps` | `core.agents:read` |
| GET | `/agents/runs/{run_id}/stream` | `core.agents:read` |
| GET | `/agents/ledger` | `core.agents:read` |
| POST | `/agents/ledger` | `core.agents:write` |
| GET | `/agents/memory` | `core.agents:read` |
| POST | `/agents/memory` | `core.agents:write` |
| PUT | `/agents/memory` | `core.agents:write` |
| DELETE | `/agents/memory/{item_id}` | `core.agents:write` |
| GET | `/agents/autonomy-profiles` | `core.agents:read` |
| PUT | `/agents/autonomy-profiles/{agent}` | `core.agents:write` |
| POST | `/sandboxes` | `core.sandboxes:write` |
| GET | `/sandboxes` | `core.sandboxes:read` |
| GET | `/sandboxes/{sandbox_id}` | `core.sandboxes:read` |
| POST | `/sandboxes/run` | `core.sandboxes:write` |
| POST | `/sandboxes/{sandbox_id}/exec` | `core.sandboxes:write` |
| PUT | `/sandboxes/{sandbox_id}/files` | `core.sandboxes:write` |
| GET | `/sandboxes/{sandbox_id}/files` | `core.sandboxes:read` |
| DELETE | `/sandboxes/{sandbox_id}` | `core.sandboxes:write` |


## Events

Core writes every event to its outbox in the same transaction as the change. A relay publishes it
to Kafka (Redpanda in compose) as a CloudEvents 1.0 JSON message. The topic is the event type minus
its verb: `core.message.received` goes to `core.message`. The message key is the event `subject`, and
`tenantid` is the org when there is one. Events that cannot be handled go to `core.dlq`. Consumers
must be idempotent on `id`, and Core's own consumer records processed ids.

Event data carries **identifiers, not personal data**: no names, e-mail addresses, phone numbers,
message text or scores. Read those from the API with the caller's rights (for example `GET
/messages/{id}` for a reply's `text`). The one exception is `core.message.inbound_email`, which
carries the mail itself for Kadr's resume intake.

Products publish their own `<product>.<noun>.<verb>` events only if their manifest declares them.
Organizations can subscribe their own endpoints to a product's declared events through
`/webhook-subscriptions`. Deliveries are POSTed with `Resana-Event`, `Resana-Delivery`,
`Resana-Timestamp` and `Resana-Signature: t=<unix>,v1=<hex HMAC-SHA256 of "<t>." + body>`, and are
retried with backoff.

| Event | Data | When |
|---|---|---|
| `core.user.created` | `user_id` | An account becomes usable: e-mail verified, created through upstream sign-in, or an unverified account taken over by upstream sign-in. |
| `core.user.updated` | `user_id`, `changed` | Profile fields change. |
| `core.user.invited` | `invitation_id`, `org_id`, `role` | An org invites someone. |
| `core.org.created` | `org_id` | An organization is created. |
| `core.org.closed` | `org_id`, `closed_by`, `closed_at` | An owner closes the org. Core answers 404 for it from then on. |
| `core.product.installed` | `org_id`, `product`, `source` | A product is installed for an org (created through it, by an owner or admin, at checkout or by a staff plan change). Key `<org_id>:<product>`. |
| `core.product.uninstalled` | `org_id`, `product` | An owner or admin uninstalls a product; its service token no longer acts in the org, and its published and paused jobs there close (`core.job.closed`, reason `product_uninstalled`). |
| `core.company.updated` | `org_id`, `fields` | Company profile fields change. |
| `core.company.verified` | `org_id` | Staff verify a company. |
| `core.member.added` | `org_id`, `user_id`, `role` | Someone joins an org. |
| `core.member.role_changed` | `org_id`, `user_id`, `role`, `previous_role` | A member's org role changes. |
| `core.member.removed` | `org_id`, `user_id`, `reason` (`erased` when the account was erased) | Someone leaves or is removed. |
| `core.product.registered` | `product`, `digest` | A manifest is registered or changes. |
| `core.subscription.changed` | `org_id`, `product`, `plan`, `period` | An org's plan in a product changes. |
| `core.entitlement.changed` | `org_id`, `product`, `plan`, `previous_plan`, `reason`, `item`, `invoice_ref`, `checkout_session_id` | Limits or features change (plan change, purchase). |
| `core.invoice.paid` | `org_id`, `product`, `plan`, `item`, `payment_id`, `amount_irr` | A payment is verified. |
| `core.ai.budget_exceeded` | `org_id`, `product`, `unit`, `limit`, `period` | AI usage reaches the plan's budget (AI layer). |
| `core.approval.requested` | `approval_id`, `org_id`, `product`, `agent`, `action`, `tool`, `tool_class`, `run_id`, `callback_ref`, `expires_at`, `refs` | An agent's action waits for a person (`POST /approvals`, or a tool call that policy holds). |
| `core.approval.decided` | `approval_id`, `org_id`, `product`, `agent`, `action`, `tool`, `tool_class`, `decision` (`approved`, `rejected`, `changes_requested`, `expired`, `cancelled`), `decided_by`, `decided_at`, `subject`, `run_id`, `callback_ref`, `edited`, `has_note`, `refs` | A person decides, the approval expires, or it is withdrawn (its run was cancelled or the person's account erased). A product carries out its own approved action on it; Core resumes its own runs. |
| `core.agent.run_completed` | `run_id`, `org_id`, `product`, `agent`, `status` (`succeeded`, `failed`, `cancelled`, `budget_exhausted`), `reason`, `on_behalf_of`, `steps`, `usage` | A run ends, a Core run or one a product reported. |
| `core.consent.granted` | `grant_id`, `org_id`, `product`, `purpose`, `resource`, `subject` (`user:<id>` or the product reference), `profile_id`, `request_id`, `message_id`, `ref` | A person grants access (consent grant or accepted contact request). |
| `core.consent.revoked` | `grant_id`, `org_id`, `product`, `purpose`, `resource`, `profile_id` | A grant is withdrawn. |
| `core.dsr.requested` | `dsr_id`, `kind`, `subject`, `products` | A person asks for an export, or an account deletion's grace window ended and Core erased its own copy (sent with `core.user.deleted`); every listed product answers on `/dsr/{id}/result`. `subject` carries the addresses products match records without an account on (`emails`, `phones`, `user_id`). |
| `core.user.deleted` | `user_id`, `org_ids`, `requested_at`, `erased_at` | Core erased an account (below). Every product MUST act on it. |
| `core.contact.requested` | `request_id`, `org_id`, `product`, `profile_id`, `message_id`, `ref` | An org asks to contact a talent-network profile. |
| `core.contact.unsubscribed` | `org_id`, `product`, `channel`, `contact_hash`, `recipient_hash`, `source` (`list_unsubscribe`, `sms_keyword`), and the message the person answered: `message_id`, `ref`, `kind`, `sequence_id`, `enrollment_id`, `enrollment_ref` | Someone unsubscribes (link, SMS stop word). Contact hashes are keyed by Core and cannot be recomputed by a product, so match on `ref`, `enrollment_ref` or `message_id`. |
| `core.profile.visibility_changed` | `profile_id`, `visibility`, `visibility_version`, `visible_fields` | A network profile changes what it shows. |
| `core.profile.deleted` | `profile_id` | A network profile is deleted. |
| `core.message.delivered` | message refs, `status`, `provider` | A provider confirms delivery. |
| `core.message.failed` | message refs, `status`, `reason` (`permanent`, `retries_exhausted`, `suppressed`, `no_connection`, `connection_revoked`), `bounce`, and for a notification sent with `failover`, `attempts` (`[{message_id, channel, reason}]`, every channel tried, in order) | A send fails, bounces or is refused by the carrier. A notification with `failover` sends it once, when its last channel has failed. |
| `core.message.received` | message refs, `direction`, `in_reply_to`, `request_id` | A reply arrives (e-mail, SMS, Resana chat). The text is read from `GET /messages/{message_id}`. |
| `core.message.inbound_email` | `product`, `ref`, `message_id`, `from`, `from_name`, `subject`, `body`, `content_type`, `attachments`, `file_id`, `file_name` | Mail to an inbound address (Kadr resume intake). |
| `core.file.scanned` | `file_id`, `product`, `scan_status` | Malware scan finished. |
| `core.document.parsed` | `file_id`, `product`, `method`, `status` | Parsing finished. |
| `core.document.rendered` | `file_id`, `product` | A PDF is ready. |
| `core.calendar.changed` | `event_id`, `product`, `change` | A calendar event is created, moved or cancelled. |
| `core.connection.created` / `core.connection.revoked` | `connection_id`, `provider`, `kind` | A calendar or messenger is connected or removed. |
| `core.connection.failed` | `connection_id`, `org_id`, `provider`, `kind`, `reason` (`invalid_token`, `bot_not_allowed`, `bot_not_admin`), `product` | A messenger bot lost its token or its rights while a product used it. The connection is now `status: error` and needs a person to reconnect it. A failed post itself is answered at once: 422 `provider_<reason>` when permanent, 502 when worth retrying. |
| `core.messenger.update_received` | `delivery_id`, `connection_id`, `provider`, `product`, `update_id` | A connected bot received an update for a product's hook (once per `update_id`; never the update itself). |
| `core.messenger.update_dead_lettered` | `delivery_id`, `connection_id`, `provider`, `product`, `update_id`, `attempts`, `reason` (`delivery_failed`, `no_hook`, `product_not_installed`) | Core gave up delivering a bot update to the product's hook. |
| `core.job.published` / `core.job.updated` / `core.job.closed` | `job_id`, `external_id`, `product`; published and updated add `title`, `city`, `org_name` (the org's display name) and `url` (the job's public page), updated adds `status`; closed adds `reason` (`product` when the product closed it, `org_closed` when its org closed, `product_uninstalled` when the product was uninstalled from the org) | A product's job changes on the marketplace. |
| `core.application.created` | `application_id`, `job_id`, `external_job_id`, `product`, `source`, `grant_id` | Someone applies on the marketplace, or Moaref hands over a referral. |
| `core.application.status_changed` / `core.application.withdrawn` | `application_id`, `product`, `status` | Status syncs back to the applicant. |
| `core.hire.recorded` | `org_id`, `product`, `ref_id`, `user_id` | A product records a hire (Pazira opens onboarding). |
| `core.handoff.created` | `handoff_id`, `from_product`, `to_product`, `purpose`, `user_id` | A file is handed to another product. |
| `core.reference.released` | `kind`, `version`, `year`, `region` | A labor-law pack or holiday calendar is published. |

"Message refs" are `message_id`, `notification_id`, `recipient_ref`, `org_id`, `product`, `channel`,
`kind`, `ref`, `reply_ref`, `sequence_id`, `enrollment_id`, `enrollment_ref` and `step`; never the
recipient's address or the text. `recipient_ref` names the person of a notification by reference
(`user:<id>` or the product's `ref`), never by phone or e-mail. `refs` on
approval events are the payload's identifiers (`*_id`, `*_ref`) and nothing else; read the payload
from `GET /approvals/{id}`. The AI layer's topics are `core.ai`, `core.approval` and `core.agent`.
Bot update events go to `core.messenger`.
The `core.sequence` topic is reserved for outreach events.

### Event contracts

Every event type has a contract: one file per type, `contracts/events/<type>.json` in the
publishing product's repository (`fori.application.received.json`). Core owns the convention and
the check, and publishes its own contracts the same way.

- The file is a JSON Schema 2020-12 (`"$schema": "https://json-schema.org/draft/2020-12/schema"`)
  for the **whole CloudEvent**, not only `data`. Its `$id` is the URL it is published at.
- The envelope is Core's. Refer to it, `"allOf": [{"$ref":
  "https://core.resana.ai/contracts/events/cloudevent.json"}]`, or inline its attributes exactly as
  that schema has them (`specversion`, `id`, `source`, `subject`, `time`, `datacontenttype`,
  `tenantid`). Then pin `type` with `const` and describe `data`.
- `tenantid` is required: a product's event belongs to an org. Only Core's own events about the
  platform or a person rather than one org (`core.user.*`, `core.product.registered`, ...) use
  `platform-event.json`, where it is optional.
- `$defs` sit at the document root, where `#/$defs/...` points. A `$defs` inside `data` with a
  `$ref` to `#/$defs/...` does not resolve, and the whole event fails to validate.
- `examples` holds at least one whole event, and every example must validate.
- `data` carries ids and refs, never personal fields (names, e-mail addresses, phone numbers,
  addresses, text, scores; `FORBIDDEN_DATA_KEYS` in `resana_core.kit.events`). A public advert
  (`fori.job.published`) is the exception its manifest lists in `events.public_data`.
- A consumer copies the publisher's contract into `contracts/events/consumed/<type>.json`, Core's
  included.

The checker ships with Core, so the vendored copy has it. In a product's CI:

```
uv run --project platform/core python -m resana_core.tools.check_event_contracts \
  contracts/events --manifest deploy/resana/product.yaml
```

For each file it validates the schema, resolves every `$ref` (against the file, the other
contracts in the folder and Core's published schemas), checks the envelope, validates every
example (`date-time` checked), and checks that `type` is pinned to the file name, that `tenantid`
is required and that `data` has no personal field. With `--manifest` it checks that every type the
manifest publishes has a contract, that every type it consumes (other than a pattern such as
`core.*`) has one in `consumed/`, and that no contract is left over. Exit status 1 lists every
problem.

Core's own contracts are in `src/resana_core/contracts/events/` (`platform/core/src/resana_core/
contracts/events/` in a vendored copy), the envelopes `cloudevent.json` and `platform-event.json`
among them. Core serves them at `GET /contracts/events/<file>`, the URL their `$id` names. Core's
tests check them with the same checker, and check every event Core emits during its integration
suite against its contract.

## Account erasure

A person asks to delete their account on the account page or with `POST /me/dsr {kind: delete}`.

1. **Grace window.** The request is `scheduled` for `CORE_DSR_ERASE_AFTER_HOURS` (72 h). Core mails
   the person the date and a link to cancel. They can cancel on the account page or with
   `POST /me/dsr/{id}/cancel`. Products are told nothing yet. Nobody who is an org's only owner can
   ask: they make another member an owner or close the org first (409 `sole_owner`). If they become
   the only owner during the window, the request turns `blocked`, nothing is erased, and they are
   mailed what to do.
2. **Erasure.** When the window ends, the scheduler (`erasure` job, every
   `CORE_SCHEDULER_ERASURE_SECONDS`) erases the account in one transaction:
   - The user row stays with its id, so foreign keys, audit chains and products' references still
     resolve. Name, e-mail (replaced by `<user_id>@erased.invalid`), phone, password, profile and
     staff flag are cleared, and `disabled_at` and `erased_at` are set. Nobody can sign in as it,
     find it or switch it back on.
   - Browser sessions, refresh tokens, authorization codes, one-time codes, app consents and linked
     sign-ins are deleted. Grants are revoked (`core.consent.revoked`). Access tokens already issued
     stop working: `/oauth/userinfo` and `/platform/v1` answer 401, and introspection answers
     `{"active": false}`.
   - Memberships and relations are deleted (`core.member.removed` with `reason: erased`).
     Invitations to the person's address are revoked, and every invitation forgets the address.
   - The network profile (`core.profile.deleted`), availability and calendar feed, notification
     preferences and notifications, marketplace applications, hand-offs, hire records, the
     person's agent memory and autonomy settings, and personal connections are deleted. Org
     calendar events stay, without the person as organizer or attendee.
   - The person's own files (no org: résumé, exports, uploads) and the files they shared through
     applications and hand-offs are deleted, bytes first from object storage. Files they uploaded
     for an org (a logo, a candidate's CV) belong to the org. They stay, no longer tied to the
     person.
   - Messages sent to the person keep their delivery record but lose the address, name and text.
     Anything still queued for them is not sent.
   - Earlier data requests keep what happened but not the addresses. An export still in progress
     is cancelled.
   - One audit entry, `user.erased`, records the request id and counts, and no personal data.
3. **Products.** In the same transaction Core emits `core.user.deleted` (`user_id`, `org_ids`,
   `requested_at`, `erased_at`) and `core.dsr.requested` (`kind: delete`, with the addresses) and
   sets the request `open`. When every product has answered on `/dsr/{id}/result`, the request is
   `completed`. Core mails the person at the address it kept for this, without keeping that address
   on the message, and then drops the address from the request.

Running the job again changes nothing: an erased account is not erased twice.

**Every product MUST consume `core.user.deleted`** (topic `core.user`):
- Erase or anonymise everything it keeps about that `user_id`, within 30 days of `erased_at`. Keep
  only what a law obliges it to keep, without contact details.
- Record a tombstone (the `user_id` and `erased_at`) before or in the same transaction. Event
  replays, retries, late webhooks and imports MUST check the tombstone and never recreate the
  person's data.
- Be idempotent on the event `id`.
- Answer the `core.dsr.requested` that comes with it on `POST /dsr/{dsr_id}/result`
  (`{status: completed, summary: {counts}}`). The summary holds counts, never personal data.

Product records without an account (a candidate known only by e-mail) are matched on the
`subject` addresses of `core.dsr.requested`. A product that receives `core.org.closed` stops
serving that org.

## Changes products make to use this Core

These are the differences between what each product's client did before and this contract.

- **Replies carry references only.** `core.message.received` has no text. Read
  `GET /messages/{message_id}` (`text`, `subject`, `channel`) with a service token (Ahanroba, Kadr).
- **Register product data.** Plans, limits, `unlimited_limit` (`-1` for Fori, Moaref and Pazira),
  features, notification kinds, document templates and product roles come from the manifest (or
  `PUT /products/{id}`). `/entitlements` and `/notifications` with a template read them from there.
- **SMS is metered by Core.** Fori must not also post `usage` for SMS it sends through `/messages`.
- **Hires.** The product where a hire happens calls `PUT /hires/{ref_id}` with the person's
  consent grant. Pazira reads it with `GET /products/{product}/hires/{ref_id}`, which needs a grant
  to Pazira.
- **SMS without a carrier contract.** In dev and compose, `CORE_SMS_PROVIDER=smtp` sends each SMS as
  a mail to `<number>@CORE_SMS_SMTP_DOMAIN` (read it in Mailpit). Kavenegar posts delivery reports and
  incoming SMS to `/webhooks/sms/kavenegar?secret=CORE_SMS_WEBHOOK_SECRET`. A stop word (`لغو`, `11`,
  `stop`, …) suppresses the number and stops its enrollments.
- **Webhooks.** Fori's `/webhooks` paths are aliases of `/webhook-subscriptions`; both accept `PATCH`.
- **File links for your server.** Ask `GET /files/{file_id}/url?for=service` (or
  `POST /files?for=service` for an upload) when your server fetches the file itself; the link is on
  `CORE_INTERNAL_URL`. Stop rewriting the host of a public link (Moaref).
- **Bot updates.** To receive the updates of bots connected through Core, declare
  `messenger.hook_url` in the manifest and verify Core's JWT on it (Integrations, Bot updates).
  Messages Core gets for a bot are not posted to the product's own Telegram webhook.
- **Conversational bots (Moaref).** Connect the bot with `kind: messenger_bot` from your web app
  (its client needs `core.connections:write`), take its updates on your hook, and answer with
  `POST /connectors/{id}/replies` and `/callback-answers` (your API client needs
  `core.connectors:use`, and `core.messages:read` to read a reply's status). Replies go only to
  chats that wrote to the bot. Check your hook with `POST /messenger/hook/ping` (your API client
  needs `core.connections:write`, and `core.connections:read` to read the result); the hook
  receives `{type: "ping"}` and should answer 2xx without treating it as an update. Every
  delivery body now carries `type`.
- **Match scoring.** `/match/score` belongs to the AI layer. It takes Niroo's `{criteria, text}` or
  Ahanroba's `{requirements: {must_have, nice_to_have}, candidate}` (turned into weighted criteria)
  and answers with the AI layer's evidence-based score.
- **Installation.** A service token acts only in orgs that installed the product, else `403
  org_not_installed`. Orgs created through your web app's sign-in have it installed; others install
  it on `PUT /orgs/{org_id}/products/{product}` (an owner or admin), at checkout, or by a staff plan
  change. Orgs with an active subscription before Core 0013 were installed by the migration. Consume
  `core.product.installed` and `core.product.uninstalled`. Uninstalling closes the product's
  published and paused jobs in the org (`core.job.closed`, reason `product_uninstalled`): they
  leave the board, the search API and their pages, and applications to them answer 409
  `job_not_open`. Installing again reopens none of them; publish them again (`POST /jobs` with
  the same `external_id`).
- **Ownership.** Another org's or another product's record answers `404`, as an unknown id does;
  `/grants/check` answers `valid: false`. Free/busy takes only the org's own members, a message may
  name only a bot connection of its own org, a DSR answer only the product's own export file, and
  calendar events and channel postings are changed only by the product that made them.
- **Cookies.** Never use Core's cookie names. Core sets `resana_session` (`CORE_SESSION_COOKIE`),
  `resana_csrf`, `resana_locale` and `resana_federation` (path `/signin/`). Cookies ignore ports, so
  on `localhost` a product cookie with one of these names overwrites Core's (Fori's
  `resana_session` replaced Core's session, and its sign-out deleted Core's cookie before Core's
  logout ran). Prefix your cookies with your product id (`fori_session`).
- **Sign-in rate limit.** Password sign-ins and upstream sign-in starts share one limit per client
  IP: 3 × `CORE_RATELIMIT_LOGIN_PER_MINUTE` (10 by default, so 30) a minute, then `429
  rate_limited` with `Retry-After`. End-to-end suites that sign in many people from one address
  should spread them out, reuse sessions, or raise the setting on their test Core.
- **Your manifest is yours.** A product's own repository is authoritative for its manifest
  (`deploy/resana/product.yaml`). Core's copies in `deploy/products/` are for development, the
  compose stack and Core's tests only. `scripts/sync_manifests.py PATH[@REV]...` copies a product's
  file byte for byte. With `--check` it fails when a copy differs, or when a manifest is invalid or
  lists a Core scope no call can use (a read beside its write, `core.admin` or `core.me` on a
  service client). Which routes a product calls only the product knows: check each listed scope
  against Core's route table in your own tests, as Fori does.
- **Scopes.** Every route checks its Core scopes now (Scopes, above). List the `core.*` scopes your
  clients use in your manifest, by name; a `core.` name Core does not know fails the manifest. Ask for `platform`
  (or for no core scope) to get every core scope your client lists, or name the ones a token needs.
  A `403 insufficient_scope` names the missing scope in `WWW-Authenticate` and in the body's
  `scope`. Web clients list `core.admin` so staff can name it for seeding (verifying companies,
  plan changes); it is never a default and never reaches anyone else.
- **Upstream sign-in** needs nothing from products. To skip Core's sign-in page, a product may
  link to `/signin/<provider>?next=<its /oauth/authorize URL>`.
- **Account erasure.** Consume `core.user.deleted` and record tombstones (Account erasure, above).
  `core.dsr.requested` with `kind: delete` now arrives when the grace window ends, not when the
  person asks. Handle `core.org.closed`. Resource servers that want revocation sooner than token
  expiry can call `/oauth/introspect` with their confidential client.
- **Agents and approvals.** Keep calling `/policies/check` before an agent acts and `/approvals`
  when a person must decide; Core accepts each product's request shape. Act on
  `core.approval.decided` (topic `core.approval`) rather than polling. Besides `approved` and
  `rejected` it can say `changes_requested`, `expired`, and `cancelled` when the run was cancelled or
  the person's account was erased; a cancelled request is never decided later (409). The event
  carries identifiers only (`refs`); read the payload, with the decider's edits, from
  `GET /approvals/{id}`.
- **Nobody acts for a person who is gone.** Once an account is disabled or erased,
  `/policies/check` answers `deny`, new approvals for it get 422 and messages to its runs 409, and
  Core cancels its open runs and approvals (`core.agent.run_completed` with `status: cancelled`).
  Product agents stop too: treat `deny` as final, and drop queued work for that `user_id` on
  `core.user.deleted`.
- **Product MCP servers.** Core's `/mcp` calls a product's own `/mcp` with an RFC 8693-exchanged
  token: `aud` is the product, `token_type: exchanged`, `org_id`, the person as `sub` and
  `act: {sub: resana-core, run, agent}`. Accept it like a user token for that person and org, and
  record `act` with what the tool did. Declare every tool's class in the manifest's `tools`
  (`read`, `write`, `outward`, `critical`). Over MCP an undeclared tool is classed by its
  annotations (`readOnlyHint` read, `destructiveHint` critical, `openWorldHint` outward, otherwise
  write); on `/policies/check` and `/approvals` it is `write` unless the caller names a stricter
  class. Core calls a `critical` tool only after a person approved it, and an `outward` one only
  after approval or within a person's `autonomous_within_limits` cap.
- **Code in sandboxes.** `core.run_code` runs without network and is `read`. With `egress` it is
  `outward` (a person approves it under the default autonomy), and the hosts must be within
  `CORE_SANDBOX_EGRESS_ALLOW`.
- **Job display fields.** `core.job.published` and `core.job.updated` carry `title`, `city`,
  `org_name` and `url`, so a product can show a job without reading it back. When it needs more,
  `GET /platform/v1/jobs/{job_id}` (`core.jobs:read`) returns its own jobs and the public fields of
  any job open on the board (Moaref's referral suggestions).
- **Legacy CSV.** Uploads of Excel CSVs saved in Windows-1256 or as UTF-16 "Unicode Text" are
  accepted and stored as uploaded; `source_encoding` says what they are. Importers read
  `GET /files/{file_id}/text` (UTF-8) instead of decoding code page 1256 themselves (Moaref).
  Exports keep their bytes: a UTF-8 file with a byte-order mark for Excel, or a Windows-1256 file
  for legacy payroll software, downloads with the same SHA-256 it was uploaded with. (For a
  while after migration 0014 Core re-encoded text to UTF-8 on upload; files stored then stay UTF-8
  and are read as such.)
- **Vendoring.** Each product carries Core at `platform/core`, exported from a Core commit with
  `python scripts/vendor.py ../<product>` (or `--dest <dir> --ref <tag>`). `VENDOR.json` records the
  package, version, Core commit, source and a SHA-256 hash over every file's path and bytes (the
  scheme of `@resana/ui`'s `vendor-hash.mjs`; virtualenvs and caches are left out). Product CI runs
  `python platform/core/scripts/vendor.py --check`, which fails on any local edit; add
  `--core <Core checkout>` to list the changed files. Change Core in the Core repository and
  re-vendor; never edit `platform/core` in place.
- **Event contracts.** Run `resana_core.tools.check_event_contracts` in CI against
  `contracts/events` with `--manifest` (Events, Event contracts). Fori's, Moaref's and Pazira's
  contracts describe the whole CloudEvent but inline an envelope that differs from Core's (`id`,
  `source`, `tenantid`, which must be required) and give no examples. Fori's
  `fori.application.received` and `fori.candidate.hired` put `$defs` inside `data` while their
  `$ref`s point at the root (Moaref's `consumed/` copies too). Kadr publishes data-only schemas;
  wrap each in the envelope. Copy Core's contracts you consume from
  `GET /contracts/events/<type>.json` into `consumed/`.
