#!/bin/sh
# Container entrypoint: migrate, optionally seed demo data, then serve.
set -e
alembic -c alembic.ini upgrade head
if [ "${SEED_DEMO:-false}" = "true" ]; then
  python -m alita.seed
fi
exec uvicorn alita.main:app --host 0.0.0.0 --port 8000 --no-access-log
