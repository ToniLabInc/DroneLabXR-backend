#!/usr/bin/env bash
# Checks to run on a machine before `docker compose up -d --build`.
# Exits non-zero on any error; warnings do not block.
. "$(dirname "$0")/lib.sh"

errors=0
fail() { echo "  [ERROR] $*"; errors=$((errors + 1)); }
ok()   { echo "  [ok]    $*"; }
note() { echo "  [warn]  $*"; }

echo "Docker"
command -v docker >/dev/null || die "docker is not installed"
docker info >/dev/null 2>&1 || die "cannot talk to Docker (add your user to the docker group, then log in again)"
compose_version="$(docker compose version --short 2>/dev/null || true)"
[ -n "$compose_version" ] || die "the Docker Compose plugin is not installed (package docker-compose-plugin / docker-compose-v2)"
ok "Docker $(docker version --format '{{.Server.Version}}'), Compose $compose_version"

echo ".env"
load_env
check_env_complete
ok "all variables of .env.example are set"
if ip -o addr show 2>/dev/null | grep -qw "inet $DOMAIN_IP"; then
    ok "DOMAIN_IP $DOMAIN_IP is an address of this machine"
else
    note "DOMAIN_IP $DOMAIN_IP is not on a local interface (fine only if it is forwarded to this machine, e.g. NAT)"
fi
compose config --quiet && ok "docker-compose.yml resolves with this .env"

echo "Host ports"
declare -A seen=()
public_tcp="MOODLE_HTTP_PORT API_PORT CHAT_PORT LL_HTTPS_PORT GRAFANA_PORT MEDIAMTX_WEBRTC_PORT PROMETHEUS_PORT DB_PORT"
for var in $public_tcp; do
    port="${!var}"
    [ -z "${seen[$port]:-}" ] || fail "$var=$port is also used by ${seen[$port]}"
    seen[$port]="$var"
done
ours="$(docker ps --filter "label=com.docker.compose.project=$COMPOSE_PROJECT_NAME" --format '{{.Ports}}')"
in_use() {  # $1 = tcp|udp, $2 = port
    local flag=-ltnH; [ "$1" = udp ] && flag=-lunH
    ss $flag 2>/dev/null | awk '{print $4}' | grep -qE "[:.]$2$"
}
check_port() {  # $1 = tcp|udp, $2 = variable name
    local proto="$1" var="$2" port="${!2}"
    if in_use "$proto" "$port"; then
        if grep -qE "[:.]$port->[0-9]+/$proto" <<<"$ours"; then
            ok "$var=$port/$proto (used by this stack)"
        else
            fail "$var=$port/$proto is already used by another program or container: choose another port in .env"
        fi
    else
        ok "$var=$port/$proto is free"
    fi
}
for var in $public_tcp; do check_port tcp "$var"; done
check_port udp MEDIAMTX_WEBRTC_UDP_PORT

echo "Keys and certificates"
for file in dlxr-api/lti-keys/private.key dlxr-api/lti-keys/public.key ll-docker/nginx/certs/fullchain.pem ll-docker/nginx/certs/privkey.pem; do
    [ -s "$ROOT_DIR/$file" ] && ok "$file" || fail "$file is missing: run ./scripts/generate-keys.sh"
done
if [ -s "$ROOT_DIR/ll-docker/nginx/certs/fullchain.pem" ] && ! openssl x509 -in "$ROOT_DIR/ll-docker/nginx/certs/fullchain.pem" -noout -text | grep -qE "(IP Address|DNS):${DOMAIN_IP}(,|$)"; then
    fail "the Learning Locker certificate is not issued for $DOMAIN_IP: run ./scripts/generate-keys.sh"
fi

echo "Files"
crlf="$(cd "$ROOT_DIR" && grep -rlI $'\r' --include='*.sh' --include='*.php' --include='*.yml' --include='*.tmpl' --include='*.template' --include='*.js' --include='*.py' . 2>/dev/null || true)"
[ -z "$crlf" ] && ok "no Windows (CRLF) line endings" || fail "Windows line endings in: $crlf (convert with: sed -i 's/\\r\$//' <file>)"

echo "Resources"
total_mb=$(awk '/MemTotal/ {print int($2/1024)}' /proc/meminfo)
limit_mb=0
for var in $(grep -oE '^[A-Z_]+_MEM_LIMIT' "$ENV_FILE"); do
    value="${!var}"
    case "$value" in
        *g) mb=$(( ${value%g} * 1024 )) ;;
        *m) mb=${value%m} ;;
        *) mb=0 ;;
    esac
    [ "$var" = LL_APP_MEM_LIMIT ] && mb=$((mb * 3))   # api, ui, worker
    limit_mb=$((limit_mb + mb))
done
ok "memory: host ${total_mb} MB, sum of container limits ${limit_mb} MB"
[ "$limit_mb" -lt "$total_mb" ] || note "container memory limits exceed the host memory: lower the *_MEM_LIMIT values"
free_gb=$(df -BG --output=avail "$ROOT_DIR" | tail -1 | tr -dc '0-9')
[ "$free_gb" -ge 15 ] && ok "disk: ${free_gb} GB free" || note "disk: only ${free_gb} GB free (images and data need about 15 GB)"

echo
if [ "$errors" -gt 0 ]; then
    die "$errors problem(s) found"
fi
echo "Preflight passed. Start with: docker compose up -d --build"
