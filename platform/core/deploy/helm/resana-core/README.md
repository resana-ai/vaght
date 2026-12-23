# resana-core Helm chart

Deploys Resana Core: one image in five roles, plus the pieces that run them in production.

| Object | What it is for |
|---|---|
| `Deployment/<release>-api`, `Service`, `Ingress`, `HorizontalPodAutoscaler` | OAuth/OIDC, the Platform API, Core's pages and `/mcp`, on port 8080 |
| `Deployment/<release>-worker`, `Service`, `Service/<release>-smtp`, KEDA `ScaledObject` | Outbox relay, deliveries (webhooks, bot updates), scans, inbound SMTP and product events. `/metrics` is on 8019 and mail on 2525 behind the `-smtp` LoadBalancer on port 25 |
| `Deployment/<release>-scheduler`, `Service` | Timed jobs, run by one leader at a time; port 8020 |
| `Deployment/<release>-agents`, `Service`, KEDA `ScaledObject` | Core-executed agent runs, on port 8029 |
| `Job/<release>-migrate` (Helm hook) | `resana-core migrate` before each install and upgrade |
| `PodDisruptionBudget` × 4, `NetworkPolicy` × 5 | Voluntary disruptions; ingress and egress per role |
| `ServiceMonitor`, `PrometheusRule` | Scraping every role, and 9 alerts with [runbooks](../../../docs/runbooks) |
| CNPG `Cluster` and `Pooler` (optional) | Postgres with a PgBouncer pooler in transaction mode |

Requirements:
- Kubernetes 1.27 or newer;
- for the options you turn on: an ingress controller (the examples use ingress-nginx and
  cert-manager), KEDA 2.12 or newer, the Prometheus Operator CRDs, and the CloudNativePG operator
  1.22 or newer.

## Install

```bash
# A Secret you manage, holding CORE_SECRET_KEY and the other secret settings (see below)
kubectl -n resana-core create secret generic resana-core-env --from-env-file=core.env

helm upgrade --install core deploy/helm/resana-core -n resana-core --create-namespace \
  -f deploy/helm/resana-core/values-production.yaml \
  --set image.tag=<release> --timeout 15m
```

`--timeout 15m` leaves room for a first install with CNPG. The cluster and its pooler must be up
before the migration Job can connect. With CNPG enabled, the migration runs as a `post-install` hook
on the first install (Postgres does not exist before it) and as `pre-upgrade` afterwards. Without
CNPG it runs `pre-install` and `pre-upgrade`. Migrations take a Postgres advisory lock, so a
re-run hook waits instead of racing.

Smallest working values: `publicUrl` plus `existingSecret`, see
[`ci/minimal-values.yaml`](ci/minimal-values.yaml). `make helm-lint` and `make helm-template` lint
and render the chart with the default, minimal and production values.

## Values

### Settings

| Value | Default | Meaning |
|---|---|---|
| `publicUrl` | required | `CORE_PUBLIC_URL`. The ingress host defaults to its host |
| `issuer` | `publicUrl` | `CORE_ISSUER` |
| `internalUrl` | `http://<fullname>-api.<namespace>.svc` (with the port unless 80) | `CORE_INTERNAL_URL`: file links a product's server asks for with `for=service` |
| `coreEnv` | `production` | `CORE_ENV`. Production refuses a short secret key, insecure cookies and a missing SMTP host |
| `config` | see `values.yaml` | Plain `CORE_*` settings, rendered into a ConfigMap. Every setting is listed in the main README, under Configuration |
| `existingSecret` | `""` | A Secret loaded whole as environment |
| `secret.create`, `secret.values` | `false`, `{}` | Lets the chart create that Secret, for trying the chart only |
| `extraEnv`, `extraEnvFrom` | `[]` | Added to every role |

Put these in the Secret:
- `CORE_SECRET_KEY`;
- `CORE_DATABASE_URL` and `CORE_DATABASE_DIRECT_URL`, unless CNPG is enabled;
- `CORE_SMTP_PASSWORD`;
- `CORE_S3_ACCESS_KEY` and `CORE_S3_SECRET_KEY`;
- the SMS provider's key;
- the product client secrets (`CORE_CLIENT_SECRET_<CLIENT>`);
- the upstream sign-in secrets (`CORE_GOOGLE_CLIENT_SECRET`, …);
- `OPENROUTER_API_KEY`.

