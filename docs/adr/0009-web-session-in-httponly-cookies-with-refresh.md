# 9. The browser never sees a token: session cookies in a BFF

- Status: accepted
- Date: 2026-12-17

## Context

Sign-in is Core's authorization-code flow with PKCE. Access tokens last 15 minutes. Cookies ignore
ports, so a cookie named like one of Core's (`resana_session`) would overwrite Core's session on
`localhost`.

## Decision

The web app is the client (`vaght-web`, public): `/api/auth/login` starts the flow, `/callback` keeps the
access token in `vaght_session` and the refresh token (path `/api/auth`) in `vaght_refresh`; when the access
token has expired the proxy sends the browser to `/api/auth/refresh`, which rotates it and returns to the
page. All calls to the API are made on the server (or through `/api/v/*` for the public booking flow);
`frame-ancestors 'none'` protects the dashboard, the manage page and the candidate link.

## Consequences

- No token in JavaScript; XSS cannot read one.
- A person who stays away for 30 days signs in again.
