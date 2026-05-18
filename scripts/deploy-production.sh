#!/usr/bin/env bash
set -Eeuo pipefail

APP_DIR="${APP_DIR:-/opt/bitrix_sync/app}"
COMPOSE_PROJECT_NAME="${COMPOSE_PROJECT_NAME:-bitrix_sync}"
HEALTH_URL="${HEALTH_URL:-http://127.0.0.1:${PORT:-8081}/ready}"

require_env() {
  local name="$1"
  if [[ -z "${!name:-}" ]]; then
    echo "::error::Required environment variable $name is missing" >&2
    exit 1
  fi
}

require_cmd() {
  local name="$1"
  if ! command -v "$name" >/dev/null 2>&1; then
    echo "::error::Required command $name is missing" >&2
    exit 1
  fi
}

require_cmd docker
require_cmd python3
require_env POSTGRES_PASSWORD

POSTGRES_PASSWORD_URLENCODED="$(python3 - <<'PY'
import os
from urllib.parse import quote

print(quote(os.environ["POSTGRES_PASSWORD"], safe=""))
PY
)"

mkdir -p "$APP_DIR"
rsync -a --no-owner --no-group --delete \
  --exclude '.git/' \
  --exclude '.env' \
  --exclude '.venv/' \
  --exclude '__pycache__/' \
  --exclude '.pytest_cache/' \
  --exclude '.ruff_cache/' \
  --exclude '.mypy_cache/' \
  --exclude '*.egg-info/' \
  ./ "$APP_DIR/"

cd "$APP_DIR"

umask 077
cat > .env <<EOF
APP_ENV=production
PORT=${PORT:-8081}

POSTGRES_DB=${POSTGRES_DB:-bitrix_sync}
POSTGRES_USER=${POSTGRES_USER:-bitrix_sync}
POSTGRES_PASSWORD=${POSTGRES_PASSWORD}
DATABASE_URL=postgresql+asyncpg://${POSTGRES_USER:-bitrix_sync}:${POSTGRES_PASSWORD_URLENCODED}@postgres:5432/${POSTGRES_DB:-bitrix_sync}

TELEGRAM_BOT_TOKEN=${TELEGRAM_BOT_TOKEN:-}
TELEGRAM_GROUP_ID=${TELEGRAM_GROUP_ID:-}
TELEGRAM_WEBHOOK_SECRET=${TELEGRAM_WEBHOOK_SECRET:-}

BITRIX_REST_BASE_URL=${BITRIX_REST_BASE_URL:-}
BITRIX_POLL_INTERVAL_SECONDS=${BITRIX_POLL_INTERVAL_SECONDS:-30}
BITRIX_SELF_USER_ID=${BITRIX_SELF_USER_ID:-}
EOF
chmod 600 .env

export COMPOSE_PROJECT_NAME

check_postgres_credentials() {
  docker compose run --rm --no-deps app python - <<'PY'
import asyncio

from sqlalchemy import text

from app.db.session import engine


async def main() -> None:
    async with engine.connect() as connection:
        await connection.execute(text("select 1"))


asyncio.run(main())
PY
}

wait_for_postgres() {
  for i in {1..30}; do
    if docker compose ps --status running postgres >/dev/null 2>&1 \
      && [[ "$(docker inspect -f '{{.State.Health.Status}}' bitrix_sync_postgres 2>/dev/null || true)" == "healthy" ]]; then
      return 0
    fi
    sleep 2
  done

  echo "::error::Postgres did not become healthy" >&2
  docker compose ps >&2 || true
  docker compose logs --tail=100 postgres >&2 || true
  return 1
}

docker compose build app
docker compose up -d postgres
wait_for_postgres

if ! check_postgres_credentials; then
  echo "::error::App cannot connect to Postgres with the current DATABASE_URL/POSTGRES_PASSWORD. If the persistent volume was initialized with an older password, rotate the DB user password with ALTER USER or restore the matching GitHub secret." >&2
  docker compose ps >&2 || true
  exit 1
fi

docker compose up -d --remove-orphans app

for i in {1..30}; do
  if curl -fsS "$HEALTH_URL" >/dev/null; then
    echo "Deploy health check passed: $HEALTH_URL"
    docker compose ps
    exit 0
  fi
  sleep 2
done

echo "::error::Deploy health check failed: $HEALTH_URL" >&2
docker compose ps >&2 || true
docker compose logs --tail=100 app >&2 || true
exit 1
