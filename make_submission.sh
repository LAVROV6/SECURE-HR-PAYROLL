#!/usr/bin/env bash
# Builds the Term Project archive for Teams (course spec item 7): report, sources, executables (built frontend),
# database structure and content, test results, and the instructions to use the program.
#
# Usage (from the project root, on the server computer):
#   bash make_submission.sh                  # structure only (docs/database/schema.sql)
#   bash make_submission.sh --with-db-dump   # + content: mysqldump of hrdb (asks for your sudo password)
#
# Output: CMPE552_TermProject_Sawitko_26500189.rar (WinRAR; needs `sudo apt install rar`),
#         or a .zip if rar is not installed.
# Secrets are never packed: only files tracked by git are copied (backend/.env, *.pem, certs/, backups/ are
# git-ignored), and the script stops if anything that looks like a key or .env file reaches the staging folder.
set -euo pipefail
cd "$(dirname "$0")"
ROOT=$PWD
NAME=CMPE552_TermProject_Sawitko_26500189
STAGE=$(mktemp -d)/$NAME
trap 'rm -rf "$(dirname "$STAGE")"' EXIT
mkdir -p "$STAGE"

WITH_DUMP=0
[ "${1:-}" = "--with-db-dump" ] && WITH_DUMP=1

if [ -n "$(git status --porcelain --untracked-files=no)" ]; then
  echo "Note: you have uncommitted changes; the archive contains the last COMMIT (git archive HEAD)."
fi

echo "[1/6] Sources (git archive HEAD)..."
mkdir -p "$STAGE/source"
git archive HEAD | tar -x -C "$STAGE/source"

echo "[2/6] Report..."
mkdir -p "$STAGE/report"
if ls report/*.docx >/dev/null 2>&1; then cp report/*.docx "$STAGE/report/"; else echo "  WARNING: no report/*.docx found"; fi

echo "[3/6] Executable frontend build (frontend/dist)..."
(cd frontend && npm ci --silent && npx vite build >/dev/null)
mkdir -p "$STAGE/executables"
cp -r frontend/dist "$STAGE/executables/frontend-dist"
cat > "$STAGE/executables/README.txt" <<'TXT'
frontend-dist/  production build of the React client (static files). Serve it from any web server, or run the
                Vite dev server from source/frontend (npm ci && npm run dev).
The backend is Python and runs from source: source/backend (see source/docs/BACKEND_SETUP.md); start it with
source/backend/deploy/start_backend.sh or `venv/bin/uvicorn app.main:app`.
TXT

echo "[4/6] Database structure and content..."
mkdir -p "$STAGE/database"
cp docs/database/schema.sql "$STAGE/database/schema.sql"
if [ $WITH_DUMP = 1 ]; then
  sudo mysqldump --single-transaction --routines --triggers --set-gtid-purged=OFF --skip-dump-date hrdb \
    > "$STAGE/database/hrdb_content.sql"
  echo "  hrdb dumped ($(wc -c < "$STAGE/database/hrdb_content.sql") bytes)"
fi
cat > "$STAGE/database/README.txt" <<'TXT'
schema.sql        structure of every table, key, constraint and the append-only audit triggers (MySQL 8).
hrdb_content.sql  (if present) full dump of the database: structure + content. Sensitive columns (personal data,
                  all salary amounts, 2FA secrets) are AES-256-GCM ciphertext and passwords are Argon2id hashes, so
                  the dump is unreadable without FIELD_MASTER_KEY - which is deliberately NOT included.
Restore (replaces hrdb):  sudo mysql hrdb < hrdb_content.sql
TXT

echo "[5/6] Test results and instructions..."
mkdir -p "$STAGE/test-results"
cp docs/TESTING_REPORT.md "$STAGE/test-results/"
cp -r docs/test-results/. "$STAGE/test-results/" 2>/dev/null || true
cp -r docs/screenshots "$STAGE/test-results/screenshots"
cp README.md "$STAGE/HOW_TO_USE.md"

echo "[6/6] Checking for secrets and packing..."
bad=$(find "$STAGE" \( -name ".env" -o -name ".env.*" ! -name ".env.example" -o -name "*.pem" -o -name "*.key" \
      -o -path "*/certs/*" -o -path "*/backups/*" -o -name "*.db" \) -print)
if [ -n "$bad" ]; then echo "STOP: secret-looking files would be packed:"; echo "$bad"; exit 1; fi
if grep -rIl "FIELD_MASTER_KEY=[A-Za-z0-9+/]\{40\}" "$STAGE" >/dev/null 2>&1; then
  echo "STOP: a FIELD_MASTER_KEY value was found in the staging folder"; exit 1
fi
cd "$(dirname "$STAGE")"
if command -v rar >/dev/null; then
  rm -f "$ROOT/$NAME.rar"; rar a -r -idq "$ROOT/$NAME.rar" "$NAME"; OUT=$ROOT/$NAME.rar
else
  echo "  rar not installed (sudo apt install rar): writing a .zip instead"
  rm -f "$ROOT/$NAME.zip"; zip -qr "$ROOT/$NAME.zip" "$NAME"; OUT=$ROOT/$NAME.zip
fi
echo "Done: $OUT ($(du -h "$OUT" | cut -f1))"
