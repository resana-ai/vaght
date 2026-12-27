{{/*
Config, secrets (Vault via External Secrets), ServiceAccount, ServiceMonitors, CronJobs, the PreSync
migration Job, CloudNativePG, Sloth SLOs, Grafana dashboards and the helm test.
*/}}

{{- define "resana-service.configmap" -}}
apiVersion: v1
kind: ConfigMap
metadata:
  name: {{ include "resana-service.fullname" . }}-config
  annotations:
    argocd.argoproj.io/sync-wave: "-2" # before the migration, which needs it
  labels:
    {{- include "resana-service.labels" . | nindent 4 }}
data:
  {{- range $k, $v := .Values.config }}
  {{ $k }}: {{ tpl (toString $v) $ | quote }}
  {{- end }}
{{- end -}}

{{- define "resana-service.serviceaccount" -}}
apiVersion: v1
kind: ServiceAccount
metadata:
  name: {{ include "resana-service.fullname" . }}
  annotations:
    argocd.argoproj.io/sync-wave: "-2" # before the migration, which needs it
  labels:
    {{- include "resana-service.labels" . | nindent 4 }}
automountServiceAccountToken: false
{{- end -}}

{{/* Secrets never live in Git: External Secrets Operator reads them from Vault (§11.5). The
database URL is assembled from the same credentials CloudNativePG bootstraps the owner with. */}}
{{- define "resana-service.externalsecrets" -}}
{{- $fullname := include "resana-service.fullname" . -}}
{{- $s := .Values.secrets -}}
apiVersion: external-secrets.io/v1
kind: ExternalSecret
metadata:
  name: {{ $fullname }}-secrets
  annotations:
    argocd.argoproj.io/sync-wave: "-2" # before the migration, which needs it
  labels:
    {{- include "resana-service.labels" . | nindent 4 }}
spec:
  refreshInterval: {{ $s.refreshInterval | default "1h" }}
  secretStoreRef: { kind: {{ $s.storeKind | default "ClusterSecretStore" }}, name: {{ $s.store }} }
  target:
    name: {{ $fullname }}-secrets
    creationPolicy: Owner
    {{- with $s.databaseUrlKey }}
    template:
      engineVersion: v2
      mergePolicy: Merge
      data:
        {{ . }}: {{ printf "postgresql+asyncpg://{{ .pg_username }}:{{ .pg_password | urlquery }}@%s-pg-pooler-rw:5432/%s" $fullname ($.Values.postgres.database | default $fullname) | quote }}
    {{- end }}
  dataFrom:
    - extract: { key: {{ $s.path }} }
{{- if .Values.postgres.enabled }}
---
apiVersion: external-secrets.io/v1
kind: ExternalSecret
metadata:
  name: {{ $fullname }}-pg-owner
  annotations:
    argocd.argoproj.io/sync-wave: "-2" # before the migration, which needs it
  labels:
    {{- include "resana-service.labels" . | nindent 4 }}
spec:
  refreshInterval: {{ $s.refreshInterval | default "1h" }}
  secretStoreRef: { kind: {{ $s.storeKind | default "ClusterSecretStore" }}, name: {{ $s.store }} }
  target:
    name: {{ $fullname }}-pg-owner
    creationPolicy: Owner
    template:
      type: kubernetes.io/basic-auth
      engineVersion: v2
      data:
        username: "{{ "{{" }} .pg_username {{ "}}" }}"
        password: "{{ "{{" }} .pg_password {{ "}}" }}"
  data:
    - { secretKey: pg_username, remoteRef: { key: {{ $s.path }}, property: pg_username } }
    - { secretKey: pg_password, remoteRef: { key: {{ $s.path }}, property: pg_password } }
{{- end }}
{{- end -}}

{{- define "resana-service.servicemonitors" -}}
{{- $fullname := include "resana-service.fullname" . -}}
{{- range $name, $c := .Values.components }}
{{- if and $c.enabled $c.port $c.metrics }}
---
apiVersion: monitoring.coreos.com/v1
kind: ServiceMonitor
metadata:
  name: {{ $fullname }}-{{ $name }}
  labels:
    {{- include "resana-service.componentLabels" (dict "root" $ "name" $name) | nindent 4 }}
spec:
  selector:
    matchLabels:
      {{- include "resana-service.componentSelector" (dict "root" $ "name" $name) | nindent 6 }}
  endpoints:
    - { port: http, path: {{ $c.metricsPath | default "/metrics" }}, interval: 30s }
{{- end }}
{{- end }}
{{- end -}}

{{/* Pod spec shared by CronJobs, the migration Job and the helm test. */}}
{{- define "resana-service.jobPod" -}}
{{- $root := .root -}}
{{- $c := index $root.Values.components .component -}}
metadata:
  labels:
    {{- include "resana-service.selectorLabels" $root | nindent 4 }}
    app.kubernetes.io/component: {{ .label }}
    resana.ai/role: job
    resana.ai/workload: product
