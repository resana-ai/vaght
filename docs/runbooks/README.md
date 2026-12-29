# Runbooks

One runbook per alert; every SLO's `runbook` value in `deploy/helm/vaght/values.yaml` links here.

| Alert                  | Runbook                                      |
| ---------------------- | -------------------------------------------- |
| `VaghtApiAvailability` | [api-availability.md](api-availability.md)   |
| `VaghtApiLatency`      | [api-latency.md](api-latency.md)             |
| `VaghtSlotLatency`     | [slot-latency.md](slot-latency.md)           |
| `VaghtBookingLatency`  | [booking-integrity.md](booking-integrity.md) |
| `VaghtCalendarSync`    | [calendar-sync.md](calendar-sync.md)         |

Product operations:

| Situation                                                                                        | Runbook                                                  |
| ------------------------------------------------------------------------------------------------ | -------------------------------------------------------- |
| «The slot shows twice», a booking that disagrees with a calendar, holds that do not expire       | [booking-integrity.md](booking-integrity.md)             |
| A host's busy time is stale, a calendar is revoked, an event was not written                     | [calendar-sync.md](calendar-sync.md)                     |
| «I never got the reminder», SMS quota used up, quiet hours                                       | [reminders.md](reminders.md)                             |
| An official notice of a sudden closure arrived (target: entered within 30 minutes, at night too) | [sudden-closure.md](sudden-closure.md)                   |
| Next year's holidays are due (before the end of Bahman), a lunar day is announced                | [holidays.md](holidays.md)                               |
| Events do not reach Kafka, Kadr or Niroo do not see a booking                                    | [event-relay.md](event-relay.md)                         |
| Before a release, after losing data, or when a release must be undone                            | [backup-restore-rollback.md](backup-restore-rollback.md) |
