# ALITA database design

> **Status: proposal, not an approved schema.** Phase 0 currently has no
> academic, identity, document, interview, or grade tables. The ERDs below are
> a target logical model to review before Phase 1 migrations are written.

## Database technology and boundaries

Use PostgreSQL as the transactional system of record and pgvector for
authorized semantic retrieval. Use Alembic for reviewed schema migrations.
Store source-file bytes in private S3-compatible object storage; PostgreSQL
stores immutable object/version metadata, access scope, scan state, and
provenance rather than file bodies.

The database must not be accessed from the frontend. The API uses a dedicated,
least-privilege application role. Migration and backup roles are distinct from
the application role. RLS policies are a second authorization boundary, not a
replacement for server-side permission checks.

## Identity, institutional membership, and authorization entities

```mermaid
erDiagram
  USERS ||--o{ EXTERNAL_IDENTITIES : links
  USERS ||--o{ INSTITUTION_MEMBERSHIPS : joins
  INSTITUTIONS ||--o{ INSTITUTION_MEMBERSHIPS : contains
  INSTITUTIONS ||--o{ DEPARTMENTS : contains
  USERS ||--o{ USER_ROLE_ASSIGNMENTS : receives
  ROLES ||--o{ USER_ROLE_ASSIGNMENTS : assigned
  ROLES ||--o{ ROLE_PERMISSIONS : maps
  PERMISSIONS ||--o{ ROLE_PERMISSIONS : grants
  INSTITUTIONS o|--o{ ROLES : configures
  USERS ||--o{ RESOURCE_ACCESS_GRANTS : receives
  USERS ||--o{ AUDIT_LOGS : acts
  INSTITUTIONS o|--o{ AUDIT_LOGS : scopes
  USERS ||--o{ REFRESH_SESSIONS : authenticates

  USERS {
    uuid id PK
    string email
    string display_name
    string status
    datetime created_at
  }
  EXTERNAL_IDENTITIES {
    uuid id PK
    uuid user_id FK
    string issuer
    string subject
    datetime linked_at
  }
  INSTITUTIONS {
    uuid id PK
    string name
    string status
    jsonb configuration
  }
  INSTITUTION_MEMBERSHIPS {
    uuid id PK
    uuid institution_id FK
    uuid user_id FK
    string status
    datetime joined_at
  }
  DEPARTMENTS {
    uuid id PK
    uuid institution_id FK
    uuid parent_unit_id
    string name
    string code
  }
  ROLES {
    uuid id PK
    uuid institution_id FK
    string code
    string display_name
    string status
  }
  PERMISSIONS {
    uuid id PK
    string code
    string resource_type
    string action
  }
  ROLE_PERMISSIONS {
    uuid role_id FK
    uuid permission_id FK
  }
  USER_ROLE_ASSIGNMENTS {
    uuid id PK
    uuid user_id FK
    uuid role_id FK
    uuid institution_id FK
    string scope_type
    uuid scope_id
    uuid granted_by FK
    datetime expires_at
  }
  RESOURCE_ACCESS_GRANTS {
    uuid id PK
    uuid user_id FK
    uuid institution_id FK
    string resource_type
    uuid resource_id
    string permission_code
    uuid granted_by FK
    datetime expires_at
  }
  REFRESH_SESSIONS {
    uuid id PK
    uuid user_id FK
    string token_hash
    datetime expires_at
    datetime revoked_at
    uuid replaced_by FK
  }
  AUDIT_LOGS {
    uuid id PK
    uuid institution_id FK
    uuid actor_id FK
    string action
    string target_type
    uuid target_id
    string outcome
    string request_id
    jsonb redacted_changes
    datetime occurred_at
  }
```

### Identity and scope invariants

- `users` represents a person/platform identity. A user can have multiple
  institution memberships and multiple scoped role assignments.
- `external_identities` is unique by `(issuer, subject)`. Email is not a
  stable external identity key and must not silently merge accounts.
- Roles are labels and permission bundles, not authorization checks. Every
  operation evaluates permission code, subject, active membership, scope,
  resource institution, and object-level ownership/assignment.
