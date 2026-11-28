# ALITA production-readiness security audit

**Assessment date:** 2026-11-28  
**Status:** Not production-ready  
**Scope:** Repository state at the audit date, including Phase 0 code and
architecture proposals. This is a repository review, not a penetration test,
compliance certification, cloud configuration review, or legal/privacy
assessment.

## Executive summary

The current executable API exposes only liveness and readiness endpoints. It
has no authentication, academic records, role authorization, file uploads,
AI/RAG, LiveKit, or grade workflow. The security reviewer found no exploitable
vulnerability in this narrow Phase 0 application surface. That finding must
not be interpreted as production readiness: authentication, tenant isolation,
database policies, security audit, production deployment, privacy controls,
and nearly all product surfaces are unimplemented.

The audit identified two concrete development-environment hardening issues:
Compose published the database and app ports on all host interfaces while
using documented local defaults, and both app containers ran as root. The
current branch changes bind those ports to loopback and run both app containers
as non-root. JSON request logging with a server-generated correlation ID was
also added to close a Phase 0 observability gap. These changes do not replace
production controls.

**Release decision:** Block production and all real student/institution data
until the Critical/High gates below are resolved and verified. Do not describe
the system as production-ready.

## Method and reference frameworks

- Reviewed current tracked application, Compose, Dockerfiles, GitHub Actions,
  environment example, database migration, tests, and available architecture
  docs.
- Ran `npm audit`; it reported zero known vulnerabilities at audit time.
- Queried the GitHub Advisory Database for installed Python dependencies and
  configured Actions versions; it reported no known advisories for the queried
  versions. Advisory results are point-in-time and do not replace continuous
  scanning.
- Invoked a read-only security review agent. It found no exploitable issue in
  the current health-only API surface and identified production gates.
- Reviewed the risks against OWASP ASVS 5.0.0 themes, the OWASP Top 10 for LLM
  Applications 2026, and the NIST AI RMF / Generative AI Profile. Framework
  mapping is qualitative; this is not an ASVS verification assessment.

## Findings

Severity describes the risk of deploying the intended institutional product,
not exploitability of functionality that does not exist. “Production gate”
means the listed controls must exist before the relevant data or capability is
enabled.

