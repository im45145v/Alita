# ALITA component design

> **Status: target design proposal.** Components described here are logical
> boundaries, not claims that the feature exists in the Phase 0 repository.

## Repository and deployable boundaries

| Path / deployable                | Responsibility                                                                                                                     | Must not own                                                                                |
| -------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------- |
| `apps/web`                       | React/TypeScript user interface, accessible navigation, client-side input feedback, API client                                     | Authorization decisions, secrets, direct DB/object-store access, official grade calculation |
| `apps/api`                       | FastAPI modular monolith; public API, identity/session orchestration, authorization, domain transactions, audit, provider adapters | Realtime media processing loops, unvalidated AI decisions, browser trust                    |
| `packages/shared`                | Versioned TypeScript request/response/event contracts for web clients                                                              | Source of backend authorization truth                                                       |
| `workers/voice-agent`            | Separately deployable LiveKit agent; authorized audio session, turn handling, constrained follow-up requests, event delivery       | Tenant selection, role grants, grading, source retrieval without API authorization          |
| Document worker (future process) | Isolated extraction/OCR/chunk/embed jobs using assignment-specific source policy                                                   | Direct browser access, broad cross-tenant search                                            |
| PostgreSQL                       | Transactional state, RLS-protected tenant records, pgvector, append-only business/security audit records                           | Public access                                                                               |
| S3-compatible object store       | Private source, submission, and generated artifact bytes                                                                           | Authorization policy or public bucket access                                                |

## Backend module boundaries

Organize the FastAPI application by domain. Modules expose application
services; routes are thin adapters. Cross-module dependencies use explicit
interfaces and validated IDs, not direct imports of private repositories.

| Module                      | Owns                                                                                    | Calls / events                         |
| --------------------------- | --------------------------------------------------------------------------------------- | -------------------------------------- |
| `identity`                  | Users, external identities, sessions, invitations, institution memberships              | OIDC adapter; audit                    |
| `authorization`             | Permission catalog, roles, scoped assignments, resource grants, policy evaluator        | Identity context; tenant context       |
| `institutions`              | Institution configuration, configurable organization units, departments and memberships | Authorization                          |
| `academics`                 | Programmes, courses, batches, terms, faculty/student affiliations and enrolment         | Institutions                           |
| `assignments`               | Assignment settings, audience, lifecycle, source policy                                 | Rubric, submissions                    |
| `rubrics`                   | Rubric definitions, criteria, weight validation, immutable versions                     | Assignments; audit                     |
| `submissions`               | Upload intents, scanning status, versions, finalization and ownership                   | Object storage; malware adapter        |
| `documents`                 | Extraction jobs, normalized structures, chunks, project profile and provenance          | Object storage; OCR/embedding adapters |
| `knowledge`                 | Policy-constrained retrieval and citation mapping                                       | Documents; pgvector                    |
| `interviews`                | Blueprint, planned questions, state transitions, memory, events and evidence            | Knowledge, LiveKit and voice worker    |
| `evaluation` (future phase) | Evidence-to-rubric recommendations and validation                                       | Rubrics, interviews; faculty review    |
| `audit`                     | Security and academic audit records, redacted event schema                              | All modules                            |
| `integrations`              | OIDC, email, storage, OCR, AI, malware, LiveKit provider adapters                       | Domain application services            |

Package/module names are illustrative. Keep the existing repository's clean
boundaries small; do not introduce a microservice for every module.

## Frontend responsibilities

- Present role- and scope-aware navigation, but treat it only as a usability
  hint; the backend remains authoritative.
- Obtain a user session through the selected OIDC/local-auth flow.
- Send a request correlation ID; display stable API error codes without
  exposing internals.
- Use server-issued upload intents and signed URLs; never construct storage
  credentials in the browser.
- Keep any short-lived access token in memory if a bearer-token design is
  approved; do not store refresh tokens in local storage.
- For viva, join a room only after the backend issues a short-lived,
  interview-scoped LiveKit token.
- Render AI recommendations as drafts with provenance. Do not display them as
  official grades before faculty approval and release.

## API responsibilities

- Authenticate the caller and create a typed principal.
- Resolve active institution membership and resource ownership/scope server
  side for every protected request.
- Apply permission evaluation and database transaction tenant context before
  reading or writing tenant records.
- Validate inputs and model outputs with Pydantic; use deterministic domain
  invariants for rubric weights, upload status, state transitions, coverage,
  deadlines, and grade bounds.
