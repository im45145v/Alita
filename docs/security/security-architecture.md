# ALITA security architecture

> **Status: proposed control design, pending security and product approval.**
> Phase 0 has no authentication, academic records, uploads, AI, or LiveKit
> sessions. Do not treat this target design as implemented security.

## Security objectives

1. Keep institution and student data isolated at API, database, vector, object,
   job, and realtime boundaries.
2. Authenticate users and services using verifiable identities and short-lived
   credentials.
3. Authorize each action using permissions plus scope and resource policy;
   never authorize by role-name comparison alone.
4. Preserve source, rubric, interview, recommendation, and human-decision
   provenance.
5. Make AI an untrusted recommender; faculty alone approve and release marks.
6. Collect and retain the minimum personal, academic, transcript, and audio
   data required by an approved policy.
7. Record security-sensitive changes without logging secrets or source content.

## Identity and sessions

### Human identity

- Support institution OIDC through Authorization Code + PKCE and a local
  credential path only if approved.
- Validate issuer, audience, signature, nonce, state, expiry, redirect URI,
  and allowed algorithms. Resolve external identities using `(issuer,
subject)`, never email alone.
- Require verified invitation/membership for institution data. Disable access
  promptly when a user, identity, membership, or session is suspended.
- Hash local passwords with Argon2id using a maintained implementation and
  current work-factor guidance; use generic login/reset responses, rate limits,
  and credential-stuffing controls.
- Require MFA according to approved risk policy for privileged roles and
  administrative operations; exact requirement remains unresolved.

### Institution sign-in with OpenID Connect (built)

- Authorization Code flow with PKCE (S256), a 256-bit `state`, a nonce, and
  exact `redirect_uri`. Alita is a confidential client; the client secret is
  read from an environment variable named per provider and never stored in
  the database.
- `state` is bound to the browser that started the sign-in by an HttpOnly,
  SameSite=Lax cookie scoped to `/api/v1/auth/oidc` (only hashes of both are
  stored). A callback link opened in another browser is refused, which stops
  login CSRF. Each attempt lasts 10 minutes and is single use.
- Discovery `issuer` must equal the configured issuer. Every provider URL
  must be HTTPS (plain HTTP only with `OIDC_ALLOW_HTTP` outside production,
  for a local test provider).
- ID token: RSA signature (RS256/384/512) checked against the provider's
  JWKS (keys under 2048 bits ignored; one refetch on an unknown `kid` for key
  rotation; `none`, HMAC and other algorithms refused), then `iss`, `aud`
  (and `azp` when there are several audiences), `exp`, `iat` (2 minutes'
  skew) and `nonce`. Implemented with the standard library (modular
  exponentiation and a byte-for-byte comparison of the full PKCS #1 v1.5
  encoding), checked against OpenSSL signatures.
- Accounts are never created by sign-in. The first sign-in links
  `(provider, subject)` to an existing user only when the email is verified
  (`email_verified`, or `trust_email` for a single-organisation issuer), its
  domain is one of the provider's domains, and the user has an active
  membership at the provider's institution. Later sign-ins follow the
  subject, not the email. The session is always for the provider's
  institution.
- Linking revokes any unused setup link for that person, and setup links
  can't be issued or used for an account that has signed in with SSO, so an
  admin can't set a password on an account in use.
- Providers are added, enabled and disabled only by the platform operator
  (`python -m alita.sso`), because whoever controls a provider can sign in
  as anyone on that institution's roster. Each email domain maps to one
  provider. Every change and every sign-in, linked or refused, is audited
  with a reason code; tokens and secrets are never logged.
- Not yet: SAML, MFA, requiring SSO instead of passwords for an
  institution, checking Google's `hd` claim, back-channel logout, and an
  admin screen for providers with domain verification.

### Roster import and account setup links (built)

- Only `members.manage` (institution admin) can import. Import grants
  `student` or `faculty` only; admin roles are never granted in bulk.
