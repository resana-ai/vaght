{{- define "rc.name" -}}
{{- default .Chart.Name .Values.nameOverride | trunc 63 | trimSuffix "-" -}}
{{- end -}}

{{- define "rc.fullname" -}}
{{- if .Values.fullnameOverride -}}
{{- .Values.fullnameOverride | trunc 63 | trimSuffix "-" -}}
{{- else -}}
{{- $name := default .Chart.Name .Values.nameOverride -}}
{{- if contains $name .Release.Name -}}
{{- .Release.Name | trunc 63 | trimSuffix "-" -}}
{{- else -}}
{{- printf "%s-%s" .Release.Name $name | trunc 63 | trimSuffix "-" -}}
{{- end -}}
{{- end -}}
{{- end -}}

{{- define "rc.selectorLabels" -}}
app.kubernetes.io/name: {{ include "rc.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end -}}

{{- define "rc.labels" -}}
helm.sh/chart: {{ printf "%s-%s" .Chart.Name .Chart.Version | replace "+" "_" }}
{{ include "rc.selectorLabels" . }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
app.kubernetes.io/part-of: resana
{{- end -}}

{{/* (dict "ctx" $ "component" "api") */}}
{{- define "rc.componentSelector" -}}
{{ include "rc.selectorLabels" .ctx }}
app.kubernetes.io/component: {{ .component }}
{{- end -}}

{{- define "rc.componentLabels" -}}
{{ include "rc.labels" .ctx }}
app.kubernetes.io/component: {{ .component }}
{{- end -}}

{{- define "rc.image" -}}
{{- printf "%s:%s" .Values.image.repository (.Values.image.tag | default .Chart.AppVersion) -}}
{{- end -}}

{{- define "rc.serviceAccountName" -}}
{{- if .Values.serviceAccount.create -}}
{{- default (include "rc.fullname" .) .Values.serviceAccount.name -}}
{{- else -}}
{{- default "default" .Values.serviceAccount.name -}}
{{- end -}}
{{- end -}}

{{- define "rc.publicUrl" -}}
{{- required "publicUrl is required (CORE_PUBLIC_URL, e.g. https://core.example.com)" .Values.publicUrl | trimSuffix "/" -}}
{{- end -}}

{{- define "rc.secretName" -}}
{{- if .Values.existingSecret -}}
{{- .Values.existingSecret -}}
{{- else -}}
{{- printf "%s-env" (include "rc.fullname" .) -}}
{{- end -}}
{{- end -}}

{{- define "rc.hasSecret" -}}
{{- if or .Values.existingSecret .Values.secret.create -}}true{{- end -}}
{{- end -}}

{{- define "rc.cnpgName" -}}
{{- printf "%s-pg" (include "rc.fullname" .) | trunc 50 | trimSuffix "-" -}}
{{- end -}}

{{- define "rc.poolerName" -}}
{{- printf "%s-pooler-rw" (include "rc.cnpgName" .) -}}
{{- end -}}

{{/* The ConfigMap's data; also rendered into the migration hook's copy. */}}
{{- define "rc.configData" -}}
CORE_ENV: {{ .Values.coreEnv | quote }}
CORE_PUBLIC_URL: {{ include "rc.publicUrl" . | quote }}
CORE_ISSUER: {{ .Values.issuer | default (include "rc.publicUrl" .) | trimSuffix "/" | quote }}
{{- if not (hasKey .Values.config "CORE_INTERNAL_URL") }}
{{- /* File links for product servers in the cluster: the API Service, not the ingress. */}}
{{- $port := int .Values.api.service.port }}
{{- $svc := printf "http://%s-api.%s.svc" (include "rc.fullname" .) .Release.Namespace }}
CORE_INTERNAL_URL: {{ .Values.internalUrl | default (ternary $svc (printf "%s:%d" $svc $port) (eq $port 80)) | trimSuffix "/" | quote }}
{{- end }}
{{- if not (hasKey .Values.config "CORE_MCP_ALLOWED_HOSTS") }}
{{- /* /mcp checks the Host header; products in the cluster call the API Service by name. */}}
{{- $api := printf "%s-api" (include "rc.fullname" .) }}
{{- $ns := .Release.Namespace }}
CORE_MCP_ALLOWED_HOSTS: {{ list $api (printf "%s.%s" $api $ns) (printf "%s.%s.svc" $api $ns) (printf "%s.%s.svc.cluster.local" $api $ns) | toJson | quote }}
{{- end }}
{{- range $key, $value := .Values.config }}
{{ $key }}: {{ $value | toString | quote }}
{{- end }}
{{- end -}}

{{/* Environment for every Core container. (dict "ctx" $ "suffix" "" "health" 8080) */}}
{{- define "rc.env" -}}
{{- $ := .ctx -}}
envFrom:
  - configMapRef:
      name: {{ include "rc.fullname" $ }}-config{{ .suffix }}
  {{- if include "rc.hasSecret" $ }}
  - secretRef:
      name: {{ include "rc.secretName" $ }}{{ if not $.Values.existingSecret }}{{ .suffix }}{{ end }}
  {{- end }}
  {{- with $.Values.extraEnvFrom }}
  {{- toYaml . | nindent 2 }}
  {{- end }}
env:
  {{- if .health }}
  - name: CORE_HEALTH_PORT
    value: {{ .health | quote }}
  {{- end }}
  {{- if $.Values.postgres.cnpg.enabled }}
  - name: PG_USER
    valueFrom: { secretKeyRef: { name: {{ include "rc.cnpgName" $ }}-app, key: username } }
  - name: PG_PASSWORD
    valueFrom: { secretKeyRef: { name: {{ include "rc.cnpgName" $ }}-app, key: password } }
  - name: CORE_DATABASE_DIRECT_URL
    value: postgresql+asyncpg://$(PG_USER):$(PG_PASSWORD)@{{ include "rc.cnpgName" $ }}-rw:5432/core
  - name: CORE_DATABASE_URL
    {{- if $.Values.postgres.cnpg.pooler.enabled }}
    value: postgresql+asyncpg://$(PG_USER):$(PG_PASSWORD)@{{ include "rc.poolerName" $ }}:5432/core
    {{- else }}
    value: $(CORE_DATABASE_DIRECT_URL)
    {{- end }}
  {{- end }}
  {{- if $.Values.metrics.token.secretName }}
  - name: CORE_METRICS_TOKEN
    valueFrom: { secretKeyRef: { name: {{ $.Values.metrics.token.secretName }}, key: {{ $.Values.metrics.token.secretKey }} } }
  {{- end }}
  {{- with $.Values.extraEnv }}
  {{- toYaml . | nindent 2 }}
  {{- end }}
{{- end -}}

{{/* Pod-level settings shared by every role. (dict "ctx" $ "component" "api"); "hook" true
for the migration Job, which runs before the release's ServiceAccount exists. */}}
{{- define "rc.podCommon" -}}
{{- $ := .ctx -}}
{{- if not .hook }}
serviceAccountName: {{ include "rc.serviceAccountName" $ }}
{{- end }}
automountServiceAccountToken: false
{{- with $.Values.imagePullSecrets }}
imagePullSecrets:
  {{- toYaml . | nindent 2 }}
{{- end }}
securityContext:
  {{- toYaml $.Values.podSecurityContext | nindent 2 }}
{{- with $.Values.priorityClassName }}
priorityClassName: {{ . }}
{{- end }}
{{- if and $.Values.topologySpread.enabled .component }}
topologySpreadConstraints:
  - maxSkew: {{ $.Values.topologySpread.maxSkew }}
    topologyKey: topology.kubernetes.io/zone
    whenUnsatisfiable: ScheduleAnyway
    labelSelector:
      matchLabels:
        {{- include "rc.componentSelector" (dict "ctx" $ "component" .component) | nindent 8 }}
  - maxSkew: {{ $.Values.topologySpread.maxSkew }}
    topologyKey: kubernetes.io/hostname
    whenUnsatisfiable: ScheduleAnyway
    labelSelector:
      matchLabels:
        {{- include "rc.componentSelector" (dict "ctx" $ "component" .component) | nindent 8 }}
{{- end }}
{{- with $.Values.nodeSelector }}
nodeSelector:
  {{- toYaml . | nindent 2 }}
{{- end }}
{{- with $.Values.tolerations }}
tolerations:
  {{- toYaml . | nindent 2 }}
{{- end }}
{{- with $.Values.affinity }}
affinity:
  {{- toYaml . | nindent 2 }}
{{- end }}
volumes:
  - name: tmp
    emptyDir:
      sizeLimit: {{ $.Values.tmpSizeLimit }}
{{- end -}}

{{- define "rc.podAnnotations" -}}
checksum/config: {{ include "rc.configData" . | sha256sum }}
{{- if .Values.secret.create }}
checksum/secret: {{ toJson .Values.secret.values | sha256sum }}
{{- end }}
{{- with .Values.podAnnotations }}
{{ toYaml . }}
{{- end }}
{{- end -}}

{{/* Probes against a role's own port. (dict "port" "http") */}}
{{- define "rc.probes" -}}
startupProbe:
  httpGet: { path: /livez, port: {{ .port }} }
  periodSeconds: 2
  failureThreshold: 90
livenessProbe:
  httpGet: { path: /livez, port: {{ .port }} }
  periodSeconds: 10
  timeoutSeconds: 3
  failureThreshold: 6
readinessProbe:
  httpGet: { path: /readyz, port: {{ .port }} }
  periodSeconds: 5
  timeoutSeconds: 3
  failureThreshold: 3
{{- end -}}

{{/* Migrations run before install and upgrade, or after install when the chart creates the
database (it does not exist yet before install). */}}
{{- define "rc.migrationHook" -}}
{{- if .Values.postgres.cnpg.enabled -}}post-install,pre-upgrade{{- else -}}pre-install,pre-upgrade{{- end -}}
{{- end -}}

{{/* Egress shared by every role's NetworkPolicy. */}}
{{- define "rc.egress" -}}
egress:
  # DNS
  - to:
      - namespaceSelector: {}
        podSelector:
          matchLabels: { k8s-app: kube-dns }
    ports:
      - { port: 53, protocol: UDP }
      - { port: 53, protocol: TCP }
  {{- with .Values.networkPolicy.egress.cluster }}
  {{- toYaml . | nindent 2 }}
  {{- end }}
  {{- if .Values.networkPolicy.egress.internet }}
  - to:
      - ipBlock:
          cidr: 0.0.0.0/0
          except: [10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16, 100.64.0.0/10, 169.254.0.0/16, 127.0.0.0/8]
    ports:
      {{- range .Values.networkPolicy.egress.internetPorts }}
      - { port: {{ . }}, protocol: TCP }
      {{- end }}
  {{- end }}
{{- end -}}
