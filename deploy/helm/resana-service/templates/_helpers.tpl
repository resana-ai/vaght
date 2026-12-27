{{/*
resana-service — helpers. Product charts include the named templates below; nothing here renders on
its own (type: library).
*/}}

{{- define "resana-service.name" -}}
{{- .Chart.Name | trunc 63 | trimSuffix "-" -}}
{{- end -}}

{{/* Resource prefix: the release name, which Argo CD sets to the product name. */}}
{{- define "resana-service.fullname" -}}
{{- .Release.Name | trunc 50 | trimSuffix "-" -}}
{{- end -}}

{{- define "resana-service.selectorLabels" -}}
app.kubernetes.io/name: {{ include "resana-service.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end -}}

{{- define "resana-service.labels" -}}
{{ include "resana-service.selectorLabels" . }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
app.kubernetes.io/part-of: resana
helm.sh/chart: {{ printf "%s-%s" .Chart.Name .Chart.Version | replace "+" "_" }}
resana.ai/product: {{ include "resana-service.name" . }}
{{- end -}}

{{/* Labels of one component: (dict "root" $ "name" "api") */}}
{{- define "resana-service.componentLabels" -}}
{{ include "resana-service.labels" .root }}
app.kubernetes.io/component: {{ .name }}
{{- end -}}

{{- define "resana-service.componentSelector" -}}
{{ include "resana-service.selectorLabels" .root }}
app.kubernetes.io/component: {{ .name }}
{{- end -}}

{{/* Image of one component: (dict "root" $ "name" "api" "c" $component) */}}
{{- define "resana-service.image" -}}
{{- $img := .root.Values.image -}}
{{- $name := .c.image | default .name -}}
{{- $pins := $img.digests | default dict -}}
{{- $repo := printf "%s/%s/%s" $img.registry $img.repository $name -}}
{{- if hasKey $pins $name -}}
  {{- $digest := index $pins $name -}}
  {{- if not (regexMatch "^sha256:[0-9a-f]{64}$" $digest) -}}
    {{- fail (printf "Invalid image.digests.%s, expected sha256 and 64 lowercase hex characters" $name) -}}
  {{- end -}}
  {{- printf "%s@%s" $repo $digest -}}
{{- else if $img.requireDigests -}}
  {{- fail (printf "Missing image.digests.%s" $name) -}}
{{- else -}}
  {{- printf "%s:%s" $repo ($img.tag | default .root.Chart.AppVersion) -}}
{{- end -}}
{{- end -}}

{{- define "resana-service.podSecurityContext" -}}
runAsNonRoot: true
runAsUser: 10001
runAsGroup: 10001
fsGroup: 10001
seccompProfile: { type: RuntimeDefault }
{{- end -}}

{{- define "resana-service.containerSecurityContext" -}}
allowPrivilegeEscalation: false
readOnlyRootFilesystem: true
runAsNonRoot: true
capabilities: { drop: ["ALL"] }
{{- end -}}

{{/* envFrom shared by every container of the product: one ConfigMap, one Secret (from Vault). */}}
{{- define "resana-service.envFrom" -}}
- configMapRef: { name: {{ include "resana-service.fullname" . }}-config }
- secretRef: { name: {{ include "resana-service.fullname" . }}-secrets }
{{- end -}}

{{- define "resana-service.componentEnv" -}}
{{- range $k, $v := . }}
- name: {{ $k }}
  value: {{ $v | quote }}
{{- end }}
{{- end -}}

{{/* Workload kind targeted by HPAs when Argo Rollouts manages a component. */}}
{{- define "resana-service.rolloutManaged" -}}
{{- $r := .root.Values.rollouts | default dict -}}
{{- if and $r.enabled (has .name ($r.components | default list)) -}}true{{- end -}}
{{- end -}}
