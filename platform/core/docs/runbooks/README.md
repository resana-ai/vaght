# Runbooks

One page per alert in the chart's PrometheusRule (`deploy/helm/resana-core/templates/monitoring.yaml`).
Each alert's `runbook_url` points here. The commands assume the release is `core` in namespace
`resana-core`; replace both with yours.

| Alert | Severity | Page |
|---|---|---|
| ResanaCoreApiDown | critical | [ResanaCoreApiDown.md](ResanaCoreApiDown.md) |
| ResanaCoreApiErrors | warning | [ResanaCoreApiErrors.md](ResanaCoreApiErrors.md) |
| ResanaCoreApiSlow | warning | [ResanaCoreApiSlow.md](ResanaCoreApiSlow.md) |
| ResanaCoreWorkerDown | critical | [ResanaCoreWorkerDown.md](ResanaCoreWorkerDown.md) |
| ResanaCoreAgentsDown | critical | [ResanaCoreAgentsDown.md](ResanaCoreAgentsDown.md) |
| ResanaCoreSchedulerNoLeader | critical | [ResanaCoreSchedulerNoLeader.md](ResanaCoreSchedulerNoLeader.md) |
| ResanaCoreSchedulerTaskFailing | warning | [ResanaCoreSchedulerTaskFailing.md](ResanaCoreSchedulerTaskFailing.md) |
| ResanaCoreBacklog | warning | [ResanaCoreBacklog.md](ResanaCoreBacklog.md) |
| ResanaCorePodRestarting | warning | [ResanaCorePodRestarting.md](ResanaCorePodRestarting.md) |

Useful everywhere:

```bash
kubectl -n resana-core get pods -l app.kubernetes.io/instance=core -o wide
kubectl -n resana-core logs deploy/core-api --since=15m | grep -E '"level": "(error|critical)"'
kubectl -n resana-core exec deploy/core-api -- python -c \
  "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8080/readyz').read().decode())"
```

The API's `/readyz` checks the database and file storage and names the one that failed
(`"checks": {"database": false}`). The other roles answer `/readyz` on their own port (worker 8019,
scheduler 8020, agents 8029) once they have started. The scheduler's answer also says whether it
leads.
