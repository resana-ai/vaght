# 8. Rate limits by IP and device, proof-of-work instead of a captcha

- Status: accepted
- Date: 2026-12-07

## Context

Mobile operators put thousands of people behind one IP (CGNAT), so an IP limit alone blocks real
guests; reCAPTCHA is unreliable in Iran and a script from another domain breaks the weak-network rule
(spec §3: nothing external on the booking page).

## Decision

Limits are keyed by IP plus a device cookie (`vaght_device`), by phone number for OTP and open bookings
per host (an advisory lock on the HMAC of the number), and by token for manage and link pages. After a
burst the API answers `428` with a proof-of-work challenge (SHA-256 with N leading zero bits, solved in
the browser in a few hundred milliseconds); a honeypot field and an optional OTP complete it.

## Consequences

- No third-party request on a public page; the booking page's script stays under 150 KB.
- A determined attacker can pay the work: the controls make abuse expensive, not impossible; abuse
  reports and `ops` decisions are the second line.
