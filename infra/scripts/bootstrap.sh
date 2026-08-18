#!/usr/bin/env bash
#
# One-time setup: generate the MQTT TLS material and the broker password file.
# Run from the repo root:  ./infra/scripts/bootstrap.sh
#
# The CA created here is self-signed and site-local. That is the right choice
# for a closed surveillance network — there is no public trust chain to join,
# and pinning our own CA on every device is stronger than trusting the world's.
# For a multi-site deployment, issue from your organisation's PKI instead.

set -euo pipefail

CERT_DIR="infra/certs"
CONF_DIR="infra/mosquitto"
DAYS=3650
CN_SERVER="${MQTT_CN:-mosquitto}"

if [[ ! -f .env ]]; then
  echo "error: .env not found. Copy .env.example to .env first." >&2
  exit 1
fi

# shellcheck disable=SC1091
set -a; source .env; set +a

mkdir -p "$CERT_DIR"

# ── Certificate authority ──────────────────────────────────────
if [[ -f "$CERT_DIR/ca.crt" ]]; then
  echo "CA already present, leaving it alone."
else
  echo "Generating site CA…"
  openssl req -new -x509 -days "$DAYS" -nodes \
    -newkey rsa:4096 \
    -keyout "$CERT_DIR/ca.key" \
    -out "$CERT_DIR/ca.crt" \
    -subj "/C=IN/O=NETRA/OU=${SITE_ID:-NETRA-3}/CN=NETRA Site CA"
  chmod 600 "$CERT_DIR/ca.key"
fi

# ── Broker certificate ─────────────────────────────────────────
if [[ -f "$CERT_DIR/server.crt" ]]; then
  echo "Broker certificate already present, leaving it alone."
else
  echo "Generating broker certificate for CN=$CN_SERVER…"
  openssl req -new -nodes \
    -newkey rsa:2048 \
    -keyout "$CERT_DIR/server.key" \
    -out "$CERT_DIR/server.csr" \
    -subj "/C=IN/O=NETRA/OU=${SITE_ID:-NETRA-3}/CN=$CN_SERVER"

  # SANs matter: edge nodes connect by hostname inside the compose network
  # and by IP from the field VLAN, and a cert without both fails one of them.
  cat > "$CERT_DIR/server.ext" <<EOF
subjectAltName = DNS:$CN_SERVER, DNS:localhost, IP:127.0.0.1
extendedKeyUsage = serverAuth
EOF

  openssl x509 -req -in "$CERT_DIR/server.csr" \
    -CA "$CERT_DIR/ca.crt" -CAkey "$CERT_DIR/ca.key" -CAcreateserial \
    -out "$CERT_DIR/server.crt" -days "$DAYS" \
    -extfile "$CERT_DIR/server.ext"

  rm -f "$CERT_DIR/server.csr" "$CERT_DIR/server.ext"
  chmod 600 "$CERT_DIR/server.key"
fi

# Mosquitto runs as uid 1883 in the official image and must be able to read
# its own key.
chmod 644 "$CERT_DIR"/*.crt
chown 1883:1883 "$CERT_DIR"/server.key 2>/dev/null || true

# ── Broker credentials ─────────────────────────────────────────
if [[ -f "$CONF_DIR/passwd" ]]; then
  echo "Password file already present, leaving it alone."
else
  if [[ -z "${MQTT_PASSWORD:-}" || "$MQTT_PASSWORD" == CHANGEME* ]]; then
    echo "error: set MQTT_PASSWORD in .env to something real first." >&2
    exit 1
  fi

  echo "Creating broker password file…"
  docker run --rm -v "$PWD/$CONF_DIR:/cfg" eclipse-mosquitto:2.0 \
    mosquitto_passwd -c -b /cfg/passwd "${MQTT_USERNAME:-netra_edge}" "$MQTT_PASSWORD"
fi

# mosquitto_passwd writes this 0600 root:root. The broker drops to uid 1883
# and then cannot read its own password file, fails to start, and takes the
# backend down with it via depends_on. Fix it here rather than in the runbook:
# a fresh clone reproduces the crash-loop on every platform otherwise.
chown 1883:1883 "$CONF_DIR/passwd" 2>/dev/null || true
chmod 0400 "$CONF_DIR/passwd"

echo
echo "Done. Next:"
echo "  docker compose up -d"
echo "  docker compose logs -f backend"
