{{/*
Deployments, Services, HPAs, KEDA ScaledObjects, PodDisruptionBudgets and Argo Rollouts — one of
each per enabled component of .Values.components (handbook §11.4–11.5, §12.3).
*/}}

{{- define "resana-service.deployments" -}}
{{- $fullname := include "resana-service.fullname" . -}}
{{- range $name, $c := .Values.components }}
{{- if $c.enabled }}
---
apiVersion: apps/v1
kind: Deployment
metadata:
  name: {{ $fullname }}-{{ $name }}
  labels:
    {{- include "resana-service.componentLabels" (dict "root" $ "name" $name) | nindent 4 }}
spec:
  {{- if include "resana-service.rolloutManaged" (dict "root" $ "name" $name) }}
  replicas: 0                   # Argo Rollouts owns the pods (workloadRef)
  {{- else if not (and $c.autoscaling $c.autoscaling.enabled) }}
  replicas: {{ $c.replicas | default 1 }}
  {{- end }}
  revisionHistoryLimit: 5
  strategy:
    type: RollingUpdate
    rollingUpdate: { maxSurge: 25%, maxUnavailable: 0 }
  selector:
    matchLabels:
      {{- include "resana-service.componentSelector" (dict "root" $ "name" $name) | nindent 6 }}
  template:
    metadata:
      labels:
        {{- include "resana-service.componentSelector" (dict "root" $ "name" $name) | nindent 8 }}
        resana.ai/workload: product
      annotations:
        checksum/config: {{ include "resana-service.configmap" $ | sha256sum }}
    spec:
      serviceAccountName: {{ $fullname }}
      automountServiceAccountToken: false
      enableServiceLinks: false
      {{- with $c.runtimeClassName }}
      runtimeClassName: {{ . }}
      {{- end }}
      {{- with $c.nodeSelector }}
      nodeSelector: {{- toYaml . | nindent 8 }}
      {{- end }}
      {{- with $c.tolerations }}
      tolerations: {{- toYaml . | nindent 8 }}
      {{- end }}
      securityContext:
        {{- include "resana-service.podSecurityContext" $ | nindent 8 }}
      topologySpreadConstraints:
        - maxSkew: 1
          topologyKey: topology.kubernetes.io/zone
          whenUnsatisfiable: ScheduleAnyway
          labelSelector:
            matchLabels:
              {{- include "resana-service.componentSelector" (dict "root" $ "name" $name) | nindent 14 }}
        - maxSkew: 1
          topologyKey: kubernetes.io/hostname
          whenUnsatisfiable: ScheduleAnyway
          labelSelector:
            matchLabels:
              {{- include "resana-service.componentSelector" (dict "root" $ "name" $name) | nindent 14 }}
      terminationGracePeriodSeconds: {{ $c.terminationGracePeriodSeconds | default 30 }}
      containers:
        - name: {{ $name }}
          image: {{ include "resana-service.image" (dict "root" $ "name" $name "c" $c) | quote }}
          imagePullPolicy: {{ $.Values.image.pullPolicy | default "IfNotPresent" }}
          {{- with $c.args }}
          args: {{- toYaml . | nindent 12 }}
          {{- end }}
          {{- if $c.port }}
          ports:
            - { name: http, containerPort: {{ $c.port }}, protocol: TCP }
          {{- end }}
          envFrom:
            {{- include "resana-service.envFrom" $ | nindent 12 }}
          env:
            - { name: OTEL_SERVICE_NAME, value: {{ printf "%s-%s" $fullname $name | quote }} }
            - name: OTEL_RESOURCE_ATTRIBUTES
              value: {{ printf "service.namespace=%s,deployment.environment=%s" $fullname ($.Values.environment | default "production") | quote }}
            {{- include "resana-service.componentEnv" $c.env | nindent 12 }}
          resources: {{- toYaml $c.resources | nindent 12 }}
          securityContext:
            {{- include "resana-service.containerSecurityContext" $ | nindent 12 }}
          {{- with $c.probes }}
          startupProbe:
            httpGet: { path: {{ .startup | default .liveness }}, port: http }
            periodSeconds: 2
            failureThreshold: 30
          livenessProbe:
            httpGet: { path: {{ .liveness }}, port: http }
            periodSeconds: 10
            timeoutSeconds: 2
          readinessProbe:
            httpGet: { path: {{ .readiness }}, port: http }
            periodSeconds: 5
            timeoutSeconds: 2
          {{- end }}
          lifecycle:
            preStop:
              sleep: { seconds: 5 }
          volumeMounts:
            - { name: tmp, mountPath: /tmp }
      volumes:
        - name: tmp
          emptyDir: { sizeLimit: {{ $c.tmpSize | default "256Mi" }} }
{{- end }}
{{- end }}
{{- end -}}

