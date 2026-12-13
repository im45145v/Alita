---
name: alita-checks
description: Run the same checks Alita's CI runs (ruff, mypy, pytest, eslint, prettier, tsc, vitest, build), plus the PostgreSQL-only tests when models, migrations, tenancy or the worker changed. Use before committing or calling a change done.
---

# Alita checks

Run from the repository root unless a step says otherwise. Stop at the first
failure, fix it, and run that step again.

## Backend (what CI runs)

```sh
pip install -e "apps/api[dev]"        # once per environment
ruff check apps/api/src apps/api/tests
ruff format --check apps/api/src apps/api/tests   # fix with: ruff format apps/api/src apps/api/tests
(cd apps/api && mypy src)
pytest apps/api/tests -q
```

If several copies of the repo share one virtualenv (git worktrees), run from
`apps/api` with `PYTHONPATH=src` so this copy is imported, and check with
`python -c "import alita; print(alita.__file__)"`.

## Frontend and docs (what CI runs)

```sh
npm ci            # once
npm run check     # eslint, prettier --check over the whole repo, tsc, vitest, build
```

Prettier also checks Markdown. Fix formatting with
`npx prettier --write <files>`.

## PostgreSQL-only tests

Run these when you touched `models.py`, a migration, tenancy, row-level
security, OIDC or the job queue. SQLite hides some foreign key ordering and
all locking behaviour. Each needs an empty database.

```sh
createdb alita_check_pg && createdb alita_check_rls
ALITA_TEST_PG_URL=postgresql+psycopg://USER@HOST:5432/alita_check_pg \
  pytest apps/api/tests/test_tenancy_postgres.py apps/api/tests/test_rls_postgres.py \
  apps/api/tests/test_jobs_postgres.py
ALITA_TEST_RLS_PG_URL=postgresql+psycopg://USER@HOST:5432/alita_check_rls \
  pytest apps/api/tests          # whole suite with the API acting as alita_app
```

## Migrations

```sh
cd apps/api
alembic heads                     # exactly one
alembic upgrade head && alembic downgrade -1 && alembic upgrade head
alembic check                     # "No new upgrade operations detected"
```

Report each command you ran with its result (counts of passed and skipped
tests). Never call a change done on a skipped check without saying so.
