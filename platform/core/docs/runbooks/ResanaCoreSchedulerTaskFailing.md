# ResanaCoreSchedulerTaskFailing

**What it means.** One scheduler job failed more than 3 times in 30 minutes
(`core_scheduler_job_runs_total{outcome="error"}`). The `task` label names it:

| task | Does |
|---|---|
| `outreach` | Sends the next due outreach steps |
| `contact_requests` | Expires unanswered contact requests |
| `cleanup` | Deletes expired codes, sessions and idempotency records, published outbox rows older than `CORE_OUTBOX_RETENTION_DAYS`, and delivered or dead-lettered bot updates older than `CORE_MESSENGER_UPDATE_RETENTION_DAYS` |
| `backlog` | Measures `core_backlog{queue}` |
| `approvals` | Expires overdue approvals so their runs go on |
| `sandboxes` | Closes code sandboxes whose time is over and meters them (when `CORE_SANDBOX_PROVIDER` is set) |
| `erasure` | Erases accounts whose deletion grace window ended (docs/contract.md, Account erasure) |
| `retention` | Deletes files whose `retain_until` has passed (data exports, after 30 days): the blob from object storage, then the row |
| `messenger_poll` | Long-polls `getUpdates` for bots whose updates Core polls (`CORE_MESSENGER_UPDATES`) |

The leader also refreshes the AI model catalog. That refresh is not one of these jobs: its failures
are logged by the AI layer and do not raise this alert.

**Check.** Find the leader (`/readyz` on port 8020 says `"role": "leader"`). Its log has
`core.loop_failed` with `loop=<task>` and the traceback.

**Fix**

- Database errors: see [ResanaCoreApiDown](ResanaCoreApiDown.md).
- `erasure`: the log has `core.erasure_failed` with the `dsr_id` and the cause. Each account is
  one transaction, so a failed one changed nothing and is retried on the next run, and the others
  went through. The usual cause is object storage (MinIO/S3) refusing or timing out a delete: fix
  storage, and the next run (`CORE_SCHEDULER_ERASURE_SECONDS`) finishes the erasure. Never edit the
  request or the user row by hand.
- `retention`: the log has `files.purge_failed` with the `file_id` and the cause. The blob is
  deleted before the row, so a file whose blob could not be deleted keeps its row and is retried
  on the next run (`CORE_SCHEDULER_RETENTION_SECONDS`), and the others went through. The usual
  cause is object storage refusing or timing out a delete: fix storage. Never delete the rows by
  hand, because their blobs would stay in the bucket.
- `messenger_poll`: one bot's failure is logged as `messenger.poll_failed` and does not fail the
  job; a token Telegram or Bale revoked marks the connection `error` (`core.connection.failed`)
  and polling it stops. A 409 from Telegram means a webhook is still set for the bot or another
  poller uses its token: only one Core scheduler leader may poll a bot.
- A bug in one job: the other jobs keep running, because each job runs and fails on its own. File
  it with the log lines.
