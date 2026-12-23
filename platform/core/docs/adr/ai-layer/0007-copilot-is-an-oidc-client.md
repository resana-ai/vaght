# 0007. `/copilot` is a first-party public OIDC client of Core

Status: accepted

## Context

The design brief asks for a Core page at `/copilot` where a person starts an agent run, watches its
steps stream and approves or edits proposed actions inline. Core's own account pages use a session
cookie. Giving the Copilot page the same cookie, plus a private API for it, would add a second way
into the agent API that the products and the contract do not have.

## Decision

- `/copilot` is a static page plus one script. At start Core bootstraps a first-party public client,
  `CORE_COPILOT_CLIENT_ID` (`resana-copilot`), whose only redirect is `{CORE_PUBLIC_URL}/copilot/callback`.
- The page signs the person in with the authorization-code flow and PKCE (S256) against Core's own
  `/oauth/authorize` and `/oauth/token`, keeps the access token in `sessionStorage`, and calls the
  public Platform API with it: `/me/orgs`, `/agents/definitions`, `/agents/runs`, the run's SSE
  stream (read with `fetch` so the bearer token and `Last-Event-ID` can be sent), `/approvals`
  and their decisions. A 401 starts the sign-in again.
- The page's configuration and its strings (English and Persian, from the locale files) come in a
  JSON block. The Content Security Policy allows scripts from Core only. Every value from the API
  is set as text, never as markup.
- `CORE_COPILOT_ENABLED=false` turns the page off (404). `CORE_COPILOT_DEFAULT_AGENT` names the agent
  it offers first.

## Consequences

- Everything the page does, a product's own UI can do with the same API: the page doubles as a
  reference client.
- The browser test signs up a real person, follows the OIDC trail, starts a playbook, edits and
  approves the outward step, and checks the product received the edited value.
- The page needs no server-side session and no CSRF token: it holds no cookie Core trusts.
