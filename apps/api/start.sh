#!/bin/sh
# Container entrypoint: migrate, optionally fetch free local media models and
# seed demo data, then serve.
set -e
# With row-level security (DB_RLS=true) the API connects as the non-owner
# role alita_app, while migrations and the demo seed need the table owner.
# Either keep DATABASE_URL as the owner and set API_DATABASE_URL for the API
# (Docker Compose), or set DATABASE_URL for the API and
# MIGRATION_DATABASE_URL for the owner.
as_owner() {
  if [ -n "${MIGRATION_DATABASE_URL:-}" ]; then
    env DATABASE_URL="$MIGRATION_DATABASE_URL" "$@"
  else
    "$@"
  fi
}
as_owner alembic -c alembic.ini upgrade head
if [ "${MEDIA_FETCH_MODELS:-false}" = "true" ]; then
  # Never fatal: without models the video viva falls back gracefully.
  python -m alita.media.fetch_models || echo "media models unavailable; continuing"
fi
if [ "${SEED_DEMO:-false}" = "true" ]; then
  as_owner python -m alita.seed
fi
if [ -n "${API_DATABASE_URL:-}" ]; then
  export DATABASE_URL="$API_DATABASE_URL"
fi
exec uvicorn alita.main:app --host 0.0.0.0 --port 8000 --no-access-log \
  --proxy-headers --forwarded-allow-ips "${FORWARDED_ALLOW_IPS:-127.0.0.1}"
