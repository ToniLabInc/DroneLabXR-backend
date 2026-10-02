#!/usr/bin/env bash
# Create the LTI 1.3 tool key pair (only if missing) and the self-signed TLS
# certificate of the Learning Locker proxy (re-created when DOMAIN_IP changes).
. "$(dirname "$0")/lib.sh"
load_env
command -v openssl >/dev/null || die "openssl is required"

LTI_DIR="$ROOT_DIR/dlxr-api/lti-keys"
CERT_DIR="$ROOT_DIR/ll-docker/nginx/certs"
mkdir -p "$LTI_DIR" "$CERT_DIR"

if [ -s "$LTI_DIR/private.key" ] && [ -s "$LTI_DIR/public.key" ]; then
    info "LTI key pair present: dlxr-api/lti-keys/ (kept)"
else
    openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:2048 -out "$LTI_DIR/private.key" 2>/dev/null
    openssl pkey -in "$LTI_DIR/private.key" -pubout -out "$LTI_DIR/public.key"
    info "generated LTI key pair: dlxr-api/lti-keys/"
fi

CRT="$CERT_DIR/fullchain.pem"
KEY="$CERT_DIR/privkey.pem"
if [ -s "$CRT" ] && [ -s "$KEY" ] && openssl x509 -in "$CRT" -noout -text | grep -qE "(IP Address|DNS):${DOMAIN_IP}(,|$)"; then
    info "Learning Locker certificate already issued for $DOMAIN_IP (kept)"
else
    if [[ "$DOMAIN_IP" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]]; then san="IP:$DOMAIN_IP"; else san="DNS:$DOMAIN_IP"; fi
    openssl req -x509 -newkey rsa:2048 -sha256 -nodes -days 3650 \
        -subj "/CN=$DOMAIN_IP" -addext "subjectAltName=$san" \
        -keyout "$KEY" -out "$CRT" 2>/dev/null
    info "generated self-signed Learning Locker certificate for $DOMAIN_IP: ll-docker/nginx/certs/"
fi
