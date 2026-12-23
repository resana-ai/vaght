# 0004. The MCP gateway reaches a product only with an RFC 8693 token for that product

Status: accepted

## Context

`/mcp` gathers Core's tools and the tools of every product active for the caller's org under one
endpoint, for Resana's agents and for outside MCP clients (Claude, IDEs). The gateway calls each
product's own MCP server on the caller's behalf. Forwarding the caller's token would hand a product a
token valid at every other product. Minting tokens by hand next to the OAuth server would create a
second, unaudited token path.

## Decision

- Core is the only authorization server. `/mcp` accepts only Core tokens whose audience is
  `{CORE_PUBLIC_URL}/mcp` (RFC 8707 `resource`), and advertises itself with RFC 9728 metadata. MCP
  clients register with dynamic client registration (RFC 7591) and sign the person in with the
  authorization-code flow and PKCE.
- For each product call the gateway exchanges the caller's identity for a token through Core's
  own RFC 8693 token exchange: audience the product only, subject the person, the organization,
  the person's scopes for that product (otherwise the product's agent scopes), and
  `act = {sub: resana-core, run, agent}`. Tokens live `CORE_MCP_DELEGATED_TOKEN_TTL` (300 s).
- Tool names are namespaced `<product>.<tool>`. Product tool lists are cached; a product that does
  not answer is left out for `CORE_MCP_PRODUCT_RETRY_SECONDS`, not fatal.
- Every call, from any client, goes through the same policy check, approvals, ledger and
  idempotency as Core's own runs.

## Consequences

- A product validates one kind of token (Core's JWKS, its own audience) and can see who acts and
  for which run.
- A disabled or erased person's tokens stop working at `/mcp` like everywhere else.
- Products that need to know about revocation before a token expires call `/oauth/introspect` with
  their confidential client.
