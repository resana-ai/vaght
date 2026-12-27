{{/*
HTTPRoute (Gateway API / Envoy Gateway) and NetworkPolicies: default deny for the product's pods,
then only the flows each component declares (ingressFrom / egressTo).
*/}}

{{- define "resana-service.httproutes" -}}
{{- $fullname := include "resana-service.fullname" . -}}
{{- $gw := .Values.gateway -}}
{{- $hosts := dict -}}
{{- range $name, $c := .Values.components }}
{{- if and $c.enabled $c.port (or $c.path $c.paths) }}
{{- $host := $c.host | default $.Values.host -}}
{{- $_ := set $hosts $host (append (get $hosts $host | default list) $name) -}}
{{- end }}
{{- end }}
{{- range $host, $names := $hosts }}
---
apiVersion: gateway.networking.k8s.io/v1
kind: HTTPRoute
metadata:
  name: {{ $fullname }}{{ if ne $host $.Values.host }}-{{ index $names 0 }}{{ end }}
  labels:
    {{- include "resana-service.labels" $ | nindent 4 }}
spec:
  parentRefs:
    - name: {{ $gw.name }}
      namespace: {{ $gw.namespace }}
      {{- with $gw.sectionName }}
      sectionName: {{ . }}
      {{- end }}
  hostnames: [{{ $host | quote }}]
  rules:
    {{- range $name := $names }}
    {{- $c := index $.Values.components $name }}
    {{- range $path := ($c.paths | default (list $c.path)) }}
    - matches: [{ path: { type: PathPrefix, value: {{ $path | quote }} } }]
      {{- if $c.rewritePrefix }}
      filters:
        - type: URLRewrite
          urlRewrite: { path: { type: ReplacePrefixMatch, replacePrefixMatch: {{ $c.rewritePrefix | quote }} } }
      {{- end }}
      backendRefs: [{ name: {{ $fullname }}-{{ $name }}, port: {{ $c.port }} }]
      {{- with $c.timeout }}
      timeouts: { request: {{ . | quote }} }
      {{- end }}
    {{- end }}
    {{- end }}
{{- end }}
{{- end -}}

{{/* One egress target by name: postgres is derived from the release, the rest come from values. */}}
{{- define "resana-service.egressTarget" -}}
{{- $root := .root -}}
{{- $fullname := include "resana-service.fullname" $root -}}
{{- if eq .target "postgres" }}
- to:
    - podSelector: { matchLabels: { cnpg.io/cluster: {{ $fullname }}-pg } }
    - podSelector: { matchLabels: { cnpg.io/poolerName: {{ $fullname }}-pg-pooler-rw } }
  ports: [{ port: 5432, protocol: TCP }]
{{- else if hasKey $root.Values.components .target }}
{{- $c := index $root.Values.components .target }}
- to:
    - podSelector:
        matchLabels:
          {{- include "resana-service.componentSelector" (dict "root" $root "name" .target) | nindent 10 }}
  ports: [{ port: {{ $c.port }}, protocol: TCP }]
{{- else if hasKey $root.Values.networkPolicy.targets .target }}
{{- $t := index $root.Values.networkPolicy.targets .target }}
- to: {{- toYaml $t.to | nindent 4 }}
  ports: {{- toYaml $t.ports | nindent 4 }}
{{- else }}
{{- fail (printf "networkPolicy: unknown egress target %q" .target) }}
{{- end }}
{{- end -}}

{{- define "resana-service.dnsEgress" -}}
- to:
    - namespaceSelector: {}
      podSelector: { matchLabels: { k8s-app: kube-dns } }
  ports: [{ port: 53, protocol: UDP }, { port: 53, protocol: TCP }]
{{- end -}}

{{- define "resana-service.networkpolicies" -}}
{{- if .Values.networkPolicy.enabled }}
{{- $fullname := include "resana-service.fullname" . -}}
{{- $np := .Values.networkPolicy -}}
---
apiVersion: networking.k8s.io/v1
kind: NetworkPolicy
metadata:
  name: {{ $fullname }}-default-deny
  labels:
    {{- include "resana-service.labels" . | nindent 4 }}
spec:
  podSelector:
    matchLabels:
      {{- include "resana-service.selectorLabels" . | nindent 6 }}
  policyTypes: [Ingress, Egress]
{{- range $name, $c := .Values.components }}
{{- if $c.enabled }}
---
apiVersion: networking.k8s.io/v1
kind: NetworkPolicy
metadata:
  name: {{ $fullname }}-{{ $name }}
  labels:
    {{- include "resana-service.componentLabels" (dict "root" $ "name" $name) | nindent 4 }}
spec:
  podSelector:
    matchLabels:
      {{- include "resana-service.componentSelector" (dict "root" $ "name" $name) | nindent 6 }}
  policyTypes: [Ingress, Egress]
  ingress:
    {{- range $src := $c.ingressFrom | default list }}
    {{- if eq $src "gateway" }}
    - from: [{ namespaceSelector: { matchLabels: { kubernetes.io/metadata.name: {{ $.Values.gateway.namespace }} } } }]
      ports: [{ port: {{ $c.port }}, protocol: TCP }]
    {{- else if eq $src "monitoring" }}
    - from: [{ namespaceSelector: { matchLabels: { kubernetes.io/metadata.name: {{ $np.monitoringNamespace }} } } }]
      ports: [{ port: {{ $c.port }}, protocol: TCP }]
    {{- else }}
    - from:
        - podSelector:
            matchLabels:
              {{- include "resana-service.componentSelector" (dict "root" $ "name" $src) | nindent 14 }}
      ports: [{ port: {{ $c.port }}, protocol: TCP }]
    {{- end }}
    {{- end }}
  egress:
    {{- include "resana-service.dnsEgress" $ | nindent 4 }}
    {{- range $target := $c.egressTo | default list }}
    {{- include "resana-service.egressTarget" (dict "root" $ "target" $target) | nindent 4 }}
    {{- end }}
{{- end }}
{{- end }}
---
# Migrations, CronJobs and helm tests: no ingress, egress only to what jobs need.
apiVersion: networking.k8s.io/v1
kind: NetworkPolicy
metadata:
  name: {{ $fullname }}-jobs
  labels:
    {{- include "resana-service.labels" . | nindent 4 }}
spec:
  podSelector:
    matchLabels:
      {{- include "resana-service.selectorLabels" . | nindent 6 }}
      resana.ai/role: job
  policyTypes: [Ingress, Egress]
  egress:
    {{- include "resana-service.dnsEgress" . | nindent 4 }}
    {{- range $target := $np.jobEgressTo | default list }}
    {{- include "resana-service.egressTarget" (dict "root" $ "target" $target) | nindent 4 }}
    {{- end }}
{{- end }}
{{- end -}}
