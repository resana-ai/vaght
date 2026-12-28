# Architecture decision records

| #                                                              | Decision                                                                 | Status   |
| -------------------------------------------------------------- | ------------------------------------------------------------------------ | -------- |
| [0001](0001-record-architecture-decisions.md)                  | Record architecture decisions                                            | accepted |
| [0002](0002-python-services-instead-of-go.md)                  | Python 3.14 and FastAPI for every service, not Go                        | accepted |
| [0003](0003-runs-on-resana-core-v2.md)                         | Vaght runs on Resana Core v2                                             | accepted |
| [0004](0004-exclusion-constraint-for-double-booking.md)        | The database refuses a double booking                                    | accepted |
| [0005](0005-a-pure-slot-engine-in-wall-clock-time.md)          | A pure slot engine that thinks in wall-clock time                        | accepted |
| [0006](0006-no-ai-in-the-mvp.md)                               | No AI in the booking path, and none in the MVP                           | accepted |
| [0007](0007-calendar-providers-behind-settings.md)             | Calendar providers behind settings, with a stand-in for tests            | accepted |
| [0008](0008-abuse-controls-without-third-party-services.md)    | Rate limits by IP and device, proof-of-work instead of a captcha         | accepted |
| [0009](0009-web-session-in-httponly-cookies-with-refresh.md)   | The browser never sees a token: session cookies in a BFF                 | accepted |
| [0010](0010-thin-events-with-core-v2-contracts.md)             | Thin CloudEvents with Core v2 contracts                                  | accepted |
| [0011](0011-holidays-versioned-and-published-by-two-people.md) | Holidays and sudden closures: versioned and published by a second person | accepted |
| [0012](0012-public-pages-stream-behind-suspense.md)            | Public pages are server rendered and stream behind Suspense              | accepted |
| [0013](0013-in-process-core-stand-in.md)                       | An in-process stand-in for Core in tests and standalone runs             | accepted |
| [0014](0014-guest-data-minimisation-and-retention.md)          | Guest data: minimum collected, anonymised after the period               | accepted |
