#!/usr/bin/env bash
# Runs the API over HTTPS, bound to 127.0.0.1 only.
set -euo pipefail
umask 077  # DB / WAL files hold patient data and secret hashes
cd "$(dirname "$0")/.."
PORT="${PORT:-8443}"
[[ -f certs/localhost.pem && -f certs/localhost-key.pem ]] || { echo "No cert. Run scripts/gen-cert.sh first."; exit 1; }
exec .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port "$PORT" \
  --ssl-keyfile certs/localhost-key.pem --ssl-certfile certs/localhost.pem \
  --ws-max-size 65536 "$@"   # clients only listen on the WS; cap what they can send
