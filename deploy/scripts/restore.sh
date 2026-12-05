#!/usr/bin/env bash
set -euo pipefail

# SnapForge Studio — PostgreSQL + Media Restore Script
# Usage: sudo /opt/snapforge/deploy/scripts/restore.sh /var/backups/snapforge/YYYYMMDD_HHMMSS

APP_DIR="${APP_DIR:-/opt/snapforge}"
BACKUP_DIR="${1:?Specify backup folder containing snapforge_db.dump and media_and_screenshots.tar.gz}"

set -a
# shellcheck source=/dev/null
source "${APP_DIR}/.env"
set +a

echo "Stopping SnapForge service before restore..."
systemctl stop snapforge || true

echo "[1/3] Restoring PostgreSQL database (${DB_NAME:-snapforge_db})..."
PGPASSWORD="${DB_PASSWORD:-}" pg_restore \
  --clean --if-exists --no-owner \
  -h "${DB_HOST:-127.0.0.1}" \
  -p "${DB_PORT:-5432}" \
  -U "${DB_USER:-postgres}" \
  -d "${DB_NAME:-snapforge_db}" \
  "${BACKUP_DIR}/snapforge_db.dump"

echo "[2/3] Extracting media and screenshots..."
tar -xzf "${BACKUP_DIR}/media_and_screenshots.tar.gz" -C "${APP_DIR}"
chown -R snapforge:snapforge "${APP_DIR}/media" "${APP_DIR}/Screenshots"

echo "[3/3] Running migrations check and restarting service..."
"${APP_DIR}/venv/bin/python" "${APP_DIR}/manage.py" migrate --noinput
systemctl start snapforge
echo "Restore complete."
