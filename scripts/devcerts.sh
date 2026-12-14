#!/usr/bin/env bash
#
# Generates certificates for a local HonuDB replica (see docker-compose.yaml) and for
# pyhonu to connect to it with TLS and mutual TLS. They are for development only.
#
# The certificates are written to tmp/honudb/certs, which docker compose mounts in the
# replica at /data/certs:
#
#   ca.pem       the certificate authority that issues the other two certificates
#   honudb.pem   the replica's certificate chain: its certificate, the CA, and its key
#   client.crt   the client certificate for mutual TLS, issued by the CA
#   client.key   the client certificate's private key
#   client.pem   the client certificate chain, in the same format as honudb.pem
#
# The replica's certificate is valid for localhost, 127.0.0.1, ::1, and honudb (the
# name of the docker compose service). The certificates are valid for 365 days.
#
# Options:
#
#   --force          replace the certificates if they already exist
#   --out DIR        write the certificates to DIR instead of tmp/honudb/certs
#   --days N         make the certificates valid for N days instead of 365
#   --ca-name NAME   name the CA NAME instead of "pyhonu development CA"; give each
#                    set of certificates its own name, since OpenSSL finds the CA that
#                    issued a certificate by its name
#
# Usage: scripts/devcerts.sh [--force] [--out DIR] [--days N] [--ca-name NAME]

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CERTS="$ROOT/tmp/honudb/certs"
DAYS=365
CA_NAME="pyhonu development CA"
FORCE=false
FILES=(ca.pem honudb.pem client.crt client.key client.pem)

usage() {
    echo "usage: $0 [--force] [--out DIR] [--days N] [--ca-name NAME]" >&2
    exit 2
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --force) FORCE=true; shift ;;
        --out) [[ $# -ge 2 ]] || usage; CERTS="$2"; shift 2 ;;
        --days) [[ "${2:-}" =~ ^[1-9][0-9]*$ ]] || usage; DAYS="$2"; shift 2 ;;
        --ca-name) [[ -n "${2:-}" && "$2" != */* ]] || usage; CA_NAME="$2"; shift 2 ;;
        *) usage ;;
    esac
done

if [[ -e "$CERTS/ca.pem" ]]; then
    if [[ "$FORCE" != true ]]; then
        echo "certificates already exist in $CERTS; run with --force to replace them" >&2
        exit 1
    fi

    # Remove only the files this script writes, since --out may be any folder.
    for file in "${FILES[@]}"; do
        rm -f "$CERTS/$file"
    done
fi

mkdir -p "$CERTS"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

# Generates a P-256 private key in PKCS #8 format.
new_key() {
    openssl genpkey -algorithm EC -pkeyopt ec_paramgen_curve:P-256 -out "$1" 2>/dev/null
}

# Issues a certificate signed by the CA. A replica uses its certificate both to serve
# and to connect to its peers, so HonuDB requires server and client authentication.
issue() {
    local name="$1" subject="$2" san="$3"
    new_key "$WORK/$name.key"
    openssl req -new -key "$WORK/$name.key" -subj "$subject" -out "$WORK/$name.csr"
    cat > "$WORK/$name.ext" <<EOF
basicConstraints = critical, CA:FALSE
keyUsage = critical, digitalSignature
extendedKeyUsage = serverAuth, clientAuth
subjectAltName = $san
EOF
    openssl x509 -req -in "$WORK/$name.csr" -days "$DAYS" -sha256 \
        -CA "$CERTS/ca.pem" -CAkey "$WORK/ca.key" -CAserial "$WORK/ca.srl" -CAcreateserial \
        -extfile "$WORK/$name.ext" -out "$WORK/$name.crt" 2>/dev/null
}

# The certificate authority.
new_key "$WORK/ca.key"
openssl req -new -x509 -key "$WORK/ca.key" -days "$DAYS" -sha256 \
    -subj "/O=pyhonu development/CN=$CA_NAME" \
    -addext "basicConstraints = critical, CA:TRUE" \
    -addext "keyUsage = critical, keyCertSign, cRLSign" \
    -out "$CERTS/ca.pem"

# The replica's certificate chain: its certificate, the CA, and its key, in that order.
issue honudb "/O=pyhonu development/CN=honudb" \
    "DNS:localhost, DNS:honudb, IP:127.0.0.1, IP:::1"
cat "$WORK/honudb.crt" "$CERTS/ca.pem" "$WORK/honudb.key" > "$CERTS/honudb.pem"

# The client certificate, as separate files and as a chain.
issue client "/O=pyhonu development/CN=pyhonu" "DNS:pyhonu"
cp "$WORK/client.crt" "$CERTS/client.crt"
cp "$WORK/client.key" "$CERTS/client.key"
cat "$WORK/client.crt" "$CERTS/ca.pem" "$WORK/client.key" > "$CERTS/client.pem"

chmod 600 "$CERTS"/*.key "$CERTS"/*.pem
chmod 644 "$CERTS/ca.pem" "$CERTS/client.crt"

echo "wrote development certificates to $CERTS"
