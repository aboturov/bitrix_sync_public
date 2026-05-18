#!/usr/bin/env bash
set -Eeuo pipefail

APP_DIR="${APP_DIR:-/opt/bitrix_sync/app}"
BACKUP_DIR="${BACKUP_DIR:-/opt/bitrix_sync/backups}"
RETENTION_DAYS="${RETENTION_DAYS:-14}"
POSTGRES_DB="${POSTGRES_DB:-bitrix_sync}"
POSTGRES_USER="${POSTGRES_USER:-bitrix_sync}"

mkdir -p "$BACKUP_DIR"
cd "$APP_DIR"

backup_file="$BACKUP_DIR/bitrix_sync_$(date +%Y%m%d_%H%M%S).sql.gz"

docker compose exec -T postgres pg_dump \
  -U "$POSTGRES_USER" \
  "$POSTGRES_DB" \
  | gzip > "$backup_file"

chmod 600 "$backup_file"

find "$BACKUP_DIR" \
  -name 'bitrix_sync_*.sql.gz' \
  -type f \
  -mtime "+$RETENTION_DAYS" \
  -delete

printf 'Backup written: %s\n' "$backup_file"