- Platform roles may have a null institution scope. Every institution,
  department, and assignment grant must bind to an institution and be
  constrained to that tenant. A grantor cannot grant a scope or permission
  they do not hold.
- Resource grants are explicit, narrow, expiring capabilities. Optional
  observer access is a read-only resource grant, not a core role.
- External examiner grants should be assignment-bound and time-bounded.
  Students should not receive access to other students' submissions or
  interview evidence.
- The polymorphic `scope_type/scope_id` fields shown for illustration need an
  approved integrity strategy: concrete nullable FKs with constraints, a
  normalized scope registry, or separate typed grant tables. Do not rely on
  unvalidated client-supplied UUIDs.
- `refresh_sessions` stores a one-way hash of an opaque rotating refresh token,
  never the raw token. Access tokens are short-lived and not persisted by
  default.
- `audit_logs` is append-only to normal application roles. Changes to
  memberships, role assignments, resource grants, auth sessions, tenant
  settings, submissions, interview transitions, and grade decisions are
  audited with redacted metadata.

## Configurable academic organization

Institutions differ in whether they have campuses, schools/faculties,
departments, programmes, courses, batches, terms, and groups. Do not enforce
one universal hierarchy.

Proposed model:

- `organization_unit_types`: institution-configured type code, label,
  allowed-parent type configuration, and whether units of this type may
  contain users/resources.
- `organization_units`: institution-scoped nodes with `type_id`, optional
  `parent_id`, stable code, name, status, and configuration. Composite
  `(institution_id, id)` keys/FKs prevent cross-tenant parent references.
- `departments`: optional typed extension or compatibility view for
  department-specific attributes; a department remains an organization unit.
- `programmes`, `courses`, `academic_batches`, and `academic_terms`: typed
  records linked to organization units where their domain needs enrollment,
  course ownership, or term dates. They need not all be parent/child nodes.
- `programme_courses`, `batch_enrollments`, `course_enrollments`, and
  `department_memberships`: explicit many-to-many relations where applicable.
- `student_profiles` and `faculty_profiles`: institution-scoped extensions of
  a user; a person may have different records in multiple institutions.

An adjacency-list tree is simple to maintain and query for modest hierarchies.
A materialized path can improve descendant queries but complicates moves.
Closure tables improve ancestry queries at the cost of more writes. Select
after expected hierarchy size/query patterns are known. Do not make campuses
or semesters mandatory in schema constraints.

## Academic, submission, document, and interview entities

