# ALITA threat model

> **Status: initial proposal.** This model covers the current health-only
> Phase 0 surface and the planned institutional assessment system. Reassess
> before each phase, provider change, or new data class.

## System purpose and security assumptions

ALITA manages institutional identities, academic assignments and submissions,
source documents, interviews, evaluation recommendations, and faculty-approved
results. These records are confidential and institution-scoped. The browser,
uploaded files, model output, external identity claims, provider callbacks,
and realtime client metadata are untrusted.

Current Phase 0 is a development shell with only health routes, PostgreSQL
readiness, and no user or student data. Threats for uploads, AI, grades, and
voice are future threats, not current vulnerable code paths.

## Assets and impact

| Asset                                                      | Primary impact if compromised                                |
| ---------------------------------------------------------- | ------------------------------------------------------------ |
| User credentials, OIDC identities, sessions                | Account takeover, unauthorized institutional access          |
| Role assignments and permission catalog                    | Privilege escalation and broad academic-data exposure        |
| Institution memberships and tenant context                 | Cross-institution data leakage                               |
| Student submissions, source documents, transcripts, audio  | Confidentiality, privacy, academic integrity, legal exposure |
| Rubric versions and assignment policy                      | Assessment manipulation or inconsistent grading              |
| Interview questions, answers, evidence and project profile | Privacy exposure and invalid evaluation                      |
| AI recommendations and faculty decisions                   | Unjust/unauditable results, grade tampering                  |
| Object-store URLs, DB/AI/voice provider credentials        | Data access, cost abuse, service compromise                  |
| Audit records and security telemetry                       | Loss of accountability or disclosure of sensitive data       |
| Availability of API, DB, upload, voice and providers       | Interrupted assessment and loss of trust                     |

## Trust boundaries and data flows

```mermaid
flowchart LR
  Student["Student / faculty browser"]
  Internet["Untrusted network"]
  Ingress["TLS ingress"]
  API["FastAPI API + authorization"]
  DB[("PostgreSQL / RLS")]
  Storage[("Private object storage")]
  DocWorker["Constrained document worker"]
  Vector[("pgvector")]
  LLM["External AI providers"]
  LiveKit["LiveKit"]
  Voice["Voice worker"]
  IdP["Institution IdP"]
  Audit["Append-only audit"]

  Student --> Internet --> Ingress --> API
  API <--> IdP
  API --> DB
  API --> Storage
  Storage --> DocWorker
  DocWorker --> Vector
  DocWorker --> LLM
  API --> LiveKit
  Student <-->|WebRTC| LiveKit
  LiveKit <--> Voice
  Voice --> API
  API --> Audit
  Voice --> Audit
```

Boundaries requiring explicit authorization include browser/API, API/DB,
API/object store, worker/object store, tenant-to-tenant, API/IdP,
API/AI-provider, API/LiveKit, and voice-worker/API.

## Threat actors

- Unauthenticated internet user or local-network peer.
- Malicious authenticated user (student, faculty, examiner, administrator).
- Compromised institution IdP/account or misconfigured claim mapping.
- Malicious or compromised provider, webhook, worker, dependency, or container
  image.
- Attacker supplying crafted files, archives, links, prompt-injection content,
  or false metadata.
- Insider with excessive support/admin privileges.
- Accidental operator error, stale role assignment, tenant misconfiguration,
  or exposed development environment.

## Threat analysis

