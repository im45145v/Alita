#!/bin/sh
# Container entrypoint: migrate, optionally fetch free local media models and
# seed demo data, then serve.
set -e
alembic -c alembic.ini upgrade head
if [ "${MEDIA_FETCH_MODELS:-false}" = "true" ]; then
  # Never fatal: without models the video viva falls back gracefully.
  python -m alita.media.fetch_models || echo "media models unavailable; continuing"
fi
if [ "${SEED_DEMO:-false}" = "true" ]; then
  python -m alita.seed
fi
exec uvicorn alita.main:app --host 0.0.0.0 --port 8000 --no-access-log \
  --proxy-headers --forwarded-allow-ips "${FORWARDED_ALLOW_IPS:-127.0.0.1}"