```mermaid
erDiagram
  INSTITUTIONS ||--o{ ORGANIZATION_UNITS : configures
  ORGANIZATION_UNIT_TYPES ||--o{ ORGANIZATION_UNITS : types
  ORGANIZATION_UNITS o|--o{ ORGANIZATION_UNITS : parent
  USERS ||--o| STUDENT_PROFILES : student
  USERS ||--o| FACULTY_PROFILES : faculty
  ASSIGNMENTS ||--o{ ASSIGNMENT_TARGETS : targets
  USERS o|--o{ ASSIGNMENT_TARGETS : student_target
  ACADEMIC_BATCHES o|--o{ ASSIGNMENT_TARGETS : batch_target
  ASSIGNMENTS ||--o{ RUBRIC_VERSIONS : versions
  RUBRIC_VERSIONS ||--|{ RUBRIC_CRITERIA : contains
  ASSIGNMENTS ||--o{ SUBMISSIONS : receives
  USERS ||--o{ SUBMISSIONS : submits
  SUBMISSIONS ||--|{ SUBMISSION_VERSIONS : versions
  SUBMISSION_VERSIONS ||--o{ DOCUMENTS : contains
  DOCUMENTS ||--o{ DOCUMENT_CHUNKS : extracts
  DOCUMENT_CHUNKS ||--o{ PROJECT_PROFILE_EVIDENCE : supports
  USERS ||--o{ INTERVIEWS : takes
  ASSIGNMENTS ||--o{ INTERVIEWS : schedules
  INTERVIEWS ||--o{ INTERVIEW_EVENTS : records
  INTERVIEWS ||--o{ INTERVIEW_EVIDENCE : captures
  INTERVIEWS ||--o{ EVALUATION_RUNS : informs
  RUBRIC_VERSIONS ||--o{ EVALUATION_RUNS : evaluates
  EVALUATION_RUNS ||--|{ CRITERION_RECOMMENDATIONS : recommends
  CRITERION_RECOMMENDATIONS ||--o{ HUMAN_SCORE_CHANGES : reviewed

  ORGANIZATION_UNIT_TYPES {
    uuid id PK
    uuid institution_id FK
    string code
    jsonb rules
  }
  ORGANIZATION_UNITS {
    uuid id PK
    uuid institution_id FK
    uuid type_id FK
    uuid parent_id FK
    string name
    string status
  }
  STUDENT_PROFILES {
    uuid id PK
    uuid institution_id FK
    uuid user_id FK
    string student_number
  }
  FACULTY_PROFILES {
    uuid id PK
    uuid institution_id FK
    uuid user_id FK
    string staff_number
  }
  ASSIGNMENTS {
    uuid id PK
    uuid institution_id FK
    uuid created_by FK
    string status
    datetime due_at
    jsonb knowledge_policy
  }
  RUBRIC_VERSIONS {
    uuid id PK
    uuid institution_id FK
    uuid assignment_id FK
    int version
    string status
    string content_hash
  }
  RUBRIC_CRITERIA {
    uuid id PK
    uuid rubric_version_id FK
    decimal weight
    decimal max_marks
    jsonb descriptors
  }
  SUBMISSIONS {
    uuid id PK
    uuid institution_id FK
    uuid assignment_id FK
    uuid student_id FK
    string status
  }
  SUBMISSION_VERSIONS {
    uuid id PK
    uuid submission_id FK
    int version
    string status
    datetime finalized_at
  }
  DOCUMENTS {
    uuid id PK
    uuid institution_id FK
    uuid submission_version_id FK
    string object_key
    string scan_status
    string processing_status
  }
  DOCUMENT_CHUNKS {
    uuid id PK
    uuid institution_id FK
    uuid document_id FK
    int ordinal
    jsonb provenance
    vector embedding
  }
  PROJECT_PROFILE_EVIDENCE {
    uuid id PK
    uuid institution_id FK
    uuid document_chunk_id FK
    string claim_type
    string claim_text
  }
  INTERVIEWS {
    uuid id PK
    uuid institution_id FK
    uuid assignment_id FK
    uuid student_id FK
    uuid rubric_version_id FK
    string state
  }
  INTERVIEW_EVENTS {
    uuid id PK
    uuid interview_id FK
    int sequence
    string event_type
    jsonb payload
  }
  INTERVIEW_EVIDENCE {
    uuid id PK
    uuid interview_id FK
    uuid criterion_id FK
    string source_reference
  }
  EVALUATION_RUNS {
    uuid id PK
    uuid institution_id FK
    uuid interview_id FK
    uuid rubric_version_id FK
    string status
  }
  CRITERION_RECOMMENDATIONS {
    uuid id PK
    uuid evaluation_run_id FK
    uuid criterion_id FK
    decimal recommended_marks
    jsonb evidence_refs
  }
  HUMAN_SCORE_CHANGES {
    uuid id PK
    uuid recommendation_id FK
    uuid reviewer_id FK
    decimal previous_marks
    decimal new_marks
    string reason
  }
```

All tenant-owned records in the logical model carry `institution_id`, even
when it can be derived through a parent. Composite tenant-aware FKs and
uniqueness constraints prevent a child from pointing at another institution's
parent. Tenant IDs are set from authenticated server context, not accepted as
authorization evidence from request bodies.

### Versioning and provenance

- `rubric_versions` and their criteria are immutable once referenced by an
  assignment run, blueprint, interview, or evaluation. A changed rubric makes
  a new version.
- `submission_versions` are immutable after finalization. Replacement before
  deadline creates a new version according to assignment settings.
- `documents` identify an exact object version, checksum, scan status,
  extraction/model pipeline versions, and retention state.
- `document_chunks` preserve page, heading, paragraph/table, section, source
  version, and offsets. Embeddings are derived and can be regenerated.