| ID     | Severity                          | Finding and evidence                                                                                                                                                                                                                                 | Status                                                                                        |
| ------ | --------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------- |
| SEC-01 | **High — production gate**        | Authentication and authorization are absent. `apps/api/src/alita/main.py` includes only health routes; there is no user/session/permission model. There is no current protected academic endpoint, so this is not a present data-disclosure exploit. | Open; implement and test before user or academic data                                         |
| SEC-02 | **High — production gate**        | Tenant isolation and database access policies are absent. No tenant tables, RLS policies, tenant context, or non-owner app DB role exist.                                                                                                            | Open; implement and test before multi-institution records                                     |
| SEC-03 | **High — production gate**        | No production deployment artifact or environment exists. Compose runs Vite and Uvicorn `--reload` and is a development stack only.                                                                                                                   | Open; create separately reviewed production packaging and deployment controls                 |
| SEC-04 | **High — future capability gate** | Upload, archive extraction, document parsing, malware scanning, RAG, AI output validation, and LiveKit controls are not implemented. There is no present parser/LLM/voice attack surface.                                                            | Open; require threat-specific tests before enabling each capability                           |
| SEC-05 | **High — future capability gate** | No durable audit or official-grade approval model exists. Phase 0 stores no grades; future AI recommendations must not publish marks.                                                                                                                | Open; implement immutable recommendation history and authorized human approval before grading |
| SEC-06 | **High — governance gate**        | Backup/restore, retention/deletion, consent, data residency, incident response, and RPO/RTO are undefined.                                                                                                                                           | Open; product, institutional, legal, and operations decisions required                        |
| SEC-07 | **High — fixed in this branch**   | Compose originally published PostgreSQL (`5432`), API (`8000`), and web (`5173`) on all host interfaces while including an openly documented local database password. This could expose a developer's local database to an untrusted LAN.            | Fixed and verified: Compose binds ports to `127.0.0.1`; local web/API/DB integration passed   |
| SEC-08 | **Medium — fixed in this branch** | API and web containers ran as root. A compromised dev process would have unnecessary container privileges.                                                                                                                                           | Fixed and verified: API runs as UID 10001; web runs as UID 1000                               |
| SEC-09 | **Medium — fixed in this branch** | API logs were not structured and had no request correlation. Sensitive request bodies are not currently logged, but incident investigation would be difficult.                                                                                       | Fixed and verified: JSON allowlisted fields, generated `X-Request-ID`, and logging tests pass |
| SEC-10 | **Medium — production gate**      | No rate limiting or resource/cost quota is configured. Current routes are only health checks; this becomes material before authentication, uploads, search, or AI-consuming endpoints are exposed.                                                   | Open; define per-operation and per-tenant policy                                              |
| SEC-11 | **Medium — production gate**      | The readiness endpoint is unauthenticated and reports database availability. It is low-sensitivity in the current loopback-only Compose setup but should be ingress-restricted or return minimal information in production.                          | Open; define external/internal health routing                                                 |
| SEC-12 | **Medium — production gate**      | CI runs unit/static checks but no PostgreSQL/pgvector/RLS integration test, image scan, SBOM, or deploy-policy check.                                                                                                                                | Open; add database integration and supply-chain gates before Phase 1 deployment               |
| SEC-13 | **Low**                           | Dependency lock/audit is point-in-time; Python is pinned in `pyproject.toml` but no Python lockfile is checked in.                                                                                                                                   | Open; approve a reproducible Python lock strategy and scheduled advisory scanning             |
| SEC-14 | **Low**                           | GitHub Actions use version tags rather than immutable commit SHAs. Workflow has read-only `contents` permission, reducing but not eliminating supply-chain risk.                                                                                     | Open; decide SHA pinning and automated update process                                         |

No Critical finding was confirmed in the current Phase 0 API surface. This does
not downgrade SEC-01 through SEC-06: they are explicit production launch
blockers for the intended application.

## Twenty-domain coverage

| Review area                      | Current assessment                                                                                                                   |
| -------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------ |
| 1. Authentication                | Not implemented; no login/session routes                                                                                             |
| 2. Authorization / escalation    | Not implemented; no protected business operations                                                                                    |
| 3. Multi-tenant isolation        | Not implemented; no tenant data exists                                                                                               |
| 4. Database access policies      | Database used only for readiness `SELECT 1`; no RLS/app-role split                                                                   |
| 5. Upload / parsing              | Not implemented; no present parser attack surface                                                                                    |
| 6. Prompt injection              | No LLM feature yet; future control requirement                                                                                       |
| 7. RAG access controls           | No vector queries/chunks yet; future control requirement                                                                             |
| 8. AI output validation          | Only health Pydantic response exists; no model output boundary                                                                       |
| 9. LiveKit room security         | No LiveKit service/worker yet                                                                                                        |
| 10. API rate limiting            | No limiter; health-only surface today                                                                                                |
| 11. Secrets management           | `.env.example` contains local-only values; `.env` is ignored. No production secret manager exists                                    |
| 12. Logging / sensitive exposure | No request body logging identified. JSON allowlisted application logs and request IDs added; central retention/access not configured |
| 13. Grade approval / audit       | No grade or audit entity exists                                                                                                      |
| 14. Dependency vulnerabilities   | `npm audit`: zero findings; GitHub advisory query: no known issues for listed Python/Actions versions at scan time                   |
| 15. Container security           | Non-root users and loopback port bindings added. Production image hardening/scanning remains                                         |
| 16. Backup / recovery            | Not defined or tested                                                                                                                |
| 17. Retention / deletion         | Not defined or implemented                                                                                                           |
| 18. Privacy / consent            | No student data/recording feature yet; policies are prerequisites                                                                    |
| 19. Load / concurrency           | No workload model or load test                                                                                                       |
| 20. Failure recovery             | Basic health/readiness and local DB dependency ordering exist; no production SLO, retry, queue, failover, or DR tests                |

