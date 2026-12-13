# Working on Alita

Alita is an assessment platform for Indian MBA programmes. Students submit
projects, sit a recorded AI-generated video viva, the AI recommends rubric
marks with cited evidence, and faculty decide and release the result. Read
`PRODUCT.md` first: it says who buys this (programme chairs, deans), what
problem it solves (unverifiable ownership, slow and inconsistent grading, no
accreditation evidence) and what is decided versus still a hypothesis.

## Map

- `apps/api` FastAPI + SQLAlchemy 2 + Alembic, Python 3.12, strict mypy.
  - `src/alita/models.py` every table; `TENANT_REFERENCES` lists composite
    tenant foreign keys.
  - `src/alita/permissions.py` `Perm` codes and role grants.
  - `src/alita/routers/` HTTP endpoints; `deps.py` gives `get_principal`.
  - `src/alita/audit.py` append-only audit log; `rls.py` PostgreSQL
    row-level security binding.
  - `src/alita/ai/` scoring engines (heuristic default, optional LLM);
    `media/` local speech-to-text and face checks; `worker.py` and `jobs.py`
    the optional background queue.
  - `alembic/versions/` numbered migrations (`NNNN_name.py`), one head.
- `apps/web` React + Vite + TypeScript, hash router in `src/App.tsx`, pages
  in `src/pages/`, vitest next to the code.
- `docs/` architecture, API design, database design, security, ADRs. Update
  the relevant one when behaviour changes.

## Rules that keep the product safe

1. **Tenancy.** Every tenant row has `institution_id`, taken from the
   session, never from the request body. Every query filters by it. A new
   reference between tenant tables uses a composite foreign key
   `(institution_id, x_id)` and is listed in `TENANT_REFERENCES`. A new
   tenant table is listed in `rls.TENANT_TABLES` and gets a policy and grants
   in a migration. Use the `add-tenant-table` skill.
2. **Permissions.** Check a `Perm` code on every endpoint. Faculty see only
   the courses they teach (`services.course_ids_for`); admins see their
   institution.
3. **Evidence is append-only.** `audit_logs`, `score_decisions`,
   `criterion_recommendations` and `interview_turns` have triggers that
   refuse UPDATE and DELETE. Write a new row instead.
4. **Faculty decide.** The AI recommends; nothing reaches a student until a
   faculty member releases it. Never let AI output skip that step.
5. **Published rubrics never change.** A rubric version with a
   `content_hash` is immutable; reporting metadata lives beside it.
6. **Privacy.** Exports carry no student names or free-text reasons unless
   the feature needs them, and CSV cells are defused against formula
   injection on the server.
7. **No new paid services or secrets.** Engines run locally or on
   self-hosted endpoints. Tests generate passwords at run time (a secret
   scanner runs on every pull request).
8. **UI copy:** plain English, no em dashes, no exclamation marks, no emoji.

## Checks

CI runs exactly what the `alita-checks` skill runs. PostgreSQL-only tests
skip unless `ALITA_TEST_PG_URL` (and for row-level security
`ALITA_TEST_RLS_PG_URL`) points at an empty database; run them when you touch
models, migrations, tenancy or the worker, because SQLite hides some foreign
key and locking behaviour.

## Agents in this repo

- `alita-domain-expert`: what a feature means for faculty, students and
  programme offices; accreditation and assessment practice.
- `tenancy-security-reviewer`: reviews a diff for cross-tenant leaks,
  permission gaps, append-only and privacy breaks.
- `migration-reviewer`: reviews Alembic migrations against PostgreSQL.