- Project profiles distinguish explicit source claims from model
  interpretations and unsupported/unknown claims; every field links to source
  references.
- `interview_events` are append-only and sequence-checked. Interview current
  state is a projection; event history is the audit source.
- AI recommendations are immutable per evaluation run. Human changes are
  separate records with actor, reason, timestamp, and original value.

## Assurance of learning (built)

- `learning_goals`: institution-scoped programme goals (`code` unique per
  institution, `title`, `description`, `active`). Goals are retired, not
  deleted, so past mappings keep their meaning.
- `criterion_learning_goals`: maps one `rubric_criteria` row to one goal, with
  composite tenant keys to both (listed in `TENANT_REFERENCES`). It is
  reporting metadata kept outside the rubric: mapping or unmapping never
  edits a criterion row, so a published version and its `content_hash` stay
  exactly as they were, and results already released can be reported against
  goals mapped later. When faculty save a new rubric version, mappings are
  copied to criteria whose key and name are unchanged; a renamed criterion
  starts unmapped.
- The report reads only `results` (a row exists only after release), never AI
  recommendations or unreleased decisions. Each result breakdown line now
  carries `criterion_id`; older lines are matched by criterion name within the
  result's rubric version. Thresholds live in
  `institutions.configuration.aol` (`meets_at`, `exceeds_at`; defaults 60 and
  80).

## Viva accommodations (built)

- `viva_accommodations` (migration `0013_viva_accommodations`): one row per
  student per course (unique on `(course_id, student_id)`), set by course
  faculty or an institution admin. `time_multiplier` (1.0, 1.25, 1.5 or 2.0
  of the answer cap), `typed_allowed`, `staff_note` (staff only, never sent
  to the student or written to the audit log), `updated_by`, timestamps.
  `course_id` has a composite tenant key to `organization_units` (listed in
  `TENANT_REFERENCES`); the table is in `rls.TENANT_TABLES` with a
  `tenant_isolation` policy. These are settings, not evidence: `alita_app`
  may update and delete rows, every change is an `accommodation.set` or
  `accommodation.removed` audit event, and each viva answer copies the
  accommodation that applied into its append-only turn meta
  (`media.accommodation`).

## Tenant isolation and RLS

Proposed shared-database controls:

1. Resolve the institution from verified membership and the target resource.
2. Begin a transaction and set a transaction-local tenant context, e.g. a
   server-derived `app.institution_id`; do not use a session-level value that
   can leak across pooled connections.
3. Use RLS policies on tenant-owned tables and `FORCE ROW LEVEL SECURITY`
   where applicable. Application credentials are not table owners and lack
   `BYPASSRLS`.
4. Ensure insert/update checks bind `institution_id` to the active context.
5. Test missing context as deny, cross-institution reads/writes as zero/error,
   pooled-connection reuse, background workers, migrations, and privileged
   maintenance paths.
6. Keep application authorization checks on every route; RLS is not sufficient
   for role/assignment/student ownership rules.

**Built (migration 0010, opt-in with `DB_RLS=true` and the role
`alita_app`):** see "Row-level security as built" in
`docs/security/security-architecture.md` for the policies, grants and the
pre-authentication trade-offs. A new tenant table must be added to
`alita.rls.TENANT_TABLES`, and its migration must enable row level security,
create the `tenant_isolation` policy and grant `alita_app` what it needs.
The background worker also runs as `alita_app`; it claims and recovers jobs
through two `SECURITY DEFINER` functions on `background_jobs` that return only
a job's id and institution, then scopes itself to that institution.

**Two-step sign-in (migration 0014, built):** three global tables keyed to
the person, not the institution, because an authenticator app belongs to the
person whichever institutions they work in. `user_mfa_factors` (one per user:
TOTP secret, AES-256-GCM encrypted or plain in development, `confirmed_at`, `last_used_step` for replay
refusal, and `pending_secret` with `pending_created_at` while moving to a new
phone: sealed like the secret, never used to sign in, swapped in only once
confirmed within 15 minutes), `user_mfa_recovery_codes` (salted SHA-256, `used_at`) and
`mfa_challenges` (token SHA-256, purpose `code` or `enrol`, attempts,
expiry, `used_at`). All reference `users` with `ON DELETE CASCADE`. They
have no `institution_id`, so no `tenant_isolation`; instead RLS policies show
a row only when `app.user_id` is its owner, and a challenge also by its token
hash (`app.mfa_challenge_hash`). Listed in `alita.rls.USER_RLS_TABLES`.

