# ALITA

Adaptive Learning & Intelligent Teaching Assistant: AI-assisted **project
evaluation and viva** for universities, built first for **MBA / PGP
programmes** (term projects, capstones, summer internships, live cases,
dissertations).

ALITA evaluates a student's project against the faculty's rubric, **cites the
exact passages** behind every recommended mark, and runs an **adaptive viva**
grounded in the student's own submission to check that they really did the
work. Faculty review the evidence, override with reasons, and release the
official result. The AI's output is a recommendation, never the grade.

See [PRODUCT.md](PRODUCT.md) for the product brief (ICP, differentiation,
packaging hypotheses, risks, and next priorities).

## What works today (MVP vertical slice)

| Area              | What you can do                                                                                                                                                                                                      |
| ----------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Multi-tenant SaaS | Institutions, flexible organisation units (programme / term / course / section), course staffing and enrolment, role memberships mapped to **permission codes** (routes never check role names).                     |
| Auth              | Email + password, scrypt hashes, opaque session token in an `HttpOnly`, `SameSite=Lax` cookie (only its SHA-256 is stored), server-side logout/revocation, CSRF header on mutations, login throttling.               |
| Faculty           | Create an assessment from an MBA rubric template, tune criteria and weights, publish (rubric versions become immutable and content-hashed), see the roster, AI recommendations, integrity signals, cohort analytics. |
| Student           | See assigned work, upload PDF / DOCX / PPTX / Markdown / text (text extracted with page / slide / section provenance), track status, take the AI viva in a chat UI, see the released result and feedback.            |
| AI evaluation     | Per-criterion recommended marks, performance band, confidence and rationale, each with **citations to submission chunks and viva turns**. Re-runs are kept as immutable history.                                     |
| Adaptive viva     | Questions anchored on the student's own claims (problem statement, figures, frameworks, recommendation, implementation). Thin or generic answers get a follow-up probe; strong answers escalate to harder variants.  |
| Integrity signals | Generic/boilerplate language density, unsourced figures, thin or ungrounded viva answers, answers read verbatim from the report. Shown to faculty only, labelled as signals, never as misconduct findings.           |
| Human in the loop | Faculty decisions are append-only records (AI marks, final marks, reason, reviewer). Overrides require a reason. Release without a completed viva requires explicit confirmation. Students never see AI drafts.      |
| Institution admin | Cohort analytics (criterion averages, distribution, risk mix, faculty override rate) and an append-only audit trail.                                                                                                 |
| Audit             | Sign-ins, assessment/rubric publication, uploads (with file hashes), viva start/finish, every AI run, overrides and releases. Free text is never logged. PostgreSQL triggers make evidence tables append-only.       |

### AI engine: free and offline by default

The default engine (`AI_PROVIDER=heuristic`) is a **deterministic, rule-based
evaluator** (it is not an LLM, and the UI says so). It needs no API key, sends
no data anywhere and costs nothing, so the product is fully demoable and every
score is reproducible and explainable.

Optionally, point `AI_PROVIDER=openai_compatible` at a **self-hosted**
OpenAI-compatible endpoint (Ollama, vLLM, LM Studio) to rephrase viva
questions and refine scores. LLM output is bounded (±0.15 per criterion),
citations are validated against real chunk IDs (invented ones are dropped),
and any failure falls back to the heuristic engine. Non-local endpoints are
refused unless `AI_ALLOW_REMOTE=true`, so a stray API key cannot cause spend.

## Run it

### Docker Compose

```sh
cp .env.example .env
docker compose up --build
```

- Web app: <http://localhost:5173> (the Vite dev server proxies `/api` to the
  API, so the session cookie stays first-party)
- API docs: <http://localhost:8000/docs>, readiness: <http://localhost:8000/health/ready>

The API container runs `alembic upgrade head`, seeds the demo tenant when
`SEED_DEMO=true` (the default in `.env.example`), then starts Uvicorn. Uploaded
files live in the `api_storage` volume. `docker compose down -v` deletes the
database, uploads and the frontend dependency cache.

### Without Docker

Requires PostgreSQL 16+ with pgvector, Python 3.12+, Node 22+.

```sh
python -m venv .venv && source .venv/bin/activate
pip install -e "apps/api[dev]"
export DATABASE_URL=postgresql+psycopg://alita:alita_local_dev@127.0.0.1:5432/alita
export STORAGE_DIR=$PWD/.storage
(cd apps/api && alembic -c alembic.ini upgrade head && python -m alita.seed)
(cd apps/api && uvicorn alita.main:app --port 8000 --reload) &
npm ci && npm run dev --workspace @alita/web
```

