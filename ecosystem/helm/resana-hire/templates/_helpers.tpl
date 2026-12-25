{{/* name of a component: (list $ "core") -> "core" (plus .Values.namePrefix) */}}
{{- define "rh.n" -}}
{{- printf "%s%s" (index . 0).Values.namePrefix (index . 1) | trunc 63 | trimSuffix "-" -}}
{{- end -}}

{{- define "rh.labels" -}}
app.kubernetes.io/name: {{ index . 1 }}
app.kubernetes.io/instance: {{ (index . 0).Release.Name }}
app.kubernetes.io/part-of: resana-hire
app.kubernetes.io/managed-by: {{ (index . 0).Release.Service }}
helm.sh/chart: {{ printf "%s-%s" (index . 0).Chart.Name (index . 0).Chart.Version }}
{{- end -}}

{{- define "rh.selector" -}}
app.kubernetes.io/name: {{ index . 1 }}
app.kubernetes.io/instance: {{ (index . 0).Release.Name }}
{{- end -}}

{{/* image: (list $ .Values.x.image) — Docker Hub images get .Values.imageRegistry */}}
{{- define "rh.image" -}}
{{- $root := index . 0 -}}{{- $img := index . 1 -}}
{{- $first := first (splitList "/" $img.repository) -}}
{{- if or (contains "." $first) (contains ":" $first) -}}
{{- printf "%s:%s" $img.repository $img.tag -}}
{{- else -}}
{{- printf "%s/%s:%s" $root.Values.imageRegistry $img.repository $img.tag -}}
{{- end -}}
{{- end -}}

{{- define "rh.url" -}}
{{- printf "%s://%s.%s" (index . 0).Values.scheme (index . 1) (index . 0).Values.domain -}}
{{- end -}}

{{- define "rh.secret" -}}
{{- .Values.secrets.existingSecret | default (include "rh.n" (list . "platform-secrets")) -}}
{{- end -}}

{{- define "rh.clientSecret" -}}
{{- $root := index . 0 -}}{{- $id := index . 1 -}}
{{- index $root.Values.secrets.clientSecrets $id | default (printf "%s-dev-secret" $id) -}}
{{- end -}}

{{/* Every OAuth client of the shared Core, as the JSON PLATFORM_CLIENTS expects. */}}
{{- define "rh.clients" -}}
{{- $root := . -}}
{{- $clients := list -}}
{{- range $product, $spec := .Values.products -}}
{{- range $id := ($spec.services | default list) -}}
{{- $entry := dict "id" $id "name" $id "kind" "service" "product" $product "secret" (include "rh.clientSecret" (list $root $id)) -}}
{{- with (index ($spec.partnerScopes | default dict) $id) -}}{{- $_ := set $entry "allowed_scopes" . -}}{{- end -}}
{{- $clients = append $clients $entry -}}
{{- end -}}
{{- range $kind, $apps := dict "web" ($spec.web | default dict) "public" ($spec.public | default dict) -}}
{{- range $id, $callback := $apps -}}
{{- $origin := include "rh.url" (list $root $product) -}}
{{- $base := trimSuffix "/api/auth/callback" $callback -}}
{{- $logout := list (printf "%s%s/" $origin $base) (printf "%s%s/signin" $origin $base) (printf "%s%s/fa/signin" $origin $base) -}}
{{- $client := dict "id" $id "name" $id "kind" $kind "product" $product "redirect_uris" (list (printf "%s%s" $origin $callback)) "post_logout_redirect_uris" $logout -}}
{{- if eq $kind "web" -}}{{- $_ := set $client "secret" (include "rh.clientSecret" (list $root $id)) -}}{{- end -}}
{{- $clients = append $clients $client -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- toJson $clients -}}
{{- end -}}

{{- define "rh.podSecurity" -}}
seccompProfile: { type: RuntimeDefault }
{{- with . }}
runAsNonRoot: true
runAsUser: {{ . }}
runAsGroup: {{ . }}
fsGroup: {{ . }}
{{- end }}
{{- end -}}

{{- define "rh.containerSecurity" -}}
allowPrivilegeEscalation: false
capabilities: { drop: [ALL] }
{{- end -}}

{{- define "rh.pullSecrets" -}}
{{- with .Values.imagePullSecrets }}
imagePullSecrets: {{ toYaml . | nindent 2 }}
{{- end }}
{{- end -}}

{{- define "rh.storage" -}}
{{- $root := index . 0 -}}
accessModes: [ReadWriteOnce]
{{- with $root.Values.storageClass }}
storageClassName: {{ . }}
{{- end }}
resources: { requests: { storage: {{ index . 1 }} } }
{{- end -}}

{{- define "rh.databaseUrl" -}}
{{- .Values.external.databaseUrl | default (printf "postgresql+asyncpg://platform:platform@%s:5432/platform" (include "rh.n" (list . "postgres"))) -}}
{{- end -}}
