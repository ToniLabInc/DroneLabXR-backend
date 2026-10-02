#!/usr/bin/env bash
# Create .env for this machine from .env.example, generating every secret,
# then create the LTI key pair and the Learning Locker TLS certificate.
#
# Usage: ./scripts/init-env.sh <DOMAIN_IP> [--force]
. "$(dirname "$0")/lib.sh"

DOMAIN="${1:-}"
FORCE="${2:-}"
[ -n "$DOMAIN" ] || die "usage: $0 <DOMAIN_IP> [--force]"
command -v openssl >/dev/null || die "openssl is required"

if [ -f "$ENV_FILE" ] && [ "$FORCE" != "--force" ]; then
    die ".env already exists. Re-run with --force to overwrite it (every secret is regenerated)."
fi

gen_secret()   { openssl rand -hex 24; }
# Satisfies Moodle's default password policy (upper, lower, digit, symbol).
gen_password() { echo "Xr7-$(openssl rand -hex 8)"; }

tmp="$(mktemp)"
while IFS= read -r line || [ -n "$line" ]; do
    case "$line" in
        DOMAIN_IP=*)                    line="DOMAIN_IP=$DOMAIN" ;;
        LTI_CLIENT_ID=__GENERATE__)     line="LTI_CLIENT_ID=$(openssl rand -hex 8)" ;;
        LRS_KEY=__GENERATE__|LRS_SECRET=__GENERATE__)
                                        line="${line%%=*}=$(openssl rand -hex 20)" ;;
        *=__GENERATE__)                 line="${line%%=*}=$(gen_secret)" ;;
        *=__GENERATE_PASSWORD__)        line="${line%%=*}=$(gen_password)" ;;
    esac
    printf '%s\n' "$line" >> "$tmp"
done < "$ENV_EXAMPLE"
mv "$tmp" "$ENV_FILE"
chmod 600 "$ENV_FILE"
info "wrote .env (DOMAIN_IP=$DOMAIN)"

"$ROOT_DIR/scripts/generate-keys.sh"
info "next: ./scripts/preflight.sh && docker compose up -d --build"
