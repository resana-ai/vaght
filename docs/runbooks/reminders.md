# Runbook: reminders

Reminders are rows in `reminders`; the `reminders` job (every minute) sends the due ones through Core's
`POST /messages` (guest) and `POST /notifications` (host, in-app) with an `Idempotency-Key`. Target:
within two minutes of the planned time for 99 % of them.

| Symptom                   | Check                                                                                                                                                                                   |
| ------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| «I never got the SMS»     | the plan's `sms_monthly` quota: Core answers `402 quota_exceeded`, the reminder falls back to e-mail (`status = 'fell_back'`, `error = 'sms:quota-exceeded'`). The free plan has no SMS |
| Nothing sent at night     | quiet hours 22:00-08:00 in the guest's zone: the reminder moves to 21:00 the evening before; OTP and sudden-closure alerts to hosts are exempt                                          |
| Late reminders            | the CronJob lags: `kubectl get cronjob vaght-reminders`, then the job log; a backlog is sent in order of `send_at`                                                                      |
| Delivery failed           | `core.message.failed` moves the reminder to the guest's next channel                                                                                                                    |
| A guest moved the booking | the schedule is rebuilt: old reminders are `skipped`                                                                                                                                    |

In dev, an SMS is a mail to `<digits>@sms.localhost` in Mailpit.
