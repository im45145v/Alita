# Architecture decisions and decision register

> **Status: proposed target architecture.** Existing Phase 0 records in
> `docs/adr/` cover only the initial modular-monolith, PostgreSQL/pgvector, and
> Redis/voice boundaries. They do not approve the future identity, tenancy,
> data, AI, or production choices below. Obtain product/security approval
> before implementing those choices.

## Decision status

- **Confirmed direction:** Explicit technology constraints from the product
  brief (React/TypeScript, Python/FastAPI/Pydantic, PostgreSQL/pgvector,
  Docker/Compose, LiveKit Agents for future realtime voice, provider
  abstractions).
- **Accepted for Phase 0:** Existing ADRs under `docs/adr/`.
- **Proposed:** Recommended choices below, subject to approval and deployment
  constraints.
- **Unresolved:** Requires an owner decision; do not silently infer it.

## Major technology and architecture choices

### React + TypeScript web application

- **Why needed:** The product confirms a component-based React frontend and
  type-safe browser application for faculty, reviewers, coordinators, and
  students.
- **Alternatives:** Vue, Angular, server-rendered templates, or a mobile-first
  native client.
- **Advantages:** Mature ecosystem, broad component/testing support, and
  shared TypeScript contracts with the API client.
- **Disadvantages:** Client code is public and untrusted; duplicated domain
  validation is possible; the SPA needs careful session and CSRF design.
- **Operational implications:** Serve static assets behind TLS/CDN; inject only
  public configuration at build/runtime; use CSP; never ship provider secrets.
- **Status:** Confirmed technology direction. Specific component library and
  state-management library remain unresolved; start without either unless
  demonstrated need exists.

### Python + FastAPI + Pydantic modular monolith

- **Why needed:** The product confirms Python/FastAPI/Pydantic. A modular
  monolith keeps institutional transactions and authorization within one
  deployable API while preserving domain boundaries.
- **Alternatives:** Django, Flask, a microservice-per-domain design, or a
  workflow framework.
- **Advantages:** Typed request/response validation, generated OpenAPI,
  straightforward dependency-based authorization, and low initial operations
  cost.
- **Disadvantages:** Module boundaries require discipline; asynchronous
  workloads can contend for API capacity if not moved to workers.
- **Operational implications:** Run multiple stateless API instances behind
  ingress when needed; share no in-memory authorization state; use DB
  migrations; move durable long-running jobs to a separately operated worker.
- **Status:** Confirmed technology direction and proposed deployment shape.

### PostgreSQL with pgvector

- **Why needed:** Relational transactions fit identity, scoped membership,
  academic records, audit, and rubric-version invariants. pgvector provides
  vector storage and metadata filtering alongside authorized source records.
- **Alternatives:** Separate relational and vector databases, a managed vector
  service, or storing embeddings as unindexed blobs.
- **Advantages:** One access-control and backup boundary, transactional
  metadata/vector lifecycle, established integrity constraints, and no
  separate vector service at the start.
- **Disadvantages:** Vector index tuning, recall, and large-scale retrieval
  require operational expertise; tenant filters must be part of every query.
- **Operational implications:** Managed PostgreSQL with pgvector where
  available; backup/restore drills; migration ownership; dedicated non-owner
  application role; tenant RLS; index and vacuum monitoring.
- **Status:** Confirmed technology direction. Shared-cluster RLS versus
  institution-per-database isolation remains an approval decision.

### S3-compatible private object storage

- **Why needed:** Source documents, submissions, transcripts, and exports can
  be large and must not be stored in frontend memory or relational rows.
- **Alternatives:** PostgreSQL large objects, local filesystem, or vendor-only
  blob APIs.
- **Advantages:** Durable object lifecycle, multipart uploads, encryption, and
  short-lived signed URLs without routing file bytes through the API.
- **Disadvantages:** Object authorization and database metadata can diverge;
  provider-specific retention, regionality, and version semantics differ.
- **Operational implications:** Private buckets, server-issued short-lived
  URLs, quarantine/clean namespaces, lifecycle retention, checksum/size
  verification, encryption keys, malware scanning, and orphan-object cleanup.