- Rows are planned before anything is written, and the import is all or
  nothing. Course and section codes resolve only inside the admin's own
  institution.
- An email that already has an account outside the institution is refused,
  so one tenant can't attach or take over another tenant's user. This tells
  that admin the email exists elsewhere; accepted until SSO replaces
  email-keyed accounts.
- New accounts have no password. Each gets a 256-bit one-time setup token;
  only its SHA-256 is stored, it expires after `SETUP_LINK_TTL_HOURS`
  (default 7 days), it is single use, and using or reissuing one revokes the
  others. The token sits in the URL fragment so it never reaches server logs
  or a Referer header. Audit entries record that a link was issued or used,
  never the token.
- A setup link is never issued for an account that already has a password,
  so an admin can't use one to take over an account in use.
- Failed setup-link attempts are counted per client address (limit 50 in 15
  minutes, generous for shared hostel networks).

### Token proposal

Proposed browser/API model: short-lived signed access token (or server session)
and opaque rotating refresh token stored only in a `Secure`, `HttpOnly`,
`SameSite` cookie. Keep access credentials in memory, never local storage.
Store only a hash of refresh tokens server-side; rotate on use, revoke the token
family on reuse, and revoke sessions on logout, password change, identity
disablement, or administrator action. Protect cookie-authenticated refresh and
logout with CSRF/origin checks. Key storage, token duration, audience, refresh
family rules, and browser deployment topology require approval.

## Permission-based RBAC and delegation

Represent permissions independently of roles. A permission identifies a
resource/action pair (for example, `submission.read`, `assignment.manage`,
`grade.approve`). Roles are bundles; user-role assignments bind a role to
platform, institution, department, or assignment scope. Individual-resource
grants are narrow, read-only by default, expiring, and auditable.

- Deny by default and check permission on every protected endpoint and every
  object retrieval.
- Validate that the requested resource institution matches the caller's
  active membership and applicable role/grant scope.
- Prevent self-elevation and privilege escalation: grantor must hold an
  explicit delegation permission at equal or broader scope, and cannot grant
  permissions beyond that delegation ceiling.
- Do not infer academic-data access from Platform Support or operational
  access. Support diagnostics must be redacted. Any exceptional access is
  time-bound, approved, scoped, and audited.
- Students access only their own submissions/interviews/results after release.
- External examiners are constrained to assigned assessment resources and
  policy windows.
- Observer access is a separate read-only capability for one approved live
  session/resource, with expiry and revocation; it is not a universal role.
- High-risk operations (role grants, membership changes, grade approval,
  grade release) require explicit server-side policy and audit.

The named role set is a starting role catalog, not authorization logic:
Super Admin, Platform Support, Institution Admin, Department Admin /
Coordinator, Faculty / Examiner, External Examiner / Reviewer, Internal
Moderator, and Student. Exact permission bundles and who may grant them are
unresolved.

## Tenant isolation

Proposed shared PostgreSQL design:

1. API resolves tenant membership server-side using the authenticated subject
   and requested target resource. Request-body tenant IDs are selectors only,
   not proof.
2. Begin a DB transaction and set transaction-local tenant context from that
   server decision.
3. Apply PostgreSQL RLS to tenant-owned tables, with a non-owner application
   role that lacks `BYPASSRLS`; use `FORCE ROW LEVEL SECURITY` where
   appropriate.
4. Add institution-aware unique keys and composite foreign keys to prevent
   cross-tenant parent/child references. **Built (migration 0006):** every
   reference between tenant-owned tables listed in
   `alita.models.TENANT_REFERENCES` has a composite key
   `(institution_id, <ref>_id) -> parent (institution_id, id)`. A test fails
   if a new reference is added without one, and the API test suite runs with
   foreign keys enforced. References to `users` stay single-column because
   users are global; membership checks cover them.
5. Set tenant context on every DB path, including background jobs and
   websocket/voice event processing. Fail closed if context is missing.
6. Keep per-operation RBAC/object-level checks; RLS is defense in depth, not a
   replacement.
