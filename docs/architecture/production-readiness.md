# ALITA production-readiness status

**Assessment date:** 2026-11-28  
**Decision:** **Not production-ready.**  
**Scope:** Phase 0 repository and the proposed future architecture. This
checklist is not a compliance attestation or external penetration-test report.

## Update: MVP vertical slice (2026-12-01)

Branch `feat/mba-saas-mvp` adds local auth with hashed opaque sessions,
permission-code authorization, tenant-scoped data model and migration,
submissions with text extraction, evidence-cited AI recommendations (offline
heuristic engine by default), an adaptive text viva, faculty override and
release, admin analytics, and an append-only audit trail. Cross-tenant and
cross-student access tests are included. The decision below still applies:
SSO, RLS, object storage and scanning, rate limiting, and the deployment items
remain open (see README "Not production-ready yet").

## Current evidence

### Implemented and locally verified

- React/TypeScript Vite development shell and FastAPI health routes.
- Docker Compose with PostgreSQL 16/pgvector, API, and web development
  services; local health checks and explicit Alembic migration.
- `.env.example` contains development-only values; `.env` is gitignored.
- Unit tests, frontend lint/format/type/build checks, Python Ruff/mypy/pytest,
  and a CI workflow definition.
- Application health requests now receive a server-generated request ID and
  application logs use JSON with an allowlist of safe fields.
- Current Compose ports are bound to loopback; app containers run as
  non-root.
- npm advisory audit reported no known vulnerabilities; the GitHub Advisory
  Database query returned no alerts for the reviewed Python/Actions versions.
- An independent read-only security review found no exploitable vulnerability
  in the Phase 0 health-only application surface.

### Not implemented or not proven

- Authentication, OIDC, authorization, roles/permissions, tenant isolation,
  database RLS, and a durable audit trail.
- Institutional and academic records, protected submissions, storage, malware
  scanning, document parsing, RAG, AI providers, LiveKit, evaluation, and
  faculty grade approval.
- Production build/deployment, TLS/ingress, managed secrets, production DB
  role separation, rate limiting, backup/restore, retention/deletion, privacy
  consent, high availability, load capacity, and incident response.
- PostgreSQL/pgvector/RLS integration tests in CI, production image scanning,
  SBOM/signing, and production configuration policy checks.
- End-to-end GitHub-hosted CI completion was not evidenced by this audit.

## Release gates

| Gate                                | Required evidence                                                                                                                                         | Status              |
| ----------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------- |
| Identity and session security       | Approved OIDC/local-auth policy; login, refresh rotation, logout/revocation, account-linking and expiry tests                                             | **Blocked**         |
| Authorization and tenant boundaries | Permission matrix, server-side scope checks, negative cross-tenant/cross-student tests, PostgreSQL RLS under app role                                     | **Blocked**         |
| Privileged administration           | Delegation ceilings, support-data separation, time-bounded grants, security audit                                                                         | **Blocked**         |
| Database                            | Non-owner app role, migrations, RLS tests, secrets, backup and restore evidence (role `alita_app` and RLS built, opt-in, tested on local PostgreSQL only) | **Partial**         |
| Files and documents                 | Quarantine, file/ZIP limits, malware scan, parser isolation, retention/deletion tests                                                                     | **Not implemented** |
| AI and RAG                          | Prompt-injection, vector isolation, output schema/evidence validation, provider privacy, cost limits, human approval tests                                | **Not implemented** |
| Realtime voice                      | Scoped short-lived room tokens, authorization, reconnection/failure tests, consent/retention decision                                                     | **Not implemented** |
| Evaluation and grades               | Immutable AI recommendation, human modification audit, unauthorized approval denial, authorized release                                                   | **Not implemented** |
| Production runtime                  | Production images (no dev server/reload), TLS, non-root, private dependencies, secret manager, network policy                                             | **Blocked**         |
| Operations and resilience           | SLOs, alerting, rate limits, capacity tests, dependency failure recovery, DR tabletop and restore test                                                    | **Blocked**         |
| Privacy and governance              | Data map, consent, retention/erasure, residency, provider agreements, risk owner and incident plan                                                        | **Blocked**         |
| Security verification               | ASVS level selected and verified; independent penetration test; AI red-team and privacy review                                                            | **Not started**     |

## Minimum production deployment criteria

1. Approve the architecture decision register and assign accountable owners for
   identity, tenancy, privacy, AI, and operations.
2. Complete Phase 1 and pass all identity, privilege-escalation, RLS, and
   cross-tenant tests before writing real institutional records.
3. Complete the institution and academic data model with scoped admin and
   student-ownership tests.
4. Complete secure uploads and document processing only after malware,
   isolation, retention, and RAG filtering are tested.
5. Complete interview and evaluation controls, including state-machine tests,
   source evidence, immutable AI recommendations, and human-only official
   approval.
6. Build a production deployment separately from local Compose. No
   `--reload`, Vite dev server, sample password, public database port, or
   developer `.env` in production.
7. Configure TLS, private networking, secret management, key rotation, backups,
   restore procedures, central redacted logs, metrics, and alerts.
8. Run integration, load, resilience, restore, privacy, and manual security
   tests; review and disposition all findings before launch.

## Outstanding human review

Require security, privacy/legal, academic governance, accessibility, and
operations review. In particular, determine identity provider support, MFA,
tenant deployment model, academic hierarchy configuration, data residency,
consent and retention for student documents/audio/transcripts, external AI
provider data use, appeal process, official-grade release, and incident
ownership. No deployment approval can be inferred from passing unit tests or
from this document.
