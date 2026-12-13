---
name: alita-local-demo
description: Start Alita locally with the demo institution (Docker Compose or without Docker), sign in as the seeded faculty, student or admin, and stop it again. Use when asked to run the app, demo a feature, or look at a page.
---

# Run Alita locally

## Docker Compose

```sh
cp .env.example .env
docker compose up --build
# optional background worker for viva answers
JOB_MODE=queue docker compose --profile queue up --build
```

- Web app: http://localhost:5173 (use localhost, not a LAN IP, so the
  camera works for the video viva)
- API docs: http://localhost:8000/docs

## Without Docker

Needs PostgreSQL 16 with pgvector, Python 3.12, Node 22.

```sh
python -m venv .venv && source .venv/bin/activate
pip install -e "apps/api[dev,media]"
export DATABASE_URL=postgresql+psycopg://USER:PASSWORD@127.0.0.1:5432/alita
export STORAGE_DIR=$PWD/.storage MODEL_DIR=$PWD/.models
(cd apps/api && alembic upgrade head && python -m alita.media.fetch_models && python -m alita.seed)
(cd apps/api && uvicorn alita.main:app --port 8000 --reload) &
npm ci && npm run dev --workspace @alita/web
```

## Demo accounts

The seed creates one fictional institution. Account emails and the demo
password are listed in the README section "Demo accounts" (the password
can be overridden with `DEMO_PASSWORD` before seeding). Faculty see the
review queue and the AI agreement report; the institution admin sees the
overview, assurance of learning, learning goals, roster import and audit
trail; students see their projects and the video viva.

## Stop

Stop the processes you started (Ctrl+C or kill their process ids).
`docker compose down` keeps data; `docker compose down -v` deletes the
database, uploads, recordings and models.
