#!/usr/bin/env bash
# Consistent backup of the hrdb database (COMPUTER 1, from backend/):   bash deploy/backup_mysql.sh
# Sensitive columns stay AES-256-GCM ciphertext inside the dump. The dump is useless without
# FIELD_MASTER_KEY, so back up backend/.env SEPARATELY (e.g. on an encrypted USB stick), never next to the dump.
# Restore (destructive, replaces hrdb):  sudo mysql hrdb < backups/hrdb-YYYYmmdd-HHMMSS.sql
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p backups && chmod 700 backups
F=backups/hrdb-$(date +%Y%m%d-%H%M%S).sql
sudo mysqldump --single-transaction --routines --triggers --set-gtid-purged=OFF hrdb > "$F"
chmod 600 "$F"
echo "backup written: $F ($(wc -c < "$F") bytes)"
