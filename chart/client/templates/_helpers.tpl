{{- define "cache-client.connection" -}}
{{- if not (regexMatch "^[a-z]([a-z0-9-]*[a-z0-9])?$" .Release.Name) -}}
  {{- fail "use a release name that starts with a letter and contains only lowercase letters, digits, and dashes" -}}
{{- end -}}
{{- $host := .Values.external.host -}}
{{- $port := .Values.external.port | default 6379 -}}
{{- if .Values.cache.enabled -}}
  {{- if or $host (hasKey .Values.external "port") -}}
    {{- fail "external.host and external.port must be unset in bundled mode" -}}
  {{- end -}}
  {{- $host = include "redis-backend.serviceName" . -}}
{{- else if not $host -}}
  {{- fail "external.host is required when cache.enabled=false" -}}
{{- end -}}
{{- dict "REDIS_HOST" $host "REDIS_PORT" (toString $port) | toJson -}}
{{- end -}}
