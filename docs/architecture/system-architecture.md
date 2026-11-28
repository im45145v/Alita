# ALITA system architecture

> **Status: proposal for review.** This document describes the requested target
> architecture; it is not evidence that these future capabilities are
> implemented. The current repository is a Phase 0 foundation. Phase 1 and
> later security, academic, document-intelligence, and interview decisions
> require approval before implementation.

## Goals and boundaries

ALITA is a domain-independent platform for faculty-controlled project
assessment and viva examinations. It must keep institutional data isolated,
make AI-generated assessments evidence-based, and leave all official marks
under faculty control.

The target system uses a modular monolith for the transactional academic core.
The browser never connects directly to PostgreSQL, object storage, a vector
index, or an AI provider. A separately deployable LiveKit worker owns real-time
media handling; it does not become a second source of truth for assignments,
rubrics, evidence, or grades.

### Logical architecture

```mermaid
flowchart LR
  Browser["React + TypeScript web app"]
  IdP["Institution OIDC identity provider"]
  Edge["TLS ingress / reverse proxy"]
  API["FastAPI modular monolith"]
  DB[("PostgreSQL + pgvector")]
  Objects[("S3-compatible private object storage")]
  Queue["Optional queue / Redis"]
  DocWorker["Document-processing worker"]
  LiveKit["LiveKit SFU / Agents"]
  Voice["Separately deployed voice worker"]
  AI["Pluggable LLM / embedding / STT / TTS providers"]
  Mail["Institutional email / invitation provider"]

  Browser -->|HTTPS JSON / upload intents| Edge
  Edge --> API
  Browser <-->|OIDC redirect / callback| IdP
  API <-->|OIDC discovery, token exchange| IdP
  API --> DB
  API -->|short-lived signed upload/download URLs| Objects
  API -. "enqueue only when asynchronous work is needed" .-> Queue
  Queue -.-> DocWorker
  DocWorker --> Objects
  DocWorker --> DB
  DocWorker --> AI
  API -->|interview authorization and ephemeral room token| LiveKit
  Browser <-->|WebRTC audio| LiveKit
  LiveKit <-->|agent session| Voice
  Voice -->|bounded interview commands and events| API
  Voice --> AI
  API --> Mail
```

The queue, Redis, document worker, and external providers are target
integration points, not Phase 0 services. A queue is introduced only when
measured asynchronous workloads need retries, durable dispatch, or independent
scaling. Redis is not a default system of record.

## Runtime and trust boundaries

1. **Browser boundary:** The web app presents authenticated user workflows and
   sends requests to the API. It may keep short-lived access credentials in
   memory but must not contain provider secrets or database credentials.
2. **API boundary:** FastAPI authenticates the principal, resolves active
   institution membership on the server, authorizes each operation, validates
   request schemas, and applies tenant context to database transactions.
3. **Data boundary:** PostgreSQL stores normalized records and pgvector
   embeddings. Object storage holds quarantined and approved source objects.
   Both are private and accessed through server-side policy checks.
4. **AI boundary:** Provider adapters receive only the minimum authorized
   context. Documents and student submissions are untrusted data, never
   instructions. Outputs are parsed into Pydantic schemas and checked by
   deterministic application rules.
5. **Realtime boundary:** The voice worker receives an interview-scoped
   capability, not broad database credentials. LiveKit carries media; the API
   owns interview state and validates every state transition.
6. **Institution boundary:** Every tenant-owned row is tied to an institution.
   The tenant is derived from authenticated membership and requested resource
   context, never accepted as authority merely because the client supplied an
   institution ID.

## Core workflows and data flow

### Identity and tenant context

An institution may use local ALITA credentials, an OIDC identity provider, or
both, subject to institution configuration. An external identity maps by
`(issuer, subject)` to one ALITA user. Membership is a separate, revocable
relationship. A user may belong to multiple institutions and hold different
roles at different scopes.

For each protected request, the API resolves the user, active membership,
resource institution, permission, and scope. A mismatch fails closed. A
platform-level support permission does not imply access to academic records.
See [Security architecture](../security/security-architecture.md).

### Assignment, submission, and source processing

Faculty configure an assignment, its permitted knowledge sources, a rubric
version, deadlines, and target students/batches/groups. Rubric versions are
immutable after they are used. Student uploads enter quarantine, pass type,
size, archive-expansion, and malware checks, and receive a versioned object
record. A finalization action closes the submission version according to the
assignment policy.

Document processing extracts normalized text and structural metadata,
preserves source/page/section references, optionally OCRs scanned pages, and
creates source-attributed chunks. A provider adapter creates embeddings which
are stored with tenant, assignment, submission, source, and policy metadata.
Retrieval filters authorized metadata before vector ranking; vector similarity
does not confer permission.

### Interview lifecycle

