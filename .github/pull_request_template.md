<!-- Title: a Conventional Commit, e.g. `feat(api): add referral bonuses` — it becomes the squash commit. -->

## What and why

<!-- What changes for users or operators, and why. Link the issue or the product doc section. -->

## How it was tested

- [ ] Unit / integration / contract tests added or updated
- [ ] E2E (Playwright + axe) for user-facing changes, in `fa` and `en`, light and dark
- [ ] Screenshots below for UI changes (RTL, mobile)

## Checklist

- [ ] API changes follow README §7 (RFC 9457 errors, cursor pagination, `Idempotency-Key`, `ETag`, scopes, `X-Resana-Org`) and `apps/api/openapi.json` is regenerated (`make openapi`)
- [ ] New events have a JSON Schema in `contracts/events/` and go through the outbox
- [ ] Migrations are expand/contract and safe to run before the new code (PreSync)
- [ ] No personal data in logs, events or audit `details`; DSR handler covers new personal data
- [ ] Only `@resana/ui` components and palette tokens; Persian copy reviewed
- [ ] Docs, runbooks or ADRs updated where needed
