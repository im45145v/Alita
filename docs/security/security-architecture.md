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
- Require MFA for privileged roles. Built for password sign-in (below):
  required for anyone with an institution-wide permission, optional for
  others. Step-up for individual administrative operations is not built.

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
- Not yet: SAML, MFA, checking Google's `hd` claim, back-channel logout,
  and an admin screen for providers with domain verification.

### Institution account only (SSO-only policy, built)

- Stored per institution as `institutions.configuration.sign_in.sso_only`
  (`alita/sign_in_policy.py`). Only the platform operator changes it
  (`python -m alita.sso policy <slug> --sso-only on|off`), for the same
  reason providers are operator-only: whoever controls the policy controls
  access. Admins see it read-only (`GET /admin/sign-in-policy`). The admin
  settings endpoint that shares the column accepts only its own keys.
- Covered: a member of institution I whose email domain belongs to one of
  I's enabled providers, while I has the policy on. A domain maps to one
  provider, so an email is covered by at most one institution.
- Password sign-in never opens a session in I for a covered email. Login
  picks the oldest active membership that is still allowed, so a person who
  also belongs to an institution without the policy can sign in there with
  a password; another institution's policy never changes who may sign in to
  yours. Any future institution switcher must apply the same rule.
- No enumeration and no password oracle: every refused attempt for an email
  in a covered domain gets the same 403 (`code: sso_required`), whether the
  account exists or the password was right. The decision depends only on the
  email's domain plus, for a correct password, the person's other
  memberships. The password is always hashed (a dummy hash for unknown
  emails), and the domain lookup runs for every attempt. Refusals count
  toward the login throttle and are audited in I as
  `auth.password_login_refused` with the provider, never the password or
  whether it was right. The actor is recorded only for members of I.
- Setup links are not issued to covered people (admin reissue returns 409
  with the reason; roster import creates the account without a link and
  says so), and a link issued earlier is refused on use with an explanation
  (`account.setup_refused`).
- Turning the policy on requires an enabled provider, revokes covered
  members' unused setup links in I and ends their sessions in I (sessions
  don't record how they were opened). Each change is audited as
  `sso.policy_changed` with the counts. The same happens when, with the
  policy on, a provider is enabled again or a new provider adds domains, so
  sessions opened with a password during break-glass end when it is over
  (counts in `sso.provider_enabled` and `sso.provider_added`).
- Break-glass: passwords are kept, so the operator can turn the policy off,
  or disable the provider (with no enabled provider nobody is covered), and
  people with a password can sign in again. We chose this over an admin
  exception because admin accounts are the ones an institution most wants
  behind its own sign-in and MFA. Accounts that never set a password still
  need a setup link after the policy is off.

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

### Two-step sign-in (built, migration 0014)

- **Factor.** TOTP (RFC 6238 over RFC 4226), built on the standard library
  (`alita.totp`): 20 random bytes as base32, SHA-1, 6 digits, 30-second
  step. A code is accepted for one step either side of the server clock and
  only if its step is newer than the last step used, recorded with a
  conditional `UPDATE`, so a code can't be replayed even inside its 30
  seconds or by two racing requests. Candidates are compared in constant
  time. RFC 4226 and RFC 6238 test vectors are in the test suite.
- **Who must use it.** Anyone whose active memberships, in any institution,
  carry an institution-wide permission (`TWO_STEP_REQUIRED_PERMISSIONS`:
  `members.read`, `members.manage`, `audit.read`, `analytics.institution`,
  `learning_goals.manage`), checked on permissions, not role names. Such a
  person can't turn it off (they can move it to a new phone). Others may
  opt in and out with a current code.
- **Moving to a new phone.** Starting a move needs a current code from the
  old app or an unused recovery code. The new secret is stored beside the
  confirmed one as `pending_secret` (sealed the same way, same associated
  data) with `pending_created_at`; the old factor and recovery codes stay
  confirmed and required at sign-in throughout, so there is no window in
  which a password alone could set up an app. The pending secret is never
  checked at sign-in. A code from it within 15 minutes swaps it in with one
  conditional `UPDATE` (only if the pending secret is still the one checked),
  records that code's step as the last used one and issues new recovery
  codes; after 15 minutes it is refused and cleared, and the person can
  cancel at any time.
