# Architecture overview

Phase 0 establishes a small, single-repository foundation:

- `apps/web`: React and TypeScript browser application, built with Vite.
- `apps/api`: FastAPI application with Pydantic response schemas and a
  SQLAlchemy database connection.
- `packages/shared`: TypeScript contracts shared by frontend packages.
- `workers/voice-agent`: reserved boundary for a future LiveKit worker; no
  worker code or voice dependencies are included yet.
- `infrastructure`: local infrastructure notes; Docker Compose is at the
  repository root.
- `docs/adr`: records the initial architecture decisions.

The API is a modular monolith. PostgreSQL 16 is the system database; its image
includes pgvector and the initial Alembic migration enables the extension.
Redis and object storage are intentionally deferred until a confirmed workflow
requires them. Slow per-answer viva work can run in a background worker
(`python -m alita.worker`, same API package and image) that claims jobs from
a PostgreSQL table with `SKIP LOCKED`; see ADR 0005.

The `/health/live` endpoint reports that the API process is responsive.
`/health/ready` also executes a database query, so it only reports ready when
PostgreSQL is reachable. Configuration is read from environment variables;
local-only defaults are used for Compose.

Authentication, authorization, institutional boundaries, assignments,
submissions, AI orchestration, voice, and grade workflows are not implemented
in Phase 0. No frontend code connects directly to the database.

The proposed target design is documented in the
[system architecture](architecture/system-architecture.md),
[component design](architecture/component-design.md),
[database design](database/database-design.md),
[API design](api/api-design.md), [security architecture](security/security-architecture.md),
and [deployment architecture](architecture/deployment-architecture.md).
These documents are proposals requiring approval for future phases; see the
[decision register](architecture/architecture-decisions.md). The current
[security audit](security/security-audit.md),
[threat model](security/threat-model.md), and
[production-readiness status](architecture/production-readiness.md) document
gaps in the Phase 0 implementation.
