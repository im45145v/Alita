# ALITA deployment architecture

> **Status: proposal.** Local Compose is already the Phase 0 development
> environment. The production platform, region, availability targets, and
> provider selections are not yet approved.

## Local development

The root `docker-compose.yml` runs:

- `web`: Vite React/TypeScript development server;
- `api`: FastAPI application and health endpoints;
- `db`: PostgreSQL 16 with pgvector and a named development volume.

Each service has a health check. Redis is excluded because Phase 0 has no
required cache or queue workload. The `.env.example` contains local-only
settings; it is not a production secret store. The API migration command is
documented in the root README. There is no local LiveKit, AI provider, or
document worker in Phase 0.

```mermaid
flowchart LR
  Dev["Developer workstation"]
  Compose["Docker Compose network"]
  Web["web :5173"]
  API["api :8000"]
  DB[("db :5432 + pgvector")]
  Vol["Named PostgreSQL volume"]
  Dev --> Web
  Dev --> API
  Dev --> DB
  Web --> API
  API --> DB
  DB --- Vol
```

## Proposed production topology

```mermaid
flowchart TB
  User["Faculty / reviewer / student browser"]
  DNS["DNS + WAF / TLS ingress"]
  Web["Static React assets / CDN"]
  API["FastAPI API replicas"]
  Migrate["Single controlled migration job"]
  PG[("Managed PostgreSQL + pgvector")]
  Store[("Private S3-compatible object storage")]
  Queue["Managed queue or Redis, only if approved"]
  Doc["Isolated document worker pool"]
  Voice["Independent LiveKit voice worker pool"]
  RTC["LiveKit service / SFU"]
  IdP["Institution OIDC IdPs"]
  AI["Approved LLM / embeddings / STT / TTS"]
  Obs["Central logs / metrics / traces / alerts"]
  Secrets["Secret manager + KMS"]

  User --> DNS
  DNS --> Web
  DNS --> API
  API <--> IdP
  API --> PG
  Migrate --> PG
  API --> Store
  API -.-> Queue
  Queue -.-> Doc
  Doc --> Store
  Doc --> PG
  Doc --> AI
  User <-->|WebRTC| RTC
  API -->|short-lived authorized room token| RTC
  RTC <--> Voice
  Voice --> API
  Voice --> AI
  API --> Secrets
  Doc --> Secrets
  Voice --> Secrets
  API --> Obs
  Doc --> Obs
  Voice --> Obs
```

### Network and workload boundaries

- Public ingress exposes only HTTPS web/API endpoints and the provider-required
  WebRTC media paths. PostgreSQL, object storage, queue, and worker management
  interfaces remain private.
- Web assets contain public configuration only. API and workers retrieve
  credentials from a secret manager or workload identity.
- The API runs stateless replicas. Database pool sizing must be bounded by
  aggregate replicas and database connection limits.
- A migration job uses a dedicated deployment identity and runs once per
  release, not in every API replica's startup path.
- Document workers process quarantined content with least-privilege storage
  access, resource/time limits, no arbitrary code execution, and restricted
  network egress.
- Voice workers scale independently from the API; each receives only an
  interview-scoped capability and allowed provider credentials.
- PostgreSQL backups, object versioning/lifecycle, key rotation, disaster
  recovery, and restore tests are required before production.

## Scaling and resilience

- Start with one API deployment, one relational database, and private object
  storage. Scale API replicas on request latency/concurrency and database
  limits.
- Scale document workers on queue age and CPU/memory, subject to tenant quotas
  and document limits. Use idempotent processing and bounded retries.
- Scale voice workers on active room/agent load and realtime latency. Define
  reconnect windows and graceful worker drain.
- Use timeouts, circuit breakers, bounded retries, and clear degraded
  responses for external IdP, storage, OCR, embedding, LLM, STT, and TTS
  failures.
- Keep interview state and audit events durable in the API/database, not only
  in worker memory or LiveKit room metadata.

## Deployment technology options

### Container orchestration

- **Proposed need:** Production must run separately scalable API, document
  worker, and voice worker containers.
- **Alternatives:** Managed container services, Kubernetes, serverless
  containers, or VM-managed Docker.
- **Advantages of managed container services:** Less cluster maintenance and
  simpler first deployment.
- **Disadvantages:** Provider-specific networking and deployment controls;
  Kubernetes adds significant operational overhead.
- **Operational implication:** Select only after cloud, tenancy, SLO, and
  staffing decisions. Do not assume Kubernetes from the use of containers.

### Managed data services

- **Proposed need:** Durable PostgreSQL/pgvector, object storage, backups, and
  encryption.
- **Alternatives:** Self-managed database/object store or a provider-specific
  managed service.
- **Advantages of managed services:** Built-in backups, patching, and
  availability options.
- **Disadvantages:** Cost, provider lock-in, extension/version variation, and
  data-residency restrictions.
- **Operational implication:** Verify pgvector support/version, RLS behavior,
  restore process, key ownership, region, and cross-zone network costs before
  procurement.

### Queue and Redis

- **Proposed need:** Durable asynchronous dispatch for document processing or
  other long-running tasks.
- **Alternatives:** No queue initially, PostgreSQL outbox + polling, managed
  queue, Redis queue/streams.
- **Advantages:** Queue decoupling increases worker resilience and independent
  scaling.
- **Disadvantages:** Adds delivery semantics, duplicate events, retention,
  operations, and failure modes.
- **Operational implication:** Keep this optional until job volume and
  reliability requirements are known; never make Redis the canonical
  business/audit store.
- **Current state:** viva answer processing uses the PostgreSQL option
  (`background_jobs` table, `SELECT ... FOR UPDATE SKIP LOCKED`, an optional
  `worker` Compose service behind the `queue` profile). See ADR 0005.

## Operational controls

- Health: liveness checks process; readiness checks required dependencies;
  worker health includes dependency and lease/heartbeat status.
- Logs: structured JSON, request/trace ID, actor and tenant identifiers only
  when approved and non-sensitive; redact credentials, document text, and
  transcript content.
- Metrics: request latency/errors, DB pool saturation, RLS denials,
  authorization denials, queue age/retries, upload/scanner outcomes, retrieval
  latency, interview reconnects, and provider error rates.
- Alerts: sustained availability/error budget breaches, DB/storage capacity,
  backup failures, queue growth, malware-scanner failure, repeated auth
  failures, and unusual privileged actions.
- Audit: security and grade actions are durable, access-controlled, retained
  under policy, and exportable for investigation.
- Release: migrate with compatibility checks; deploy API/worker versions that
  support the active schema; roll back code separately from irreversible data
  changes.

## Unresolved deployment decisions

Cloud/platform, region/data residency, orchestration, WAF/ingress, backup
retention, RPO/RTO, SLOs, log/trace retention and vendor, secret manager,
object-store versioning, malware/OCR services, queue technology, LiveKit
hosting, media region/recording policy, and on-call ownership require explicit
approval. Production deployment is not defined by the local Compose file.