An approved blueprint is constructed from assignment instructions, the
approved rubric version, the student's permitted project profile, the
faculty's knowledge policy, duration, difficulty, and required coverage.
Deterministic orchestration controls coverage, time budgets, repetition,
transition validity, and evidence references. An LLM can propose contextual
follow-ups but cannot bypass those constraints or produce marks.

```mermaid
stateDiagram-v2
  [*] --> CREATED
  CREATED --> AUTHENTICATED
  AUTHENTICATED --> READY
  READY --> INTRODUCTION
  INTRODUCTION --> INTERVIEWING
  INTERVIEWING --> CLARIFICATION
  CLARIFICATION --> INTERVIEWING
  INTERVIEWING --> RECONNECTING
  RECONNECTING --> INTERVIEWING
  INTERVIEWING --> COMPLETED
  COMPLETED --> EVIDENCE_PROCESSING
  EVIDENCE_PROCESSING --> EVALUATION_PENDING
  EVALUATION_PENDING --> FACULTY_REVIEW
  FACULTY_REVIEW --> APPROVED
  APPROVED --> RELEASED
  CREATED --> CANCELLED
  AUTHENTICATED --> EXPIRED
  READY --> EXPIRED
  INTERVIEWING --> EXPIRED
  INTERVIEWING --> REVIEW_REQUIRED
  EVIDENCE_PROCESSING --> FAILED
  EVALUATION_PENDING --> REVIEW_REQUIRED
  FACULTY_REVIEW --> REVIEW_REQUIRED
  REVIEW_REQUIRED --> FACULTY_REVIEW
  FACULTY_REVIEW --> CANCELLED
```

The state diagram is a target workflow, not an implementation contract yet.
Allowed edges, retry rules, timeouts, and which states are terminal must be
specified and tested before the interview phase begins. Every accepted
transition is an append-only event. Only a faculty-authorized reviewer can
approve official marks; AI output remains a recommendation.

### Evaluation and official marks

The evaluation pipeline associates each recommendation with a rubric version,
criterion, transcript/project evidence, and source reference. Deterministic
validation checks schema, criterion coverage, score bounds, and evidence
references. A faculty reviewer may edit, reject, or accept recommendations.
The official result is a separate, auditable faculty action with a release
step; AI services cannot call that action.

## Quality attributes

- **Isolation:** Tenant-scoped queries, authorization checks, and PostgreSQL
  row-level security (RLS) provide defense in depth.
- **Auditability:** Security-sensitive membership, role, source-policy,
  submission-finalization, interview, evaluation, approval, and release changes
  have actor, scope, timestamp, request correlation, and before/after metadata.
- **Availability:** The API and voice worker can be scaled independently;
  PostgreSQL remains the transactional authority.
- **Modularity:** Domain modules communicate through application services and
  explicit interfaces, not direct cross-module table manipulation.
- **Replaceability:** Identity, storage, LLM, embedding, STT, TTS, malware scan,
  OCR, and LiveKit integrations are behind adapters.
- **Human oversight:** No AI path directly changes or publishes official marks.

## Proposed implementation sequence

Each phase is an independent approval and acceptance gate. Do not start a later
phase merely because it appears in this target sequence.

| Phase           | Scope                                                                                | Depends on                            |
| --------------- | ------------------------------------------------------------------------------------ | ------------------------------------- |
| 0               | Repository and development foundation (present in repository)                        | —                                     |
| 1               | Authentication, authorization, tenant isolation, and audit foundation                | Approved security and database design |
| 2               | Institution and configurable academic organization                                   | Phase 1                               |
| 3               | Assignments, immutable rubric versions, source controls, submissions, secure uploads | Phases 1–2                            |
| 4               | Document extraction, project profile, chunking, embeddings, filtered retrieval       | Phases 1–3                            |
| 5               | Interview blueprint, state machine, realtime voice integration, simulated tests      | Phases 1–4                            |
| Future approval | Evaluation, faculty review, official approval, release, reporting                    | Phases 1–5                            |

```mermaid
flowchart LR
  P0["Phase 0: foundation"] --> P1["Phase 1: identity, RBAC, tenancy, audit"]
  P1 --> P2["Phase 2: institution and academic organization"]
  P1 --> P3["Phase 3: assignments, rubrics, submissions"]
  P2 --> P3
  P3 --> P4["Phase 4: document intelligence and project profile"]
  P1 --> P4
  P4 --> P5["Phase 5: blueprint, interview state, voice"]
  P1 --> P5
  P5 --> P6["Future approval: evaluation and faculty release"]
```

## Unresolved decisions

The full decision register is in
[Architecture decisions](architecture-decisions.md). In particular, identity
provider/tenant onboarding, database RLS ownership, role-grant policy, academic
hierarchy configuration, storage/scanning/OCR providers, AI/voice providers,
data residency, retention, and production hosting require explicit decisions.
