#!/usr/bin/env bash
# Starts the backend over HTTPS for the two-computer deployment (run on COMPUTER 1, from backend/):
#     bash deploy/start_backend.sh 192.168.0.51        # listen only on this LAN address
# Stop it with Ctrl+C in the same terminal.
set -euo pipefail
cd "$(dirname "$0")/.."
BIND=${1:?usage: $0 <server-lan-ip> [port]}
PORT=${2:-8443}
[ -f certs/server.pem ] || { echo "No certificate: run  bash deploy/make_certs.sh $BIND  first"; exit 1; }
exec venv/bin/uvicorn app.main:app --host "$BIND" --port "$PORT" \
  --ssl-certfile certs/server.pem --ssl-keyfile certs/server.key \
  --no-server-header --timeout-graceful-shutdown 10