spec:
  restartPolicy: Never
  serviceAccountName: {{ include "resana-service.fullname" $root }}
  automountServiceAccountToken: false
  enableServiceLinks: false
  securityContext:
    {{- include "resana-service.podSecurityContext" $root | nindent 4 }}
  containers:
    - name: {{ .label }}
      image: {{ include "resana-service.image" (dict "root" $root "name" .component "c" $c) | quote }}
      imagePullPolicy: {{ $root.Values.image.pullPolicy | default "IfNotPresent" }}
      {{- with .command }}
      command: {{- toYaml . | nindent 8 }}
      {{- end }}
      {{- with .args }}
      args: {{- toYaml . | nindent 8 }}
      {{- end }}
      envFrom:
        {{- include "resana-service.envFrom" $root | nindent 8 }}
      env:
        - { name: OTEL_SERVICE_NAME, value: {{ printf "%s-%s" (include "resana-service.fullname" $root) .label | quote }} }
      resources: {{- toYaml (.resources | default $root.Values.jobResources) | nindent 8 }}
      securityContext:
        {{- include "resana-service.containerSecurityContext" $root | nindent 8 }}
      volumeMounts:
        - { name: tmp, mountPath: /tmp }
  volumes:
    - name: tmp
      emptyDir: { sizeLimit: 256Mi }
{{- end -}}

{{/* One CronJob per row of the product doc's "background jobs" table; Asia/Tehran time. */}}
{{- define "resana-service.cronjobs" -}}
{{- $fullname := include "resana-service.fullname" . -}}
{{- range $job := .Values.cronJobs }}
---
apiVersion: batch/v1
kind: CronJob
metadata:
  name: {{ $fullname }}-{{ $job.name }}
  labels:
    {{- include "resana-service.labels" $ | nindent 4 }}
    app.kubernetes.io/component: {{ $job.name }}
spec:
  schedule: {{ $job.schedule | quote }}
  timeZone: Asia/Tehran
  concurrencyPolicy: Forbid
  startingDeadlineSeconds: 600
  successfulJobsHistoryLimit: 3
  failedJobsHistoryLimit: 5
  {{- with $job.suspend }}
  suspend: {{ . }}
  {{- end }}
  jobTemplate:
    spec:
      backoffLimit: {{ $job.backoffLimit | default 2 }}
      activeDeadlineSeconds: {{ $job.activeDeadlineSeconds | default 3600 }}
      template:
        {{- include "resana-service.jobPod" (dict "root" $ "component" ($job.component | default "api") "label" $job.name "args" $job.args "resources" $job.resources) | nindent 8 }}
{{- end }}
{{- end -}}

{{/* Database migration before each Argo CD sync (expand/contract, never destructive). */}}
{{- define "resana-service.migrations" -}}
{{- $m := .Values.migrations -}}
{{- if $m.enabled }}
apiVersion: batch/v1
kind: Job
metadata:
  name: {{ include "resana-service.fullname" . }}-migrate-{{ .Release.Revision }}
  labels:
    {{- include "resana-service.labels" . | nindent 4 }}
    app.kubernetes.io/component: migrate
  annotations:
    argocd.argoproj.io/hook: Sync
    argocd.argoproj.io/sync-wave: "-1"
    argocd.argoproj.io/hook-delete-policy: BeforeHookCreation,HookSucceeded
    # on a first install the settings, secrets and account it uses exist only after the release's own objects
    helm.sh/hook: post-install,pre-upgrade
    helm.sh/hook-delete-policy: before-hook-creation,hook-succeeded
spec:
  backoffLimit: 1
  activeDeadlineSeconds: 900
  ttlSecondsAfterFinished: 86400
  template:
    {{- include "resana-service.jobPod" (dict "root" . "component" ($m.component | default "api") "label" "migrate" "args" $m.args) | nindent 4 }}
{{- end }}
{{- end -}}

{{/* One PostgreSQL cluster per product (CloudNativePG) with PgBouncer and WAL archiving (§11.6). */}}
{{- define "resana-service.postgres" -}}
{{- $fullname := include "resana-service.fullname" . -}}
{{- $pg := .Values.postgres -}}
{{- if $pg.enabled }}
apiVersion: postgresql.cnpg.io/v1
kind: Cluster
metadata:
  name: {{ $fullname }}-pg
  annotations:
    argocd.argoproj.io/sync-wave: "-2" # before the migration, which needs it
  labels:
    {{- include "resana-service.labels" . | nindent 4 }}
spec:
  instances: {{ $pg.instances | default 3 }}
  imageName: {{ $pg.image | default "ghcr.io/cloudnative-pg/postgresql:18" }}
  storage: { size: {{ $pg.storage | default "20Gi" }} }
  enableSuperuserAccess: false
  postgresql:
    parameters:
      {{- toYaml ($pg.parameters | default (dict "max_connections" "200" "shared_buffers" "512MB")) | nindent 6 }}
  bootstrap:
    initdb:
      database: {{ $pg.database | default $fullname }}
      owner: {{ $pg.owner | default $fullname }}
      secret: { name: {{ $fullname }}-pg-owner }
  {{- if $pg.backups.enabled }}
  plugins:
    - name: barman-cloud.cloudnative-pg.io     # WAL archive + base backups to S3
      isWALArchiver: true
      parameters: { barmanObjectName: {{ $pg.backups.objectStore }} }
  {{- end }}
  monitoring: { enablePodMonitor: true }
  affinity:
    topologyKey: topology.kubernetes.io/zone