- **Sign-in flow.** A correct password for someone with a confirmed factor,
  or who must have one, opens no session. The server stores a challenge
  (256-bit token, only its SHA-256 kept) and sets it as an `HttpOnly`,
  `SameSite=Strict` cookie on `/api/v1/auth`: purpose `code` (5 minutes) or
  `enrol` (15 minutes, admins without an app). A `code` challenge can only
  be finished by `POST /auth/mfa/verify`; an `enrol` challenge can only
  start and confirm enrolment, and confirming opens the session. Either is
  single use (conditional `UPDATE` on `used_at`), allows 5 tries in all,
  each spent by a conditional `UPDATE` before the code is checked so
  concurrent requests can't share out more,
  and a new password sign-in replaces it. The password step does not count
  as a successful login in the throttle, so wrong codes keep counting
  against the email and address (8 per pair, 20 per account from new
  addresses, per 15 minutes) and a correct password can't reset them. Error
  messages are generic ("That code did not work", "This sign-in step has
  expired"). The second step opens the session in the same institution as the
  password step: the oldest active membership, never in an institution that
  requires its own sign-in for the person's email (SSO only), checked again
  when the step finishes.
- **Recovery codes.** Ten codes of 16 characters from a 31-letter alphabet
  (about 79 bits), shown once, stored as SHA-256 of user id and code,
  compared in constant time, each spent with a conditional `UPDATE`. Making
  a new set (with a current code) replaces the old one.
- **Secret storage.** The secret must be readable to check codes, so it
  can't be hashed. With `MFA_SECRET_KEY` set (base64 of 32 random bytes) it
  is encrypted with AES-256-GCM from the `cryptography` package under a
  random 96-bit nonce, with the factor's user id as associated data, so a
  stored secret can't be read without the key or moved to another account.
  Stored as `v2$` + base64(nonce, ciphertext and tag); the prefix lets the
  format change. An earlier draft's `v1$` format (an HMAC-SHA256 keystream
  written by hand, never released) is no longer read and fails as
  unreadable, logged as `mfa_secret_unreadable`. The API refuses to start
  with a malformed key, or with no key in production; in development
  without a key the secret is stored readable (`plain$`), logged as
  `mfa_secret_key_missing`, and encrypted the next time it is used once a
  key is set. The key lives in the environment, not a KMS, and there is no
  rotation yet. Secrets and codes never reach logs or audit details, and
  responses that carry them are `Cache-Control: no-store`.
- **OIDC.** Institution sign-in never asks for a TOTP code: the provider
  owns factors for its people. A person with both a password and a provider
  link still needs the code for password sign-in.
- **Row-level security.** The three tables are global (keyed to the user,
  as `users` is) and have RLS with owner policies:
  `user_id = alita_current_user()` for every command, plus
  `mfa_challenge_by_hash` (SELECT where `token_hash` equals
  `app.mfa_challenge_hash`). `app.user_id` is bound only after a password,
  a session or a challenge has proven the person, so before that no factor
  is visible, and one person's request can never read or change another
  person's factor even through a query bug. `alita_app` has SELECT, INSERT,
  UPDATE and DELETE on these three tables only.
- **Audit.** `auth.mfa_challenge`, `auth.login` (with `second_step`: totp,
  recovery_code or enrolled), `auth.mfa_verify` and `auth.mfa_enrol`
  failures, `auth.mfa_throttled`, `auth.mfa_enrolment_started`,
  `auth.mfa_enabled`, `auth.mfa_recovery_code_used` (with the number left),
  `auth.mfa_recovery_codes_replaced`, `auth.mfa_replace_started`,
  `auth.mfa_replaced`, `auth.mfa_replace_cancelled`, `auth.mfa_replace`
  failures,
  `auth.mfa_code_check` failures and `auth.mfa_disabled`, in the person's
  sign-in institution.