- **Status:** Confirmed compatible direction; cloud/provider, region, malware
  scanner, retention, and encryption-key owner are unresolved.

### LiveKit Agents and WebRTC

- **Why needed:** Realtime viva media and agent orchestration are explicit
  product direction; media sessions need independent scaling from academic
  CRUD/API workloads.
- **Alternatives:** Build an SFU/agent stack, use a telephony provider, or
  conduct browser audio without a managed realtime layer.
- **Advantages:** Purpose-built realtime rooms, token-scoped participation,
  agent integration, and an isolated worker boundary.
- **Disadvantages:** Adds a stateful operational dependency and provider
  selection; network traversal, recording policy, and regional latency matter.
- **Operational implications:** Deploy voice workers separately, issue
  short-lived room tokens only after authorization, restrict worker
  capabilities, monitor disconnects/latency, and do not treat LiveKit room
  state as the audit source of truth.
- **Status:** Confirmed technology direction for a future phase; LiveKit Cloud
  versus self-hosting and recording policy are unresolved.

### OIDC for institutional identity; local credential option

- **Why needed:** Institutions need federation with their existing identity
  systems, while some initial environments may require local accounts.
- **Alternatives:** SAML-only federation, a hosted identity broker, a
  self-hosted identity product, or password-only accounts.
- **Advantages:** OIDC Authorization Code flow with PKCE is broadly supported,
  supports institution-owned authentication, and separates authentication
  from ALITA permissions.
- **Disadvantages:** Provider claims and group semantics vary; account linking,
  provisioning, MFA requirements, logout, and issuer metadata require explicit
  policy.
- **Operational implications:** Validate issuer, audience, signature, nonce,
  state, redirect URI, and key rotation; map `(issuer, subject)` to an external
  identity; do not trust identity-provider groups as ALITA permissions without
  a mapping policy.
- **Status:** OIDC foundation required by requested Phase 1; provider,
  broker, provisioning, local login, MFA, and account-linking policy are
  unresolved.

### Permission-based RBAC with scoped assignments

- **Why needed:** A user may hold multiple roles across institutions,
  departments, assignments, and resources; role labels alone cannot safely
  authorize an action.
- **Alternatives:** Role-name checks, a full external policy engine, or
  attribute-only authorization.
- **Advantages:** Explicit permission catalog, role-permission mapping,
  time-bounded grants, and server-side scope evaluation are auditable and
  understandable.
- **Disadvantages:** Permission catalogs and cross-scope inheritance can become
  complex; broad default roles are dangerous.
- **Operational implications:** Deny by default; authorize each protected
  command and query; require grantor authority at the exact scope; audit every
  grant/revoke; do not allow platform-support permission to imply academic
  data access.
- **Status:** Required policy direction; permission catalog, delegation rules,
  break-glass, and scope inheritance need approval.

### Row-level security for tenant defense in depth

- **Why needed:** Application checks alone are vulnerable to missed filters;
  tenant-owned rows should be protected by the database as well.
- **Alternatives:** Application-only tenant filtering, one database per
  institution, or schema-per-institution.
- **Advantages:** Shared-database RLS makes accidental unscoped SQL fail closed
  when the tenant context is absent and can simplify operations for many
  institutions.
- **Disadvantages:** Connection pools, background workers, migrations,
  `SECURITY DEFINER`, and table-owner bypass rules are easy to misconfigure.
  RLS does not replace endpoint permission checks.
- **Operational implications:** Set a transaction-local tenant identifier
  resolved by the server, use a non-owner/non-`BYPASSRLS` app role, force RLS
  where appropriate, test pooled-connection reset, and run negative cross-
  tenant tests.
- **Status:** Proposed default. Must be approved with the database operating
  model before Phase 1.

### Redis and asynchronous jobs

- **Why needed:** A broker/cache may become necessary for durable document
  processing, retries, or short-lived realtime coordination.
- **Alternatives:** Synchronous requests, PostgreSQL outbox/queue, a managed
  queue, or Redis Streams/queue library.
- **Advantages:** Redis can support low-latency coordination and queue
  workloads; a PostgreSQL outbox improves transactional dispatch.