{{- define "resana-service.services" -}}
{{- $fullname := include "resana-service.fullname" . -}}
{{- range $name, $c := .Values.components }}
{{- if and $c.enabled $c.port }}
---
apiVersion: v1
kind: Service
metadata:
  name: {{ $fullname }}-{{ $name }}
  labels:
    {{- include "resana-service.componentLabels" (dict "root" $ "name" $name) | nindent 4 }}
spec:
  type: ClusterIP
  selector:
    {{- include "resana-service.componentSelector" (dict "root" $ "name" $name) | nindent 4 }}
  ports:
    - { name: http, port: {{ $c.port }}, targetPort: http, protocol: TCP }
{{- end }}
{{- end }}
{{- end -}}

{{- define "resana-service.hpas" -}}
{{- $fullname := include "resana-service.fullname" . -}}
{{- range $name, $c := .Values.components }}
{{- if and $c.enabled $c.autoscaling $c.autoscaling.enabled (not (and $c.keda $c.keda.enabled)) }}
---
apiVersion: autoscaling/v2
kind: HorizontalPodAutoscaler
metadata:
  name: {{ $fullname }}-{{ $name }}
  labels:
    {{- include "resana-service.componentLabels" (dict "root" $ "name" $name) | nindent 4 }}
spec:
  scaleTargetRef:
    {{- if include "resana-service.rolloutManaged" (dict "root" $ "name" $name) }}
    apiVersion: argoproj.io/v1alpha1
    kind: Rollout
    {{- else }}
    apiVersion: apps/v1
    kind: Deployment
    {{- end }}
    name: {{ $fullname }}-{{ $name }}
  minReplicas: {{ $c.autoscaling.minReplicas }}
  maxReplicas: {{ $c.autoscaling.maxReplicas }}
  metrics:
    - type: Resource
      resource: { name: cpu, target: { type: Utilization, averageUtilization: {{ $c.autoscaling.targetCPU }} } }
  behavior:
    scaleDown: { stabilizationWindowSeconds: 300 }
{{- end }}
{{- end }}
{{- end -}}

{{/* KEDA: workers scale on Kafka consumer lag; optional cron trigger for known daily peaks. */}}
{{- define "resana-service.scaledobjects" -}}
{{- $fullname := include "resana-service.fullname" . -}}
{{- range $name, $c := .Values.components }}
{{- if and $c.enabled $c.keda $c.keda.enabled }}
---
apiVersion: keda.sh/v1alpha1
kind: ScaledObject
metadata:
  name: {{ $fullname }}-{{ $name }}
  labels:
    {{- include "resana-service.componentLabels" (dict "root" $ "name" $name) | nindent 4 }}
spec:
  scaleTargetRef: { name: {{ $fullname }}-{{ $name }} }
  minReplicaCount: {{ $c.keda.minReplicas | default 1 }}
  maxReplicaCount: {{ $c.keda.maxReplicas | default 10 }}
  triggers:
    {{- if $c.keda.topic }}
    - type: kafka
      metadata:
        bootstrapServers: {{ $.Values.kafka.bootstrap | quote }}
        consumerGroup: {{ $c.keda.consumerGroup | quote }}
        topic: {{ $c.keda.topic | quote }}
        lagThreshold: {{ $c.keda.lagThreshold | default "50" | quote }}
    {{- end }}
    {{- with $c.keda.cpu }}
    - type: cpu
      metricType: Utilization
      metadata: { value: {{ . | quote }} }
    {{- end }}
    {{- range $c.keda.cron }}
    - type: cron
      metadata:
        timezone: Asia/Tehran
        start: {{ .start | quote }}
        end: {{ .end | quote }}
        desiredReplicas: {{ .replicas | quote }}
    {{- end }}
{{- end }}
{{- end }}
{{- end -}}

