#!/usr/bin/env bash
# Shared helpers for the scripts in this folder. Source it, do not run it.

set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="$ROOT_DIR/.env"
ENV_EXAMPLE="$ROOT_DIR/.env.example"

die()  { echo "ERROR: $*" >&2; exit 1; }
info() { echo "==> $*"; }
warn() { echo "WARNING: $*" >&2; }

# Load .env into the current shell (values are exported).
load_env() {
    [ -f "$ENV_FILE" ] || die ".env not found. Create it with: ./scripts/init-env.sh <DOMAIN_IP>"
    set -a
    # shellcheck disable=SC1090
    . "$ENV_FILE"
    set +a
}

# Fail if any variable listed in .env.example is missing from .env or still a placeholder.
check_env_complete() {
    local missing=() placeholder=() key value
    while IFS= read -r key; do
        if ! grep -qE "^${key}=" "$ENV_FILE"; then
            missing+=("$key")
            continue
        fi
        value="${!key-}"
        case "$value" in
            __SET_ME__|__GENERATE__|__GENERATE_PASSWORD__) placeholder+=("$key") ;;
        esac
    done < <(grep -E '^[A-Z0-9_]+=' "$ENV_EXAMPLE" | cut -d= -f1 | sort -u)
    [ ${#missing[@]} -eq 0 ] || die "variables missing from .env: ${missing[*]}"
    [ ${#placeholder[@]} -eq 0 ] || die "variables still set to a placeholder in .env: ${placeholder[*]}"
}

compose() {
    docker compose --project-directory "$ROOT_DIR" -f "$ROOT_DIR/docker-compose.yml" "$@"
}