| Threat                                               | Boundary / affected asset  | Likely control                                                                                                                |
| ---------------------------------------------------- | -------------------------- | ----------------------------------------------------------------------------------------------------------------------------- |
| Credential theft, token replay, weak account linking | Browser/API, identity      | OIDC validation, MFA policy, short-lived access, refresh rotation/reuse detection, secure cookies, account-link proof         |
| Role escalation or unauthorized grant                | API authorization          | Permission codes separate from roles; delegation ceiling; server-side grant checks; audit; negative tests                     |
| Cross-institution or cross-student access            | API/DB/vector/object store | Server-derived tenant; object policy; RLS; composite tenant FKs; filtered retrieval; tenant-scoped signed URLs                |
| Support staff reads academic records                 | Admin/support boundary     | Separate operational permission set, redacted diagnostics, no implicit academic permission, time-limited break-glass          |
| Upload parser exploit / archive bomb                 | Object store/worker        | Quarantine, signature/size/count/ratio limits, malware scan, sandbox and egress restriction, no code execution                |
| Prompt injection in submitted material               | Document/AI boundary       | Treat all retrieved content as data, instruction hierarchy, tool allowlist, no model authority, adversarial tests             |
| RAG returns another student's chunk                  | Vector/AI boundary         | Authorize and filter tenant/assignment/student/source before ranking; citation access check; negative isolation tests         |
| Model invents evidence or marks                      | AI/evaluation boundary     | Structured schema, source references, deterministic validation, preserve uncertainty, separate human approval/release         |
| Replayed or guessed LiveKit room capability          | API/LiveKit/voice          | Short TTL, signed room-scoped token, identity/room claim binding, no tenant data in client metadata, revocation/session check |
| Audio/transcript disclosure                          | Browser/LiveKit/provider   | Consent, minimization, encryption, private rooms, provider DPA/retention, access audit, explicit recording policy             |
| API abuse or AI cost exhaustion                      | Ingress/API/providers      | Rate and quota controls, per-tenant budgets, bounded input/token/retries/time, circuit breakers, alerts                       |
| Supply-chain compromise                              | CI/build/runtime           | Least-privilege Actions token, dependency/image scanning, pinned/reviewed actions, SBOM/signing decision, patch policy        |
| Log or error leakage                                 | API/observability          | Allowlisted structured fields, no request bodies/tokens/transcripts, generic public errors, protected retention               |
| Data loss or ransomware                              | DB/object store/operations | Encrypted backups, object versioning, tested restore, separate backup credentials, retention and deletion workflows           |
| Stale privilege after membership change              | API/session                | Membership/session revocation, short token lifetimes, permission re-evaluation for sensitive actions                          |
| AI worker stale job/cross-tenant context             | Queue/worker               | Signed job envelope, re-resolve ownership, tenant-scoped DB transaction, idempotency, short-lived credentials                 |

## STRIDE summary

| Category               | ALITA examples                                                         | Required defenses                                                                                     |
| ---------------------- | ---------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------- |
| Spoofing               | Forged OIDC claims, stolen student session, forged webhook             | Signature/issuer/audience validation, session rotation/revocation, webhook signatures/replay controls |
| Tampering              | Altered rubric, submission version, interview event, grade             | Immutable versions, transaction constraints, append-only audit, authorized transitions                |
| Repudiation            | Denial of role change, source access, grade edit                       | Durable event/audit record, actor and request IDs, controlled clock and retention                     |
| Information disclosure | Cross-tenant query, signed URL sharing, prompt leakage                 | RBAC + tenant RLS, short URLs, source filtering, redacted logs, provider minimization                 |
| Denial of service      | Huge archives, repeated login/LLM calls, voice-room floods             | Size/time quotas, rate limits, concurrency caps, cost budgets, graceful degradation                   |
| Elevation of privilege | Self-assignment to admin, broad support access, worker token overreach | Delegation ceilings, permission checks, least privilege, narrow service capabilities                  |

## AI risk mapping

The OWASP LLM Top 10 2026 and NIST AI RMF/GenAI Profile inform future
requirements:

- **Govern:** assign product, model, privacy, provider, and human-review
  accountability; document intended use and prohibited use.
- **Map:** identify learner impact, institutional context, source provenance,
  vulnerable populations, and failure consequences.
- **Measure:** test prompt injection, retrieval isolation, unsupported claims,
  criterion coverage, uncertainty, bias, transcription error, latency, and
  cost.
- **Manage:** gate output, require faculty approval for marks, monitor drift,
  limit provider/tool permissions, provide rollback and appeal processes.

Relevant OWASP 2026 topics include prompt injection, sensitive information
disclosure, improper output handling, vector/embedding weaknesses, and
unbounded consumption. The exact model/provider and assessment policy are not
selected.

## Current exposure and assumptions

- Current API has only public health routes; `/health/ready` returns whether the
  database connection is available, not academic data.
- Local credentials are development-only and documented in `.env.example`.
  Ports are being restricted to loopback; a developer must still not expose
  this Compose network as a production service.
- No production ingress, IdP, object storage, queue, AI provider, or LiveKit
  setup is present.
- No business audit trail, data retention, consent, or disaster recovery
  process is implemented.
- Architecture proposals assume private-by-default storage and tenant-scoped
  records; validate these assumptions with institution stakeholders.

## Security test scenarios

Before each capability is accepted, add automated and manual tests for the
relevant cases. At minimum: missing/invalid identity, revoked session,
permission denial, scope mismatch, cross-institution access, student-to-student
access, role escalation, RLS context omission, pool reuse, upload traversal and
expansion limits, malware failure, prompt injection, retrieval isolation,
forged evidence references, AI score bounds, unauthorized approval, token
expiry/replay, observer read-only access, rate limits, and provider outage.