The chart fills in:
- `CORE_ENV`, `CORE_PUBLIC_URL` and `CORE_ISSUER`;
- the database URLs, when CNPG is enabled;
- `CORE_METRICS_TOKEN`, from `metrics.token`;
- `CORE_MCP_ALLOWED_HOSTS`. `/mcp` checks the Host header, and products in the cluster call the API
  Service by name, so this lists `<release>-api` and its namespace-qualified forms unless `config`
  sets it.

### Roles

| Value | Default | Meaning |
|---|---|---|
| `api.workers` | `1` | Uvicorn processes per pod. Prefer more pods |
| `api.autoscaling.*` | 2–6 pods, CPU 65 %, memory 80 % | HPA (autoscaling/v2). Scales up fast; scales down by at most 20 % a minute after 5 stable minutes |
| `api.ingress.*` | off | Class, annotations (rate limits, TLS) and host |
| `worker.replicas` | `2` | Ignored when `worker.keda.enabled` |
| `worker.keda.*` | off | Kafka lag of the `resana-core` group, and `core_backlog` for outbox, messages, webhooks, messenger and scans |
| `worker.inboundSmtp.*` | on, LoadBalancer :25 | Point the MX record of `CORE_INBOUND_DOMAIN` here. `externalTrafficPolicy: Local` keeps sender addresses |
| `scheduler.replicas` | `2` | One leader and one standby. More only add standbys |
| `agents.enabled`, `agents.replicas`, `agents.concurrency` | on, `2`, setting default (4) | Agent workers and runs per pod |
| `agents.keda.*` | off | Scales on `core_backlog{queue="agent_runs"}`. Set `threshold` to the concurrency |
| `<role>.resources`, `<role>.pdb`, `<role>.terminationGracePeriodSeconds` | see `values.yaml` | Per role |
| `migrations.enabled` | `true` | The migration hook Job |

### Database

| Value | Default | Meaning |
|---|---|---|
| `postgres.cnpg.enabled` | `false` | Create a CNPG `Cluster` named `<release>-pg`, with database and owner `core` |
| `postgres.cnpg.instances`, `storage`, `walStorage`, `resources`, `parameters` | 3 instances | Sizing and `postgresql.conf` |
| `postgres.cnpg.backup` | `{}` | Passed to the Cluster's `spec.backup` (barman object store) |
| `postgres.cnpg.pooler.*` | on, transaction mode | A CNPG `Pooler` (PgBouncer) named `<release>-pg-pooler-rw` |

With CNPG enabled, every role reads the app user's credentials from the `<release>-pg-app` Secret
that CNPG creates. Two URLs are built from them:
- `CORE_DATABASE_URL` points at the pooler and carries ordinary traffic;
- `CORE_DATABASE_DIRECT_URL` points at `<release>-pg-rw`. It carries what a transaction-mode pooler
  cannot: migrations, `LISTEN/NOTIFY` for the outbox relay, and the scheduler's session advisory
  lock.

asyncpg's prepared statements work through PgBouncer because the pooler sets
`max_prepared_statements` (PgBouncer 1.21 or newer).

Without CNPG, put both URLs in the Secret. If `CORE_DATABASE_URL` points at a pooler you run,
`CORE_DATABASE_DIRECT_URL` must point at Postgres itself.

### Metrics, alerts and network