### Demo accounts

All seeded accounts use the password **`alita-demo`** (fictional local demo
data; override it with `DEMO_PASSWORD` before seeding). The sign-in page has
one-click buttons for the first three.

| Role              | Email                                              | Notes                                                                                                |
| ----------------- | -------------------------------------------------- | ---------------------------------------------------------------------------------------------------- |
| Faculty           | `ananya.rao@dim.edu`                               | Teaches SM-401 Strategic Management                                                                  |
| Student           | `aarav@dim.edu`                                    | Nothing submitted yet: use for the full student journey                                              |
| Institution admin | `admin@dim.edu`                                    | Analytics and audit trail                                                                            |
| Faculty           | `vikram.iyer@dim.edu`                              | Teaches MR-402 (has a draft SIP assessment)                                                          |
| Students          | `diya@`, `kabir@`, `meera@`, `rohan@dim.edu`       | Kabir: strong report and viva. Meera: generic report and thin viva (high risk). Rohan: viva pending. |
| Other tenant      | `faculty@northfield.edu`, `student@northfield.edu` | Separate institution, used to show and test isolation                                                |

Sample uploads (fictional) are in [`samples/`](samples/) as PDF, DOCX and PPTX.

### Happy-path walkthrough

1. Sign in as **Prof. Ananya Rao**, then go to **New assessment**. Pick a type (the MBA rubric template follows the type), adjust weights, then **Create & publish**.
2. Sign in as **Aarav Sharma**, open the assessment, upload `samples/term-project-kulhad.pdf`, then **Start viva** and answer the questions. Try a vague answer to see the follow-up probe.
3. Sign in as Prof. Rao again, open the assessment, then **Review**. Check the cited evidence, the viva transcript with per-answer analysis, and the integrity signals. Override a criterion (a reason is required), add feedback, then **Release result**.
4. Sign in as Aarav to see the official result. Sign in as **Dr. Kavita Nair** for analytics and the audit trail.

`e2e/happy_path.py` automates this in a real browser and saves screenshots
(`pip install playwright`, then
`python e2e/happy_path.py --chrome /path/to/chrome`).

## Quality checks

```sh
npm ci && npm run check                       # eslint, prettier, tsc, vitest, build
pip install -e "apps/api[dev]"
ruff check apps/api/src apps/api/tests
ruff format --check apps/api/src apps/api/tests
mypy apps/api/src
pytest apps/api/tests                          # API flow, isolation, auth, engine, extraction
```

Backend tests run against SQLite so CI needs no database. The Alembic
migration is verified against PostgreSQL 16 with pgvector.

## Not production-ready yet

This is a credible MVP, not a production deployment. Known gaps:

- **SSO:** no OIDC/SAML yet (only local email + password). No MFA, password reset or invitations.
- **RLS:** tenant isolation is enforced in application code and covered by tests. PostgreSQL row-level security, a separate least-privilege DB role and composite tenant FKs are designed but not applied.
- **Storage:** files go to local disk behind an `ObjectStore` interface. S3-compatible storage, signed URLs, malware scanning and retention/deletion jobs are not built. Scanned PDFs need OCR, which is not supported yet.
- **AI:** the default engine is heuristic. LLM scoring is optional, only for self-hosted endpoints, and has not been calibrated against faculty marks. No embeddings or RAG yet (pgvector is installed but unused).
- **Viva:** text chat only. Voice (LiveKit) is deferred as per ADR 0003. There is no proctoring or identity verification during the viva.
- **Platform:** no billing or plan limits, no LMS (Moodle/Canvas) or SIS integration, no bulk roster import, no background job queue (evaluation runs inline), and rate limiting is in-memory.
- **Compliance:** DPDP/GDPR consent capture, data-residency controls and a DPIA are still to do.

## Project documentation

- [Product brief](PRODUCT.md)
- [Architecture overview](docs/architecture.md)
- [System architecture](docs/architecture/system-architecture.md)
- [Architecture decisions](docs/architecture/architecture-decisions.md)
- [Component design](docs/architecture/component-design.md)
- [Database design](docs/database/database-design.md)
- [API design](docs/api/api-design.md)
- [Security architecture](docs/security/security-architecture.md)
- [Deployment architecture](docs/architecture/deployment-architecture.md)
- [Security audit](docs/security/security-audit.md)
- [Threat model](docs/security/threat-model.md)
- [Production readiness](docs/architecture/production-readiness.md)
- [Development workflow](docs/development.md)
- [Architecture decision records](docs/adr/)