- **Limits.** First-use enrolment trusts whoever holds the password: if
  someone else knows an admin's password before the admin sets up an app,
  they can enrol theirs first (the admin would then be asked for a code at
  their next sign-in instead of setup, and should report it). Turning it on
  or moving it from a signed-in session does not ask for the password
  again, so a stolen session can enrol an attacker's app on an account that
  had none. Enforced at sign-in: a session opened before the requirement
  applied (or before a person became an admin) lasts until it expires. No
  WebAuthn or passkeys, no "remember this device", no step-up for sensitive
  actions, and no admin or operator reset for someone who loses the phone
  and every recovery code. Expired challenges are deleted per person at
  their next sign-in, not by a sweeper.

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

### Row-level security as built (migration 0010, opt-in)

Items 2, 3, 5 and 7 are built, for the API and the background worker, behind `DB_RLS=true` plus connecting as the
role `alita_app` (README, "Database row-level security"). Without both,
behaviour is unchanged.

- **Policies.** Every table with `institution_id` (`alita.rls.TENANT_TABLES`;
  a test fails if a new one is missing) has row level security enabled and a
  `tenant_isolation` policy for all commands:
  `institution_id = alita_current_institution()`, which reads
  `current_setting('app.institution_id', true)`. Unset means no rows: missing
  context fails closed.
- **Role.** `alita_app` is created without login or password, owns nothing,
  lacks `BYPASSRLS`, has no DDL, and gets explicit grants per table:
  `SELECT, INSERT` only on `audit_logs`, `interview_turns`,
  `score_decisions` and `criterion_recommendations` (matching the
  append-only triggers; later migrations add `recording_deletions`,
  `calibration_items` and `blind_marks` the same way), `SELECT` only on `identity_providers`, no `DELETE`
  on `learning_goals` (retired, never deleted), `background_jobs` (never
  purged by the application) or `users`, no `UPDATE` on
  `criterion_learning_goals` (mappings are added and removed), and on
  `institutions` only `SELECT` plus `UPDATE` of the `configuration` column
  (assurance-of-learning thresholds). Nothing on `alembic_version`. No default privileges, so a new table is unreadable by
  the API until its migration grants it.
- **Not FORCEd.** The owner is the migration and operator identity: data
  checks in migrations (0006), the demo seed and `python -m alita.sso` need
  every institution's rows. The API must never connect as the owner when RLS
  is wanted; the startup check logs `rls_not_enforced` if it does (also for a
  superuser or a `BYPASSRLS` role).
- **Context.** `alita.rls.bind` stores values on the request's SQLAlchemy
  session and an `after_begin` listener applies them with
  `set_config(..., true)` (`SET LOCAL`) at the start of every transaction, so
  a handler that commits and continues keeps its scope and a pooled
  connection never carries it to another request (tested with a one-slot
  pool).
- **Pre-authentication paths.** These need rows before an institution is
  known. Rather than switching RLS off for those tables, narrow extra
  policies (permissive, so each widens only its own case):
  - `auth_sessions`, `account_setup_tokens`, `oidc_login_states`: a row is
    visible only to a transaction that presents its token or state hash
    (`app.session_token_hash`, `app.setup_token_hash`,
    `app.oidc_state_hash`). Once found, the request binds that row's
    institution.
  - `app.user_id`, bound only after a password check, a valid setup link,
    an ID token the provider signed, or a session: that person may read
    their own memberships, provider links and setup links in any
    institution, and revoke their own setup links. Login and `/auth/me`
    need this because one person can belong to several institutions.
  - `identity_providers`: enabled providers are readable by anyone. Discovery
    by email domain and `/oidc/{slug}/start` happen before sign-in, and the
    rows hold no secret (`client_secret_env` only names a variable).
  - `audit_logs`: rows with no institution (failed or throttled logins) may
    be inserted, and are visible to no institution.
  - `institutions` is a global directory: readable by everyone
    (`institution_directory`), but `own_institution_settings` lets an
    `UPDATE` reach only the current institution's row.
  - `users` and `login_attempts` are global and have no RLS.
  - `user_mfa_factors`, `user_mfa_recovery_codes` and `mfa_challenges`
    are global but have RLS keyed to `app.user_id` (two-step sign-in,
    above).