- **Disadvantages:** Every additional service requires availability, access
  control, monitoring, retention, and failure handling. Redis is not durable
  storage by default.
- **Operational implications:** Defer until a measured use case exists. If
  chosen, define delivery semantics, idempotency, retries, dead-lettering, and
  data TTL explicitly.
- **Status:** Not required by Phase 0; broker selection unresolved.

### Docker and Docker Compose

- **Why needed:** Reproducible local services and deployment-ready container
  packaging are confirmed requirements.
- **Alternatives:** Host-installed dependencies, Vagrant, or a local
  Kubernetes distribution.
- **Advantages:** Low-friction local setup, consistent dependencies, and
  service health ordering.
- **Disadvantages:** Compose is not a production orchestrator; bind mounts,
  default passwords, and exposed ports are local-only patterns.
- **Operational implications:** Keep local Compose distinct from production
  manifests; production must use secret management, network policy, TLS, and
  managed data services or an explicitly operated platform.
- **Status:** Confirmed for local development; production platform unresolved.

### Alembic migrations

- **Why needed:** The database schema must evolve consistently across local,
  test, staging, and production environments.
- **Alternatives:** Hand-run SQL, ORM metadata auto-creation, or a different
  migration tool.
- **Advantages:** Versioned, reviewable, reversible where safe, and compatible
  with SQLAlchemy.
- **Disadvantages:** Destructive migrations and long locks can affect data and
  availability.
- **Operational implications:** Review each migration, use expand/migrate/
  contract for incompatible changes, back up before risky changes, and use one
  controlled migration job per deployment.
- **Status:** Present foundation; production migration procedure still needs
  operations approval.

### Structured logging, metrics, and tracing

- **Why needed:** Institutional deployments require security investigation,
  service health, request correlation, and performance diagnosis.
- **Alternatives:** Plain text logs, vendor-only agents, or a complete
  observability suite from day one.
- **Advantages:** JSON logs and correlation IDs provide portable operations;
  metrics/traces can be added behind OpenTelemetry-compatible interfaces.
- **Disadvantages:** Telemetry can leak personal or academic information and
  increase cost/complexity.
- **Operational implications:** Never log credentials, tokens, document text,
  transcript content, or secrets. Define retention and access controls before
  enabling central export. Structured logging remains a Phase 0 gap to close.
- **Status:** Requirements confirmed; telemetry backend and retention
  unresolved.

## Unresolved decisions (approval required)

1. **Institution identity:** Which OIDC providers/brokers are supported?
   Is local password login enabled, and how are accounts linked/provisioned?
2. **Authentication policy:** MFA, password rules, session duration, access
   token format/lifetime, refresh rotation/reuse response, browser storage, and
   logout semantics.
3. **Tenant operating model:** Shared PostgreSQL + RLS, dedicated database
   tiers, or a hybrid? Who may set the DB tenant context?
4. **Authorization policy:** Exact permission catalog, grantor/delegation
   matrix, role default grants, scope inheritance, break-glass, and observer
   approval/expiry.
5. **Institution onboarding:** Who creates institutions and the first admin?
   Which workflows require invitation, approval, or verified email?
6. **Academic model:** Which configurable organizational-unit types and
   relationships are required for an institution? Which terms are mandatory?
7. **Documents:** Storage provider/region, upload quotas, archive expansion
   limits, malware scanner, OCR provider, retention, deletion, and legal hold.
8. **AI:** Approved model/embedding providers, residency, retention/training
   policy, prompt/version governance, confidence thresholds, and fallback
   behavior.
9. **Voice:** LiveKit deployment, recording consent/retention, STT/TTS
   providers, network regions, and disconnect/reconnect thresholds.
10. **Production operations:** Cloud/platform, tenant data residency, SLOs,
    backup retention, RPO/RTO, key management, incident response, and
    observability destinations.
11. **Academic policy:** Rubric approval/version rules, who may approve/release
    grades, student data retention, and external examiner access duration.

## Decision gate

Treat the proposals in this document and the companion database/security
designs as drafts. Do not implement Phase 1 authentication, RLS policy, or
privileged role assignment until the security owner and product owner approve
the unresolved choices that affect those controls.