RLS provides no protection from superuser/migration credentials or unprotected
object URLs. Keep privileged credentials separate; sign object access only
after authorization, with short expiry and exact object/version scope.

## Index, consistency, and retention rules

- Unique constraints should include `institution_id` for tenant-local codes
  and numbers. External issuer/subject identities have a global uniqueness
  rule.
- Index membership lookups by `(user_id, institution_id, status)`, role
  assignments by subject/scope, academic enrollment by course/batch, and
  submissions/interviews by assignment/student/status.
- pgvector indexes must be paired with metadata filters; test recall and
  tenant-filter correctness at realistic institution/assignment sizes.
- Use foreign keys and transactions for rubric version references, assignment
  finalization, audit writes, and grade approval. Use an outbox if audit/event
  delivery crosses a process boundary.
- Retention, erasure, legal hold, transcript policy, and backup expiration
  must be approved per jurisdiction and institutional policy. Recording
  (video) retention is built per institution, see below.
- Built: `background_jobs` (migration `0009_background_jobs`) is the
  PostgreSQL job queue for slow viva processing. It is tenant-scoped
  (`institution_id`), indexed on `(status, run_after)` for claiming with
  `FOR UPDATE SKIP LOCKED`, and is operational state rather than evidence, so
  it is not append-only. Pending answers never touch `interview_turns`; the
  turn is appended once, when processing finishes (ADR 0005). Old rows are
  not purged yet. Under row-level security (migration 0010) the worker
  claims through `alita_claim_job()` and finds abandoned jobs through
  `alita_stale_jobs()`.
- Built: `recording_deletions` (migration `0011_recording_retention`)
  records each viva recording file deleted under an institution's retention
  policy (`python -m alita.retention purge`): `institution_id`,
  `interview_id` (composite tenant key to `interviews`, listed in
  `TENANT_REFERENCES`), `turn_sequence`, `reason` (`retention_policy`),
  `policy_days`, `file_found` (false when the file was already gone) and
  `deleted_at`, unique on `(interview_id, turn_sequence)` so a re-run never
  records an answer twice. `interview_turns` stays append-only and keeps its
  storage key; this table is how the API knows the file is gone. It is
  evidence itself: `alita_append_only` trigger, `tenant_isolation` policy,
  `SELECT, INSERT` for `alita_app`. The policy lives in
  `institutions.configuration.retention.recording_days` (no column). The
  clock starts at `results.released_at`; unreleased submissions keep their
  recordings.

- Built: `calibration_items` and `blind_marks` (migration
  `0012_blind_calibration`). A calibration item puts one submission
  (unique) into its assessment's blind calibration set, with `how`
  (`random` or `picked`) and `added_by`. A blind mark is one faculty
  member's mark on one criterion of an item, with the `evaluation_run_id`
  whose AI recommendation it is compared with; the latest row per item,
  criterion and reviewer counts. Composite tenant keys to `assignments`,
  `submissions`, `calibration_items`, `evaluation_runs` and
  `rubric_criteria` (listed in `TENANT_REFERENCES`). Both tables are
  evidence of how the AI was measured: `alita_append_only` trigger,
  `tenant_isolation` policy, `SELECT, INSERT` for `alita_app`. Nothing that
  builds decisions, results or student views reads them.

## Unresolved database decisions

Approve before Phase 1 schema work: shared DB/RLS vs dedicated tenant database
tiers; institution bootstrap/global user model; role scope FK strategy; unit
tree representation; which academic entities are configurable vs typed;
membership/invitation lifecycle; student identity matching; observer-grant
shape; audit immutability/retention; object metadata/versioning; transcript and
profile retention; pgvector dimensions/index; encryption/key ownership; and
deletion/backup semantics.
