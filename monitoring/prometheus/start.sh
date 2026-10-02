#!/bin/sh
# Renders prometheus.yml.tmpl with the container environment (values come from
# .env through docker-compose.yml) and starts Prometheus. Fails if the template
# references a variable that is not set.
set -eu

TEMPLATE=/etc/dlxr/prometheus.yml.tmpl
CONFIG=/tmp/prometheus.yml

awk '
{
    line = $0
    out = ""
    while (match(line, /\$\{[A-Za-z_][A-Za-z0-9_]*\}/)) {
        name = substr(line, RSTART + 2, RLENGTH - 3)
        if (!(name in ENVIRON) || ENVIRON[name] == "") {
            printf("prometheus template: variable %s is not set\n", name) > "/dev/stderr"
            exit 1
        }
        out = out substr(line, 1, RSTART - 1) ENVIRON[name]
        line = substr(line, RSTART + RLENGTH)
    }
    print out line
}' "$TEMPLATE" > "$CONFIG"

exec /bin/prometheus \
    --config.file="$CONFIG" \
    --storage.tsdb.path=/prometheus \
    --storage.tsdb.retention.time="$PROMETHEUS_RETENTION_TIME" \
    --storage.tsdb.retention.size="$PROMETHEUS_RETENTION_SIZE" \
    --web.listen-address=":$PROMETHEUS_INTERNAL_PORT"
