# 12. Public pages are server rendered and stream behind Suspense

- Status: accepted
- Date: 2026-12-17

## Context

Next.js 16 with cache components refuses a route whose request-time data is read outside a Suspense
boundary. The booking pages read the public API per request (slots change), and must still render on
the server and be light on a weak network.

## Decision

Layouts render the static shell and wrap the page in `<Suspense>`; the pages fetch with `cache: "no-store"`
and send HTML first; the interactive booking flow is one client component over native controls with no
external font or script. The guest's time zone is read after mount, so the server markup is the host's.

## Consequences

- The shell paints immediately and the host's page follows in the same response.
- A build fails if a new page reads data outside Suspense, which is the point.