---
apiVersion: postgresql.cnpg.io/v1
kind: Pooler
metadata:
  name: {{ $fullname }}-pg-pooler-rw
  annotations:
    argocd.argoproj.io/sync-wave: "-2" # the migration connects through it
  labels:
    {{- include "resana-service.labels" . | nindent 4 }}
spec:
  cluster: { name: {{ $fullname }}-pg }
  instances: {{ $pg.poolerInstances | default 2 }}
  type: rw
  pgbouncer:
    poolMode: transaction        # SET LOCAL app.tenant_id is per transaction, so this is safe
    parameters:
      max_client_conn: "1000"
      default_pool_size: "50"
      max_prepared_statements: "200"   # asyncpg uses protocol-level prepared statements
{{- if $pg.backups.enabled }}
---
apiVersion: postgresql.cnpg.io/v1
kind: ScheduledBackup
metadata:
  name: {{ $fullname }}-pg-daily
  labels:
    {{- include "resana-service.labels" . | nindent 4 }}
spec:
  schedule: "0 30 1 * * *"       # 01:30 every night (seconds field first)
  backupOwnerReference: self
  cluster: { name: {{ $fullname }}-pg }
  method: plugin
  pluginConfiguration: { name: barman-cloud.cloudnative-pg.io }
{{- end }}
{{- end }}
{{- end -}}

{{/* SLOs as code (Sloth) with burn-rate alerts that link to a runbook (§16.3). */}}
{{- define "resana-service.slos" -}}
{{- $fullname := include "resana-service.fullname" . -}}
{{- range $slo := .Values.slos }}
---
apiVersion: sloth.slok.dev/v1
kind: PrometheusServiceLevel
metadata:
  name: {{ $fullname }}-{{ $slo.component }}-{{ $slo.name }}
  labels:
    {{- include "resana-service.labels" $ | nindent 4 }}
spec:
  service: {{ $fullname }}-{{ $slo.component }}
  labels: { product: {{ $fullname }}, team: {{ $.Values.team | default $fullname }} }
  slos:
    - name: {{ $slo.name }}
      objective: {{ $slo.objective }}
      description: {{ $slo.description | quote }}
      sli:
        events:
          errorQuery: {{ tpl $slo.errorQuery (dict "service" (printf "%s-%s" $fullname $slo.component) "Template" $.Template) | quote }}
          totalQuery: {{ tpl $slo.totalQuery (dict "service" (printf "%s-%s" $fullname $slo.component) "Template" $.Template) | quote }}
      alerting:
        name: {{ $slo.alert }}
        annotations:
          runbook: {{ printf "https://github.com/resana-ai/%s/blob/main/docs/runbooks/%s.md" $fullname $slo.runbook | quote }}
        pageAlert: { labels: { severity: page } }
        ticketAlert: { labels: { severity: ticket } }
{{- end }}
{{- end -}}

{{/* Grafana dashboards from the product chart's dashboards/*.json, loaded by the sidecar. */}}
{{- define "resana-service.dashboards" -}}
{{- $fullname := include "resana-service.fullname" . -}}
{{- range $path, $_ := .Files.Glob "dashboards/*.json" }}
---
apiVersion: v1
kind: ConfigMap
metadata:
  name: {{ $fullname }}-dashboard-{{ base $path | trimSuffix ".json" }}
  labels:
    {{- include "resana-service.labels" $ | nindent 4 }}
    grafana_dashboard: "1"
data:
  {{ base $path }}: |-
    {{- $.Files.Get $path | nindent 4 }}
{{- end }}
{{- end -}}

{{/* helm test: every component with a readiness probe answers through its Service. */}}
{{- define "resana-service.smoketest" -}}
{{- $fullname := include "resana-service.fullname" . -}}
{{- $urls := list -}}
{{- range $name, $c := .Values.components }}
{{- if and $c.enabled $c.port $c.probes }}
{{- $urls = append $urls (printf "http://%s-%s:%v%s" $fullname $name $c.port $c.probes.readiness) -}}
{{- end }}
{{- end }}
apiVersion: v1
kind: Pod
metadata:
  name: {{ $fullname }}-smoke
  labels:
    {{- include "resana-service.labels" . | nindent 4 }}
    app.kubernetes.io/component: smoke
    resana.ai/role: job
  annotations:
    helm.sh/hook: test
    helm.sh/hook-delete-policy: before-hook-creation,hook-succeeded
spec:
  {{- $pod := include "resana-service.jobPod" (dict "root" . "component" (.Values.smokeTest.component | default "api") "label" "smoke" "command" (list "python" "-c" (printf "import urllib.request\nfor url in %s:\n    urllib.request.urlopen(url, timeout=10).read()\n    print('ok', url)" (toJson $urls)))) | fromYaml }}
  {{- toYaml $pod.spec | nindent 2 }}
{{- end -}}
