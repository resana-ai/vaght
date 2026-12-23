# AI layer decisions

Architecture decision records for the AI layer (`resana_core/ai`, `agents`, `mcp`, `sandbox` and the
`/copilot` page). Each record says what was decided, why, and what follows from it. A record is
not edited once accepted. A later record supersedes it and says so.

| # | Decision | Status |
|---|---|---|
| [0001](0001-free-models-routed-from-the-catalog.md) | Models are chosen per request from OpenRouter's catalog, free models only by default, with personal data masked before it leaves | Accepted |
| [0002](0002-approvals-are-the-one-human-gate.md) | Tool classes and autonomy decide; approvals are the one place a person says yes | Accepted |
| [0003](0003-durable-leased-agent-runs.md) | Agent runs are rows, steps are written before they act, and workers hold runs by lease | Accepted |
| [0004](0004-products-are-reached-with-exchanged-tokens.md) | The MCP gateway reaches a product only with an RFC 8693 token for that product | Accepted |
| [0005](0005-sandbox-providers-and-hardening.md) | Two sandbox providers: hardened Docker without a network, and OpenSandbox with a per-sandbox egress policy | Accepted |
| [0006](0006-run-code-is-classed-by-its-network.md) | `core.run_code` is `read` without a network and `outward` with one, decided at call time | Accepted |
| [0007](0007-copilot-is-an-oidc-client.md) | `/copilot` is a first-party public OIDC client of Core that calls the Platform API like any app | Accepted |
| [0008](0008-agents-never-outlive-an-account.md) | Nothing an agent does for a person outlives their account | Accepted |
| [0009](0009-an-agent-run-is-one-trace.md) | An agent run is one OpenTelemetry trace, sent over OTLP to Tempo, Langfuse or any backend | Accepted |
