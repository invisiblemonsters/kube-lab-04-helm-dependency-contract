{{- define "redis-backend.serviceName" -}}
{{- printf "%s-cache" .Release.Name -}}
{{- end -}}
