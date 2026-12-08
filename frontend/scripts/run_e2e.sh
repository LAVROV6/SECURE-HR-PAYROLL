#!/usr/bin/env bash
# Runs both end-to-end suites against a THROWAWAY stack:
#   - a temporary SQLite database (never your real database, never your backend/.env)
#   - the backend on 127.0.0.1:8100 and the Vite dev server on 127.0.0.1:5180
#   1) scripts/e2e.mjs   : the browser signing code (src/lib) in Node against the live backend
#   2) scripts/ui_test.py: the real React UI in headless Chromium, all three roles
# Everything is stopped and deleted at the end.
# Usage (from the frontend/ folder):  bash scripts/run_e2e.sh
set -euo pipefail
cd "$(dirname "$0")/.."
FRONT=$PWD
BACK=$FRONT/../backend
PY=$BACK/venv/bin/python
TMP=$(mktemp -d)
SHOTS=${SHOTS:-$TMP/shots}  # set SHOTS to keep the screenshots (and FAILED.png if a check fails)
PIDS=()
cleanup() { for p in "${PIDS[@]}"; do kill "$p" 2>/dev/null || true; done; wait 2>/dev/null || true; rm -rf "$TMP"; }
trap cleanup EXIT

export HR_SKIP_DOTENV=1
export FIELD_MASTER_KEY=$($PY -c "import os,base64;print(base64.b64encode(os.urandom(32)).decode())")
export JWT_SECRET=$($PY -c "import secrets;print(secrets.token_urlsafe(48))")
export SERVER_PRIVATE_KEY_PATH=$TMP/server.pem
# Every sign-in of the scripted users comes from 127.0.0.1 within a few minutes; the login rate limit itself is
# covered by backend/tests/test_features.py (login rate limit -> 429), so this throwaway stack allows more than the default 10/min.
export LOGIN_RATE_LIMIT_PER_MIN=40
export TEST_PASSWORD=$($PY -c "import secrets;print('T-'+secrets.token_urlsafe(12)+'-9a')")

fresh_backend() {  # $1 = db name
  [ ${#PIDS[@]} -gt 0 ] && { kill "${PIDS[0]}" 2>/dev/null || true; wait "${PIDS[0]}" 2>/dev/null || true; PIDS=("${PIDS[@]:1}"); }
  export DATABASE_URL=sqlite:///$TMP/$1.db
  (cd "$BACK" && venv/bin/alembic upgrade head >/dev/null 2>&1 && $PY -m tools.create_test_users >/dev/null)
  (cd "$BACK" && exec venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8100 >"$TMP/$1-backend.log" 2>&1) &
  PIDS=($! "${PIDS[@]}")
  for _ in $(seq 1 40); do curl -sf http://127.0.0.1:8100/api/v1/health >/dev/null && return; sleep 0.5; done
  echo "backend did not start:"; cat "$TMP/$1-backend.log"; exit 1
}

echo "== 1/2 signing end-to-end (Node, src/lib) =="
fresh_backend e2e
BASE=http://127.0.0.1:8100 PW=$TEST_PASSWORD node scripts/e2e.mjs

echo; echo "== 2/2 UI test (headless Chromium) =="
fresh_backend ui
(BACKEND_URL=http://127.0.0.1:8100 exec npx vite --host 127.0.0.1 --port 5180 --strictPort >"$TMP/vite.log" 2>&1) &
PIDS+=($!)
for _ in $(seq 1 40); do curl -sf http://127.0.0.1:5180/ >/dev/null && break; sleep 0.5; done
BASE=http://127.0.0.1:5180 PW=$TEST_PASSWORD SHOTS=$SHOTS $PY scripts/ui_test.py
echo; echo "Both end-to-end suites passed."
