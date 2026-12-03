#!/usr/bin/env bash
# Creates the local TLS certificate for https://localhost:8443 and wss://.
# Prefers mkcert (browser trusts it after `mkcert -install`); falls back to an
# openssl-made local CA that the bridge can verify (the browser will NOT trust it).
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
mkdir -p certs
chmod 700 certs

CERT=certs/localhost.pem
KEY=certs/localhost-key.pem
CA=certs/ca.pem   # the file the bridge passes as CA_FILE

if command -v mkcert >/dev/null 2>&1; then
  mkcert -install
  mkcert -cert-file "$CERT" -key-file "$KEY" localhost 127.0.0.1 ::1
  cp "$(mkcert -CAROOT)/rootCA.pem" "$CA"
  echo "mkcert certificate ready. Browser and bridge both trust it."
else
  echo "mkcert not found -> using an openssl local CA (install mkcert for browser trust:"
  echo "  sudo apt install mkcert libnss3-tools   then rerun this script)."
  if [[ ! -f certs/ca-key.pem ]]; then
    openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes -days 825 \
      -subj "/CN=Ambulance Backend Local CA" -keyout certs/ca-key.pem -out "$CA" \
      -addext "basicConstraints=critical,CA:TRUE,pathlen:0" -addext "keyUsage=critical,keyCertSign,cRLSign" \
      -addext "nameConstraints=critical,permitted;DNS:localhost,permitted;IP:127.0.0.0/255.0.0.0,permitted;IP:::1/ffff:ffff:ffff:ffff:ffff:ffff:ffff:ffff"
  fi
  openssl req -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes -subj "/CN=localhost" \
    -keyout "$KEY" -out certs/localhost.csr
  openssl x509 -req -in certs/localhost.csr -CA "$CA" -CAkey certs/ca-key.pem -CAcreateserial \
    -days 397 -out "$CERT" -extfile <(printf '%s\n' \
      "subjectAltName=DNS:localhost,IP:127.0.0.1,IP:::1" \
      "basicConstraints=critical,CA:FALSE" \
      "keyUsage=critical,digitalSignature" \
      "extendedKeyUsage=serverAuth")
  rm -f certs/localhost.csr
  echo "openssl certificate ready."
fi
chmod 600 "$KEY" certs/ca-key.pem 2>/dev/null || true
echo "  cert: $CERT"
echo "  key:  $KEY"
echo "  CA for the bridge (CA_FILE): $(pwd)/$CA"
