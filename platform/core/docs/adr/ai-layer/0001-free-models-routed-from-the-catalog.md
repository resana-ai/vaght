# 0001. Models are chosen per request from the catalog, free models only by default

Status: accepted

## Context

Six products call models for very different jobs: polishing a sentence, scoring a CV against
criteria, transcribing a voice note, driving an agent through tools. Models on OpenRouter appear,
change price and disappear every week, and free models are rate limited and often down. Products
must not each pick and pin a model, and personal data (national codes, phone numbers, IBANs) must
not reach a third-party model in clear text.

## Decision

- A request names a **route** (`fast`, `smart`, `reasoning`, `vision`, `long_context`, `embed`) or
  a model. The router reads OpenRouter's catalog (refreshed every `CORE_AI_CATALOG_REFRESH_HOURS`,
  kept in Postgres, a seed file for offline work) and keeps the models that can do what the request
  needs: tools, a JSON schema, images, the context size.
- The policy filter runs first: `CORE_AI_FREE_MODELS_ONLY=true` by default, then the allow and deny
  lists. Survivors are scored by quality prior × observed latency × price × success rate, and the
  best few are tried in turn, each behind a circuit breaker that opens on 429 until the provider's
  reset time and on repeated 5xx.
- Answers that must match a JSON schema are validated and corrected once; rules check every AI
  output and have a fallback.
- Personal data is replaced by `[[KIND_N]]` placeholders before the request leaves and restored in
  the answer, in tool-call arguments and in streamed chunks. Iranian identifiers are validated
  (checksum, Luhn, mod-97), not just matched.
- Budgets are per org and product (tokens, USD) from entitlements: `402` and
  `core.ai.budget_exceeded` when one is used up.

## Consequences

- Products send a route, not a model, and keep working when models come and go.
- A free model's outage or rate limit costs a fallback, not an error.
- Traces carry prompts and answers only when `CORE_AI_TRACE_CONTENT=true`, and then only the masked
  text.
- Paid models need a deliberate configuration change (`CORE_AI_FREE_MODELS_ONLY=false` and an allow
  list).