- **Background worker.** `python -m alita.worker` connects as `alita_app`
  with `DB_RLS=true`, like the API, never as the owner. It has no request,
  so it can't know an institution before it has a job. Two
  `SECURITY DEFINER` functions, owned by the table owner and touching only
  `background_jobs`, are its only way across institutions:
  - `alita_claim_job(worker, kinds, at)` takes the oldest due job with
    `FOR UPDATE SKIP LOCKED`, marks it running and returns only its id and
    institution id.
  - `alita_stale_jobs(cutoff)` returns only the id and institution id of
    running jobs whose lock is older than the cutoff.

  Both pin `search_path` to `pg_catalog, pg_temp` and schema-qualify the
  table, `EXECUTE` is revoked from `PUBLIC` and granted to `alita_app`
  only. The worker then calls `alita.rls.scope_to_institution` and does
  everything else under `tenant_isolation`: reads the job and its payload,
  runs the handler (transcription, the turn, the next question, the
  evaluation), records failures and heartbeats, and recovers each stale job
  in its own transaction scoped to that job's institution with a re-check
  under `FOR UPDATE SKIP LOCKED`. A PostgreSQL test runs a queued viva
  answer and another institution's job through the worker as `alita_app`
  and checks that each handler sees only its own institution's rows. The
  worker logs the same `rls_enforced` / `rls_not_enforced` check at start.
  Queueing happens inside the student's upload request, so the job row is
  written under that request's tenant context.

