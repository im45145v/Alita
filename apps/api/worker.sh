#!/bin/sh
# Container entrypoint for the optional background worker (ADR 0005). Like
# the API, it switches to API_DATABASE_URL (the alita_app role) when set.
set -e
if [ -n "${API_DATABASE_URL:-}" ]; then
  export DATABASE_URL="$API_DATABASE_URL"
fi
exec python -m alita.worker