{{- define "resana-service.pdbs" -}}
{{- $fullname := include "resana-service.fullname" . -}}
{{- range $name, $c := .Values.components }}
{{- if $c.enabled }}
---
apiVersion: policy/v1
kind: PodDisruptionBudget
metadata:
  name: {{ $fullname }}-{{ $name }}
  labels:
    {{- include "resana-service.componentLabels" (dict "root" $ "name" $name) | nindent 4 }}
spec:
  {{- if and $c.pdb $c.pdb.minAvailable }}
  minAvailable: {{ $c.pdb.minAvailable }}
  {{- else }}
  maxUnavailable: 1
  {{- end }}
  selector:
    matchLabels:
      {{- include "resana-service.componentSelector" (dict "root" $ "name" $name) | nindent 6 }}
{{- end }}
{{- end }}
{{- end -}}

{{/* Argo Rollouts canary for the components listed in .Values.rollouts.components (§12.3). */}}
{{- define "resana-service.rollouts" -}}
{{- $fullname := include "resana-service.fullname" . -}}
{{- $r := .Values.rollouts | default dict -}}
{{- if $r.enabled }}
{{- range $name := $r.components }}
{{- $c := index $.Values.components $name }}
{{- if and $c $c.enabled }}
---
apiVersion: argoproj.io/v1alpha1
kind: Rollout
metadata:
  name: {{ $fullname }}-{{ $name }}
  labels:
    {{- include "resana-service.componentLabels" (dict "root" $ "name" $name) | nindent 4 }}
spec:
  {{- if not (and $c.autoscaling $c.autoscaling.enabled) }}
  replicas: {{ $c.replicas | default 1 }}
  {{- end }}
  revisionHistoryLimit: 5
  selector:
    matchLabels:
      {{- include "resana-service.componentSelector" (dict "root" $ "name" $name) | nindent 6 }}
  workloadRef: { apiVersion: apps/v1, kind: Deployment, name: {{ $fullname }}-{{ $name }}, scaleDown: progressively }
  strategy:
    canary:
      steps:
        - setWeight: 10
        - pause: { duration: 5m }
        - analysis: { templates: [{ templateName: {{ $fullname }}-slo-check }], args: [{ name: service, value: {{ printf "%s-%s" $fullname $name | quote }} }] }
        - setWeight: 50
        - pause: { duration: 10m }
        - analysis: { templates: [{ templateName: {{ $fullname }}-slo-check }], args: [{ name: service, value: {{ printf "%s-%s" $fullname $name | quote }} }] }
        - setWeight: 100
{{- end }}
{{- end }}
---
apiVersion: argoproj.io/v1alpha1
kind: AnalysisTemplate
metadata:
  name: {{ $fullname }}-slo-check
  labels:
    {{- include "resana-service.labels" $ | nindent 4 }}
spec:
  args:
    - name: service
  metrics:
    - name: error-rate
      interval: 1m
      count: 5
      failureLimit: 1
      successCondition: "len(result) == 0 || result[0] < 0.01"
      provider:
        prometheus:
          address: {{ $r.prometheus | default "http://prometheus.monitoring.svc:9090" | quote }}
          query: |
            sum(rate(http_server_request_duration_seconds_count{service="{{ "{{" }}args.service{{ "}}" }}",http_response_status_code=~"5.."}[2m]))
            / sum(rate(http_server_request_duration_seconds_count{service="{{ "{{" }}args.service{{ "}}" }}"}[2m]))
{{- end }}
{{- end -}}
