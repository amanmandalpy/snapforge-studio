#!/usr/bin/env bash
set -euo pipefail

# SnapForge Studio — PostgreSQL + Media Backup Script
# Usage: sudo /opt/snapforge/deploy/scripts/backup.sh /var/backups/snapforge

APP_DIR="${APP_DIR:-/opt/snapforge}"
BACKUP_ROOT="${1:-/var/backups/snapforge}"
STAMP="$(date -u +%Y%m%d_%H%M%S)"
DEST="${BACKUP_ROOT}/${STAMP}"

mkdir -p "${DEST}"
set -a
# shellcheck source=/dev/null
source "${APP_DIR}/.env"
set +a

echo "[1/3] Backing up PostgreSQL database (${DB_NAME:-snapforge_db})..."
PGPASSWORD="${DB_PASSWORD:-}" pg_dump \
  -h "${DB_HOST:-127.0.0.1}" \
  -p "${DB_PORT:-5432}" \
  -U "${DB_USER:-postgres}" \
  -Fc "${DB_NAME:-snapforge_db}" \
  -f "${DEST}/snapforge_db.dump"

echo "[2/3] Archiving media and paginated screenshots..."
tar -czf "${DEST}/media_and_screenshots.tar.gz" -C "${APP_DIR}" media Screenshots

echo "[3/3] Pruning backups older than 14 days..."
find "${BACKUP_ROOT}" -mindepth 1 -maxdepth 1 -type d -mtime +14 -exec rm -rf {} +

echo "Backup complete: ${DEST}"
