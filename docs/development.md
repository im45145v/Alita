# Development workflow

## Recommended local environment

Install Docker Engine and Compose v2, copy the example environment file, and
start the full development stack:

```sh
cp .env.example .env
docker compose up --build
```

Compose starts PostgreSQL with pgvector, the API, and the Vite frontend. It
waits for the database before starting the API and for the API readiness check
before starting the frontend. The frontend and API are available on ports 5173
and 8000. The API container applies migrations and seeds the demo tenant on start
(`apps/api/start.sh`; set `SEED_DEMO=false` to skip seeding). To re-run
migrations by hand:

```sh
docker compose exec api alembic -c alembic.ini upgrade head
```

The `.env` values are for local development only. Do not use the example
database password in any shared or deployed environment.

To stop the stack, run `docker compose down`. The `postgres_data` volume is preserved; `docker compose down -v` deletes it
and the disposable frontend dependency cache.

## Tests and checks

Install Node.js 22+ and npm 10+, then install the workspace and run all
frontend checks:

```sh
npm ci
npm run check
```

Install Python 3.12+, then install and check the API:

```sh
python -m venv .venv
source .venv/bin/activate
python -m pip install -e "apps/api[dev]"
ruff check apps/api/src apps/api/tests
ruff format --check apps/api/src apps/api/tests
mypy apps/api/src
pytest apps/api/tests
```

The API tests use SQLite (in-memory or temp-file) with the same ORM models and
seed data, so the test suite does not require a running PostgreSQL instance. The local Compose stack remains
the way to verify PostgreSQL and the pgvector migration end to end.

GitHub Actions runs the frontend lint, formatting, type, test, and production
build checks as well as backend lint, formatting, type, and test checks on
pushes and pull requests.