| Value | Default | Meaning |
|---|---|---|
| `metrics.token.secretName`, `secretKey` | `""`, `metrics-token` | `CORE_METRICS_TOKEN`. When it is set, the API's public `/metrics` needs this bearer token, and the ServiceMonitor sends it |
| `metrics.serviceMonitor.*` | off | Scrapes every role's Service labelled `resana.ai/metrics` |
| `metrics.prometheusRule.*` | off | The alerts: `errorRatio` (0.05), `latencySeconds` p95 (1), `backlog` (1000) and `runbookBaseUrl` |
| `networkPolicy.enabled` | off | Only the ingress controller, the namespace itself and `apiFrom` reach the API. Only `metricsFrom` reaches the other roles' ports. Inbound SMTP is open on 2525 |
| `networkPolicy.egress.cluster` | 5432, 9092/9093, 6379, 3310, 9000, 8000, 80, 443 | In-cluster destinations: Postgres or the pooler, Kafka, Valkey, ClamAV, MinIO and products' MCP endpoints |
| `networkPolicy.egress.internet`, `internetPorts` | on; 443, 80, 587, 465, 25 | Public addresses only. Private ranges stay closed, so org webhooks cannot reach the cluster |

## Sizing: `values-production.yaml`

The production values target about **a million registered people** across the six products. The
assumptions:
- 10 % are active on a given day;
- traffic peaks at about **2,000 requests/s at Core**, with bursts to 5,000/s.

Products validate Core's tokens themselves against the JWKS. So Core sees:
- sign-ins and token refreshes;
- products' Platform API calls (messages, files, events, entitlements);
- Core's own pages.

It does not see every product request.

| Part | Size | Why |
|---|---|---|
| API | HPA 4–30 pods; each pod requests 1 CPU and 1 GiB, with a 1.5 GiB limit and one uvicorn process | A pod serves a few hundred requests/s of Core's mix. 30 pods cover the 5,000/s bursts with headroom, and 4 pods keep a zone failure survivable |
| Edge rate limits | ingress-nginx: 30 req/s per client address, burst ×5, 50 connections, and `CORE_RATELIMIT_LOGIN_PER_MINUTE=10` in Core (Valkey) | Stops credential stuffing and scraping at the edge. Products call the API Service inside the cluster, so these limits do not apply to them |
| Workers | KEDA 3–24 pods (0.5 CPU, 1 GiB), on lag over 500 or backlog over 1,000 | Mail, SMS and webhook delivery is I/O-bound. Kafka consumption is capped by the 12 partitions, so pods beyond 12 only drain Postgres-backed queues |
| Scheduler | 2 pods | One leader and one standby. Its jobs are small and periodic |
| Agents | KEDA 2–20 pods, 4 runs each | Runs mostly wait on models and tools. 80 runs at once is far above expected use, and the limit is what bounds model spend |
| Kafka topics | 12 partitions, replication factor 3 (`CORE_KAFKA_TOPIC_PARTITIONS`, `CORE_KAFKA_REPLICATION_FACTOR`) | Up to 12 parallel consumers per group. Survives losing a broker |
| Postgres (CNPG) | 3 instances (8 vCPU, 32 GiB each); 500 Gi data and 100 Gi WAL on SSD; `max_connections` 400; `shared_buffers` 8 GB; 30-day backups to S3 | Holds the identity, org, message, file-metadata, outbox and AI-ledger tables for a million people with room to grow. Two replicas give failover and read capacity |
| PgBouncer | 3 pooler pods; transaction mode; `max_client_conn` 2000; `default_pool_size` 35 (+10 reserve) per pod | Clients: 30 API + 24 worker + 20 agents + 2 scheduler pods, each with up to `CORE_DB_POOL_SIZE` + `CORE_DB_MAX_OVERFLOW` = 20 connections, about 1,500 at most. Servers: 3 × 45 = 135, which leaves Postgres room for the direct connections (worker `LISTEN`s, the scheduler lock and migrations) and CNPG's own |
| Alerts | error ratio 2 %, p95 0.75 s, backlog 5,000 | Tighter than the defaults for a large install |

To grow past this, change the numbers in this order:
1. the API's `maxReplicas`, with `max_client_conn` raised to match;
2. the pooler's `default_pool_size`, within `max_connections`;
3. Postgres CPU and memory;
4. Kafka partitions, which need a topic change: Core creates topics but does not grow them.

The ingress limits, `CORE_RATELIMIT_*` settings and per-org AI budgets
(`CORE_AI_DEFAULT_MONTHLY_*`) are the load-shedding controls.