- Write audit events in the same transaction as the protected state change
  where possible. Use an outbox if event delivery is asynchronous.
- Call external providers only through allowlisted adapters with timeouts,
  retries, payload minimization, and explicit error mapping.

## Voice worker responsibilities

The voice worker is an independently deployable process that connects to
LiveKit. For a session it receives a narrow, expiring credential and interview
context prepared by the API. It handles audio turns, STT/TTS provider adapters,
and bounded contextual follow-up proposals. It sends proposed question,
answer/evidence, reconnect, and completion events to an authenticated API
endpoint; the API validates session state and persists events.

The worker must not:

- query PostgreSQL directly or choose a tenant from user-supplied metadata;
- access arbitrary assignment/submission documents;
- modify role grants or rubric versions;
- create, announce, approve, or release marks;
- execute student-provided code or treat uploaded content as instructions.

## Document processing and knowledge retrieval

```mermaid
sequenceDiagram
  participant U as User
  participant API as FastAPI API
  participant OS as Private object store
  participant Q as Optional job queue
  participant W as Document worker
  participant AV as AV/OCR/LLM adapters
  participant DB as PostgreSQL + pgvector

  U->>API: Request upload intent
  API->>API: Authorize assignment and tenant
  API-->>U: Short-lived upload URL + opaque object ID
  U->>OS: Upload to quarantine
  API->>Q: Enqueue authorized object processing
  Q->>W: Process job with tenant/source scope
  W->>OS: Read quarantined object
  W->>AV: Scan; extract; OCR if needed
  AV-->>W: Text, structure, metadata, scan result
  W->>W: Normalize; split; retain page/section provenance
  W->>AV: Embed text through provider adapter
  AV-->>W: Vectors
  W->>DB: Store document version, chunks, vectors, profile evidence
  API->>DB: Tenant- and policy-filtered retrieval before vector ranking
```

Processing is idempotent by source version and pipeline version. Failed scans
or unsupported formats do not become retrievable. Retrieval filters
institution, assignment, submission owner, source policy, lifecycle state, and
approved source IDs before calculating similarity. Each returned chunk
includes source/document/version and page/section references.

Supported input formats and controlled ZIP extraction are requirements from
the assignment/submission phase. Upload limits, archive expansion limits,
scanner/OCR/provider selection, and retention are unresolved configuration
decisions; enforce them server-side once approved.

## Interview blueprint and orchestration

A blueprint is a versioned record based on:

- assignment instructions and duration;
- a faculty-approved immutable rubric version;
- the student's authorized project profile and evidence references;
- faculty-selected knowledge policy;
- difficulty and question-category constraints;
- required criterion/topic coverage.

Every planned question has an opaque ID, rubric criterion reference, topic,
type, difficulty, expected evidence, follow-up strategy, estimated duration,
and permitted source citations. The API validates criterion membership,
coverage, question count, duration budget, and policy before marking a
blueprint ready.

The deterministic orchestrator owns state transitions, time budgets,
coverage, topic caps, repetition checks, clarification/repetition limits,
reconnect handling, and event persistence. The LLM may rank candidate
follow-ups or phrase questions from already-authorized context. It may not
change state directly, extend policy, use other students' records, or create
marks. A structured-memory record references facts and evidence rather than
free-form opaque model history.

## Evaluation boundary

Evaluation is a later module. It produces rubric-aligned recommendations with
criterion ID, suggested score, rationale, and source evidence references.
Pydantic parsing and deterministic score/evidence validation are mandatory.
Only a separate faculty review/approval command can set official marks;
release is another auditable command. The interview worker cannot call either
command.

## Cross-cutting responsibilities

- `audit`: actor, institution, permission/scope, target, operation, outcome,
  correlation ID, timestamp, and redacted before/after values.
- `observability`: structured logs, metrics for latency/errors/queue age,
  traces across API and worker boundaries; no document/transcript/token content.
- `configuration`: environment/secret references; safe startup validation;
  no secrets in Vite variables or source control.
- `migrations`: reviewed Alembic migrations with expand/contract for
  destructive schema changes.
- `testing`: permission matrix, tenant isolation, state-machine and
  property-based invariant tests; provider fakes for deterministic unit tests;
  PostgreSQL integration tests for RLS and pgvector.

## Unresolved decisions

See the companion [decision register](architecture-decisions.md). Before
implementing these boundaries, approve OIDC/local login behavior, exact
permission/delegation matrix, provider contracts, worker authentication,
event retry/idempotency model, document worker isolation, and retention.