## OWASP / NIST mapping

### OWASP ASVS 5.0.0

Use ASVS as a verification checklist for the future identity, access-control,
validation, file, logging, API, and configuration controls. Relevant themes
include authentication, session management, access control, input validation,
cryptography, error handling/logging, data protection, communication security,
and secure configuration. Select the required verification level with
institutional security owners; this repository has not been assessed as
conformant to any level.

### OWASP Top 10 for LLM Applications 2026

No LLM application exists yet. Before the document/RAG/interview/evaluation
phases, explicitly test:

- Prompt Injection: uploaded/retrieved instructions cannot change policy or
  tool permissions.
- Sensitive Information Disclosure: no cross-user/tenant evidence or provider
  secrets reach prompts or output.
- Improper Output Handling: model output is schema-validated and never executed
  or directly used as authorization/grade state.
- Vector and Embedding Weaknesses: retrieval filters tenant, assignment,
  student, and source policy before similarity ranking.
- Unbounded Consumption: enforce rate, token, duration, upload, retry, and cost
  limits.

### NIST AI RMF and Generative AI Profile

Apply **Govern** to ownership, provider contracts, data use, human oversight,
and incident responsibility; **Map** to intended users, academic impact,
limitations, and data contexts; **Measure** to accuracy, evidence support,
prompt-injection resilience, bias/impact, latency, and cost; and **Manage** to
human review, monitoring, rollback, incident response, and risk acceptance.
The framework is a risk-management guide, not a certification.

## Remediation and release gates

1. Approve the proposed security/database architecture and unresolved policy
   decisions.
2. Implement authentication, permission-based scoped RBAC, tenant derivation,
   RLS, and immutable security audit.
3. Add negative authorization tests before introducing academic records.
4. Add privacy/retention/consent decisions before accepting student uploads,
   transcripts, or audio.
5. Add malware-safe document handling and authorized retrieval tests before
   enabling document intelligence.
6. Add signed, short-lived, interview-scoped LiveKit access and simulated
   state-machine tests before realtime sessions.
7. Preserve AI recommendations separately from faculty changes and gate
   release behind explicit authorized human approval.
8. Complete production deployment, observability, load, backup/restore, and
   incident-response exercises before a production launch.

## Manual testing still required

- OIDC/provider configuration, account linking, MFA, token replay/rotation,
  logout, and disabled-user behavior against real institutional IdPs.
- Cross-institution, cross-department, cross-assignment, and cross-student
  authorization matrix using PostgreSQL RLS and pooled connections.
- Privilege escalation and delegated role-grant attempts, including support
  staff access to academic data.
- Fuzzed file/MIME/archive inputs, decompression limits, malware scanner
  failure, object URL expiry, and deletion/restore behavior.
- Prompt-injection, retrieval leakage, false citation, output-schema, and
  model/provider failure tests with representative institution data.
- LiveKit room-token scope, expiration/replay, unauthorized join, reconnect,
  observer read-only behavior, and network impairment.
- Load/concurrency, rate-limit bypass, cost exhaustion, queue retry/idempotency,
  and graceful provider outage.
- Backup restore, point-in-time recovery, erasure/retention, consent,
  regulatory review, and incident-response tabletop.
- Independent penetration test and ASVS verification at the approved level.

## References

- [OWASP Application Security Verification Standard](https://owasp.org/www-project-application-security-verification-standard/) (ASVS 5.0.0)
- [OWASP Top 10 for LLM Applications 2026](https://genai.owasp.org/top-10-for-llm-applications-2026/)
- [NIST AI RMF Core](https://airc.nist.gov/airmf-resources/airmf/5-sec-core/)
- [NIST AI 600-1: Generative Artificial Intelligence Profile](https://nvlpubs.nist.gov/nistpubs/ai/NIST.AI.600-1.pdf)