7. Test cross-tenant read/write denial, missing context, transaction rollback,
   connection pool reuse, admin/service paths, and migrations with the same
   application DB identity used in production.

Dedicated database-per-institution may be appropriate for contractual
isolation or residency needs; that decision requires workload and cost
analysis.

## Upload, parsing, and retrieval boundaries

- Upload only to private quarantine using short-lived, object-specific URLs.
- Enforce maximum byte size, file-count, MIME/signature allowlist, archive
  entry count, nesting, compression ratio, expanded bytes, and processing
  time. Do not trust filename extensions or client MIME.
- Scan for malware before parsing; store scan verdict and scanner version.
- Parse documents in a constrained worker with CPU/memory/time limits,
  read-only filesystem where feasible, no shell execution, and restricted
  network egress.
- Treat all extracted text and metadata as untrusted. HTML-escape on display;
  never execute code, macros, or embedded links.
- Retrieval must filter institution, assignment, submission owner, policy,
  source approval, and lifecycle before vector ranking. Similarity is not
  authorization. Return source references and ensure every citation is
  accessible to the current principal.
- Separate explicit source claims from model interpretations and unknown
  claims. Keep prompt/system instructions out of document content; do not let
  retrieved text alter tools or policy.

## AI and evaluation controls

Use provider adapters and allowlisted model operations. Minimize data sent to
providers and document provider retention/training settings. Apply structured
Pydantic outputs, deterministic validation, strict criterion IDs and score
bounds, evidence references, cost/token/time budgets, and safe failure states.
Never pass model output directly to SQL, shell, authorization, workflow state,
or official grade release.

Interview orchestration owns state transitions, allowed topics, duration,
question repetition, criterion coverage, reconnects, and event persistence.
An LLM may propose bounded follow-ups but cannot bypass those constraints.
Evaluation runs only after interview completion. Preserve original AI
recommendations; record every human modification; require a separately
authorized human approval and release action.

## Service, storage, and network security

- TLS at ingress and service-to-service boundaries where traffic leaves a
  trusted local network.
- Private database, object-store, queue, and worker management endpoints.
- Managed secret storage/workload identity in production; no secrets in Vite
  variables, images, logs, source control, or shared Compose defaults.
- Separate API, migration, document-worker, voice-worker, and support
  identities with least privilege.
- Non-root containers, minimal images, pinned/reviewed dependencies and
  actions, read-only filesystems where practical, dropped capabilities, and
  regular base-image rebuilds.
- Restrict CORS to known origins; use CSP, secure headers, CSRF defenses where
  cookies are used, and request-size limits.
- Rate limit authentication, search, uploads, interview token issuance, and
  AI-consuming operations. Apply institution/user quotas to prevent cost
  abuse.

## Audit, logging, monitoring, and privacy

Security audit records are append-only to application identities and include
actor, institution, permission/scope, target, action, result, timestamp,
request ID, and redacted before/after fields. Never include password, token,
API key, document body, transcript body, or raw provider payload.

Structured operational logs use a server-generated correlation ID and
allowlisted fields. Metrics should cover auth failures, privilege changes,
tenant denials, DB pool/RLS errors, upload and malware outcomes, retrieval
filters, provider errors/cost/latency, LiveKit room joins/disconnects, and
grade approval/release. Alert on unusual privileged activity and repeated
denials without logging sensitive payloads.

Data minimization, consent for audio/transcription, retention/deletion, legal
hold, access/export, residency, and breach notification must be defined with
institutional and legal stakeholders before real student data is processed.

## Unresolved security decisions

IdP/broker and provisioning, local login, MFA, password rules, exact token
transport/lifetimes/keys, permission catalog/delegation, support break-glass,
RLS vs dedicated databases, privileged DB access, data residency, encryption
key ownership, audio/transcript consent and retention, malware/OCR/AI provider
policies, log retention/access, incident response, and student deletion policy
need approval. See `docs/security/security-audit.md` for current implementation
gaps.