- **Trade-offs and limits.** The tenant setting is set by the API, so RLS
  protects against application bugs (a missing filter, a wrong id), not
  against SQL injection or a compromised API process that could set
  `app.institution_id` itself. An unfiltered query on `users` still sees
  every account. Expired OIDC attempts are now cleaned up per institution.
  The roster preview's "account not set up yet" note can't see a provider
  link made at another institution. Any SQL running as `alita_app` can call
  the two worker functions: it could claim jobs out of turn (delaying or
  failing a student's answer) or learn which institutions have queued or
  stale jobs, but it gets no payload and no other table. A separate worker
  role would narrow this further; it is not built.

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

### Recording retention and deletion (built)

Viva recordings (video of a face and voice) are the most sensitive data
Alita holds. `alita.retention` deletes them on a per-institution schedule:

- **Policy.** `institutions.configuration.retention.recording_days`, set by an
  institution admin (`PUT /api/v1/admin/retention`, needs `members.manage`;
  `GET` needs `audit.read`; both audited as `retention.policy_changed` with
  the old and new value). Default and any invalid stored value mean keep;
  the minimum is 30 days, the maximum 3650. Under row-level security the
  write goes through the existing `own_institution_settings` policy.
- **What is deleted.** Only the recording files of student answers, measured
  from `results.released_at`. A submission without a released result keeps
  its recordings however old they are (Alita has no dispute or appeal state
  yet; one must also block deletion when it is added). Transcripts, analysis,
  AI recommendations, faculty decisions, results and the audit trail stay.
- **Evidence stays append-only.** The purge only reads `interview_turns`
  (which keeps the storage key) and writes one row per deleted file to the
  new append-only table `recording_deletions` (`alita_append_only` trigger,
  `SELECT, INSERT` for `alita_app`, unique per answer). Each real run is
  audited per institution as `recording.retention_purge` with counts and no
  actor. Tests capture every SQL statement the purge sends and assert none
  updates or deletes an evidence table.
- **Tenancy.** `python -m alita.retention purge` lists institutions from the
  global `institutions` directory (already readable by `alita_app` through
  `institution_directory`; it reads ids, slugs and settings only), then opens
  a session per institution and calls `rls.scope_to_institution` before it
  touches any row. Every query also filters by `institution_id`. A storage
  key outside the institution's own folder is never deleted.
- **Safety.** The deletion row is inserted (and its uniqueness checked) before
  the file is removed and committed per answer, so a crash leaves at worst a
  file that the next run records as already missing. `--dry-run` writes
  nothing. The playback endpoint returns 410 for a deleted recording, and
  only after the usual owner-or-course-faculty check, so another institution
  still gets 404 and learns nothing.
- **Notice at consent.** The interview payload carries `recording_notice`
  (what is recorded, who can watch it, and how long it is kept), built on the
  server from the session's institution policy (`retention.consent_notice`),
  never from the client. The device check must send back the notice id it
  showed (`keep` or `days:N`; 422 if missing); if the policy changed
  meanwhile it is refused with 409 and nothing is stored. The first consent stores the notice
  (`interviews.media.agreed_notice`: id, days, sentence shown) and later
  checks never replace it; each consenting device check's audit row
  (`interview.device_check`) also carries the notice id.
- **The purge honours the notice.** A recording is due at the shorter of the
  current policy and the period in the notice the student agreed to
  (`retention.effective_days`; `keep` sets no limit). A policy that later
  grew or was removed never keeps a recording longer than the student was
  told; vivas from before notices were stored follow the current policy.
  A stored notice whose id and days disagree, or whose days are outside 30
  to 3650, is ignored, so it can never delete sooner, and the 30-day floor
  and the released-result rule still hold. The deletion row's `policy_days`
  is the period that applied; the dry run, the admin preview and each run's
  audit count `held_to_notice`. Institutions without a policy are still
  scanned (and audited) when a stored notice sets a period.
- **Not covered yet.** No built-in scheduler (operators run the command
  from cron), no erasure request or legal hold, no retention for uploaded
  documents, examiner voice cache, logs or backups, and deleted files on
  local disk are unlinked, not securely overwritten.

## Unresolved security decisions

IdP/broker and provisioning, local login, MFA beyond TOTP for password sign-in, password rules, exact token
transport/lifetimes/keys, permission catalog/delegation, support break-glass,
RLS vs dedicated databases, privileged DB access, data residency, encryption
key ownership, audio/transcript consent, transcript and document retention
(recording retention is built, see above), malware/OCR/AI provider
policies, log retention/access, incident response, and student deletion policy
need approval. See `docs/security/security-audit.md` for current implementation
gaps.

## Blind calibration marks

Blind marks (`blind_marks`, migration `0012_blind_calibration`) exist only to
measure the AI. They are append-only, tenant-scoped with composite keys and
row-level security, and no code that builds decisions, results, release or
any student response reads them. The blind marking endpoint is built from an
allow-list of fields (rubric, submission text, student note, viva transcript,
the caller's own marks); a test walks its response and fails on any AI,
decision or other-marker key, on the AI's rationale text, on another faculty
member's mark and on the student's name. Faculty who recorded decisions on a
submission, or opened its review page as course faculty while it was in a
calibration set (written once to the audit log as `calibration.ai_marks_seen`),
get 409 when they try to mark it blind. Screens that would otherwise show
the AI's marks to someone who can still mark an item blind hold them back:
the review queue and assessment roster send no AI total for it, and the blind
agreement figures and blind CSV (AI marks beside colleagues' blind marks) and
the AI-derived cohort analytics (average AI mark, per-criterion AI averages
and the AI score distribution, on the assessment's Analytics tab and the admin
overview) are withheld until the caller's own blind marks are in for that
assessment, whatever their role (an item counts only once every criterion
the AI marked in its latest run has their blind mark, so a partial mark is
not made final); seeing them then records
`calibration.ai_marks_seen`, making those marks final. Faculty decision
figures (override rate, released results) and integrity counts stay. The
limits: a review-page view from before the submission joined the set is not
known, and the main agreement report's figures (AI minus faculty
differences on decided work) are not withheld. Calibration and blind-mark actions are
audited (`calibration.items_added`, `calibration.blind_marked`,
`analytics.blind_agreement_exported`, the last two without the marks).

The gap-by-group view in the agreement report groups decisions only by data
Alita already holds and that is not a protected characteristic (section,
viva answer mode, viva accommodation). A group with fewer than 5 students
shows no figures, and further groups are hidden until the hidden ones hold at
least 5 distinct students, so a hidden group cannot be recovered by
subtracting the shown ones from the total; the suppression holds within one
view only. It reads no blind marks, so it reveals nothing the
blind section withholds. Its CSV has one row per group, no student names or
ids, defused cells, and is audited as `analytics.gap_by_group_exported`.
