#!/usr/bin/env bash
# One-command MySQL 8 setup for COMPUTER 1 (the server). Run as your normal user from backend/:
#     bash deploy/setup_mysql.sh
# It asks for your sudo password (only to run `sudo mysql` as the MySQL administrator).
#
# What it does:
#   1. generates three random database passwords (nothing is hard-coded)
#   2. creates database hrdb (+ hrdb_test for automated tests) and the accounts
#      hr_migrator (schema changes), hr_app (application, least privilege), hr_test (tests only)
#   3. backs up backend/.env, then writes DATABASE_URL / MIGRATION_DATABASE_URL into it, and
#      creates FIELD_MASTER_KEY / JWT_SECRET there if they are missing (existing keys are KEPT)
#   4. runs the Alembic migrations as hr_migrator
#   5. applies the table-level grants and append-only audit triggers
# Safe to run again: databases and data are kept; the passwords are rotated.
set -euo pipefail
cd "$(dirname "$0")/.."
BACKEND=$PWD
ENV=$BACKEND/.env
SOCK=${MYSQL_SOCKET:-/var/run/mysqld/mysqld.sock}
PY=$BACKEND/venv/bin/python

[ -x "$PY" ] || { echo "Python venv missing: see docs/BACKEND_SETUP.md (python3 -m venv venv ...)"; exit 1; }
[ -S "$SOCK" ] || { echo "MySQL socket $SOCK not found. Is MySQL running?  sudo systemctl start mysql"; exit 1; }

rnd() { $PY -c "import secrets;print(secrets.token_urlsafe(24))"; }
MIG_PW=$(rnd); APP_PW=$(rnd); TEST_PW=$(rnd)

echo "[1/5] Creating database and accounts (sudo mysql)..."
sed -e "s|@MIGRATOR_PW@|$MIG_PW|g" -e "s|@APP_PW@|$APP_PW|g" -e "s|@TEST_PW@|$TEST_PW|g" \
    deploy/mysql_01_create.sql | sudo mysql

echo "[2/5] Updating backend/.env ..."
touch "$ENV"; chmod 600 "$ENV"
cp -p "$ENV" "$ENV.bak-$(date +%Y%m%d-%H%M%S)"
setvar() {  # setvar KEY VALUE  -> replaces the line or appends it
  local k=$1 v=$2 tmp; tmp=$(mktemp)
  grep -v "^$k=" "$ENV" > "$tmp" || true
  printf '%s=%s\n' "$k" "$v" >> "$tmp"
  cat "$tmp" > "$ENV"; rm -f "$tmp"
}
getvar() { grep "^$1=" "$ENV" | tail -1 | cut -d= -f2- || true; }
URL="localhost/hrdb?unix_socket=$SOCK&charset=utf8mb4"
setvar DATABASE_URL "mysql+pymysql://hr_app:$APP_PW@$URL"
setvar MIGRATION_DATABASE_URL "mysql+pymysql://hr_migrator:$MIG_PW@$URL"
[ -n "$(getvar FIELD_MASTER_KEY)" ] || setvar FIELD_MASTER_KEY "$($PY -c "import os,base64;print(base64.b64encode(os.urandom(32)).decode())")"
[ -n "$(getvar JWT_SECRET)" ] || setvar JWT_SECRET "$($PY -c "import secrets;print(secrets.token_urlsafe(48))")"
[ -n "$(getvar SERVER_PRIVATE_KEY_PATH)" ] || setvar SERVER_PRIVATE_KEY_PATH ./server_rsa_private.pem
[ -n "$(getvar SIGNATURE_REQUIRED)" ] || setvar SIGNATURE_REQUIRED true
# Test-only database URL lives in its own file so the application never reads it.
printf 'TEST_DATABASE_URL=mysql+pymysql://hr_test:%s@localhost/hrdb_test?unix_socket=%s&charset=utf8mb4\n' "$TEST_PW" "$SOCK" > .env.mysql-test
chmod 600 .env.mysql-test

echo "[3/5] Running migrations as hr_migrator..."
venv/bin/alembic upgrade head

echo "[4/5] Applying least-privilege grants and audit triggers (sudo mysql)..."
sudo mysql < deploy/mysql_02_grants.sql

echo "[5/5] Checking the application account..."
$PY - <<'PYEOF'
from sqlalchemy import text
from app.db import engine
with engine.connect() as c:
    print("  connected as", c.execute(text("select current_user()")).scalar(),
          "| MySQL", c.execute(text("select version()")).scalar(),
          "| tables:", len(c.execute(text("show tables")).all()))
    try:
        c.execute(text("create table should_fail (id int)"))
        raise SystemExit("  ERROR: hr_app can create tables - grants are too wide")
    except Exception as e:
        if "denied" not in str(e).lower():
            raise
        print("  OK: hr_app cannot create tables (least privilege)")
PYEOF
echo
echo "MySQL is ready. Next: venv/bin/python -m app.seed   (creates roles + the 4 demo accounts)"
echo "A backup of your previous .env was saved next to it (.env.bak-*)."
