"""PostgreSQL row-level security and the least-privilege role alita_app

Enables row level security on every table with an institution_id column and
adds a tenant_isolation policy that matches rows to the transaction setting
app.institution_id (set by the API with SET LOCAL semantics, see alita.rls).
A few narrow extra policies keep the pre-authentication paths working; each
is described where it is created.

Nothing changes for existing deployments: the table owner (the role that
runs migrations) bypasses these policies because they are ENABLEd, not
FORCEd. They apply only when the API connects as alita_app, a role that owns
nothing and lacks BYPASSRLS. This migration creates alita_app (NOLOGIN, no
password) when the migrating role may create roles, and grants it only
data access: no DDL, and INSERT/SELECT only on the append-only evidence
tables. The operator gives it a password and sets DB_RLS=true (README).

Why not FORCE: the owner is the migration and operator identity. Data checks
in migrations (0006), the demo seed and python -m alita.sso must see every
institution's rows. The API never connects as the owner when RLS is wanted.

The background worker (python -m alita.worker) also connects as alita_app.
Two SECURITY DEFINER functions, owned by the table owner, are its only way
past tenant_isolation, and only on background_jobs: alita_claim_job() takes
the oldest due job (FOR UPDATE SKIP LOCKED), marks it running and returns
just its id and institution; alita_stale_jobs() lists the id and institution
of running jobs whose lock is older than a cutoff. The worker then binds the
job's institution and does everything else, including reading the payload
and recovering a stale job, under tenant_isolation. EXECUTE is revoked from
PUBLIC and granted to alita_app only.

Downgrade removes the policies, functions and grants. It does not drop the
role, which belongs to the whole PostgreSQL cluster and may have grants in
other databases.

Revision ID: 0010_row_level_security
Revises: 0009_background_jobs
Create Date: 2026-12-13 14:00:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0010_row_level_security"
down_revision: str | None = "0009_background_jobs"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ROLE = "alita_app"

# Frozen copy of alita.rls.TENANT_TABLES at this revision.
TENANT_TABLES: tuple[str, ...] = (
    "account_setup_tokens",
    "assignments",
    "audit_logs",
    "auth_sessions",
    "background_jobs",
    "criterion_learning_goals",
    "criterion_recommendations",
    "document_chunks",
    "documents",
    "evaluation_runs",
    "external_identities",
    "identity_providers",
    "institution_memberships",
    "interview_turns",
    "interviews",
    "learning_goals",
    "oidc_login_states",
    "organization_units",
    "results",
    "rubric_criteria",
    "rubric_versions",
    "score_decisions",
    "submission_versions",
    "submissions",
    "unit_memberships",
)

# Least privilege for alita_app, table by table. Everything not listed here
# (alembic_version) gets nothing.
FULL = "SELECT, INSERT, UPDATE, DELETE"
APPEND_ONLY = "SELECT, INSERT"  # matches the alita_append_only triggers
GRANTS: dict[str, str] = {
    **{table: FULL for table in TENANT_TABLES},
    "audit_logs": APPEND_ONLY,
    "criterion_recommendations": APPEND_ONLY,
    "interview_turns": APPEND_ONLY,
    "score_decisions": APPEND_ONLY,
    # Added and changed by the operator with python -m alita.sso (owner
    # credentials); the API only reads them.
    "identity_providers": "SELECT",
    # Learning goals are retired (active = false), never deleted.
    "learning_goals": "SELECT, INSERT, UPDATE",
    # A criterion's goal mapping is replaced by adding and removing rows.
    "criterion_learning_goals": "SELECT, INSERT, DELETE",
    # The API queues jobs and the worker moves them through their states;
    # job rows are never deleted by the application.
    "background_jobs": "SELECT, INSERT, UPDATE",
    # Global tables without RLS.
    # Read by everyone (sign-in lists institutions); an admin may change only
    # their own institution's settings (assurance-of-learning thresholds),
    # enforced by the policies on institutions below.
    "institutions": "SELECT, UPDATE (configuration)",
    "users": "SELECT, INSERT, UPDATE",
    "login_attempts": FULL,
}


def _setting(name: str) -> str:
    return f"NULLIF(current_setting('{name}', true), '')"


# (table, policy, command, USING, WITH CHECK). Permissive policies are OR-ed
# per command, so each extra one widens tenant_isolation only for its case.
EXTRA_POLICIES: tuple[tuple[str, str, str, str | None, str | None], ...] = (
    # A person sees their own memberships in every institution: login picks
    # one, and /auth/me lists them all.
    (
        "institution_memberships",
        "own_memberships",
        "SELECT",
        "user_id = alita_current_user()",
        None,
    ),
    # Before the institution is known, a session row is visible only to the
    # request that presents its token hash (alita.deps.get_principal).
    (
        "auth_sessions",
        "session_by_token",
        "SELECT",
        f"token_hash = {_setting('app.session_token_hash')}",
        None,
    ),
    # A setup link is found by its hash (POST /auth/setup-password). Using
    # one, or linking a provider identity, revokes that person's other links,
    # which can be in another institution.
    (
        "account_setup_tokens",
        "setup_token_by_hash",
        "SELECT",
        f"token_hash = {_setting('app.setup_token_hash')}",
        None,
    ),
    (
        "account_setup_tokens",
        "own_setup_tokens",
        "SELECT",
        "user_id = alita_current_user()",
        None,
    ),
    # Revoking is the only change allowed outside the tenant: an open link of
    # this person's may only become revoked. Without the state checks any
    # authenticated request (app.user_id is always bound) could re-open,
    # extend or re-key that person's links in other institutions.
    (
        "account_setup_tokens",
        "revoke_own_setup_tokens",
        "UPDATE",
        "user_id = alita_current_user() AND used_at IS NULL AND revoked_at IS NULL",
        "user_id = alita_current_user() AND used_at IS NULL AND revoked_at IS NOT NULL",
    ),
    # Whether a person signs in with any institution provider (setup links
    # refuse such accounts).
    (
        "external_identities",
        "own_external_identities",
        "SELECT",
        "user_id = alita_current_user()",
        None,
    ),
    # The OIDC callback finds its attempt by the state hash.
    (
        "oidc_login_states",
        "login_state_by_hash",
        "SELECT",
        f"state_hash = {_setting('app.oidc_state_hash')}",
        None,
    ),
    # Enabled providers are a public directory: sign-in discovery by email
    # domain and /oidc/{slug}/start happen before anyone is known. They hold
    # no secret (client_secret_env only names an environment variable).
    ("identity_providers", "enabled_providers", "SELECT", "enabled", None),
    # Failed logins are audited before any institution is known. Such rows
    # can be written but are visible to no institution.
    ("audit_logs", "platform_events", "INSERT", None, "institution_id IS NULL"),
    # institutions is a global directory (readable by all), but its settings
    # may be changed only for the current institution.
    ("institutions", "institution_directory", "SELECT", "true", None),
    (
        "institutions",
        "own_institution_settings",
        "UPDATE",
        "id = alita_current_institution()",
        "id = alita_current_institution()",
    ),
)

# Global tables that also get row level security (but no tenant_isolation).
GLOBAL_RLS_TABLES: tuple[str, ...] = ("institutions",)


# Status names from alita.jobs, frozen at this revision.
QUEUED = "queued"
RUNNING = "running"


def _worker_functions(schema: str) -> tuple[str, str]:
    """The worker's two narrow ways past tenant_isolation (see module
    docstring). search_path is pinned and every name schema-qualified, as a
    SECURITY DEFINER function must be."""
    jobs = f"{schema}.background_jobs"
    claim = f"""
        CREATE OR REPLACE FUNCTION {schema}.alita_claim_job(
            p_worker text, p_kinds text[], p_at timestamptz
        ) RETURNS TABLE (job_id uuid, job_institution_id uuid)
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER
        SET search_path = pg_catalog, pg_temp
        AS $$
        DECLARE
          picked uuid;
        BEGIN
          SELECT j.id INTO picked FROM {jobs} AS j
           WHERE j.status = '{QUEUED}' AND j.run_after <= p_at
             AND (p_kinds IS NULL OR j.kind = ANY (p_kinds))
           ORDER BY j.run_after, j.created_at
           LIMIT 1
           FOR UPDATE SKIP LOCKED;
          IF picked IS NULL THEN
            RETURN;
          END IF;
          RETURN QUERY
            UPDATE {jobs} AS j
               SET status = '{RUNNING}', attempts = j.attempts + 1,
                   locked_at = p_at, locked_by = left(p_worker, 120),
                   updated_at = p_at
             WHERE j.id = picked
            RETURNING j.id, j.institution_id;
        END $$
    """
    stale = f"""
        CREATE OR REPLACE FUNCTION {schema}.alita_stale_jobs(p_cutoff timestamptz)
        RETURNS TABLE (job_id uuid, job_institution_id uuid)
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog, pg_temp
        AS $$
          SELECT j.id, j.institution_id FROM {jobs} AS j
           WHERE j.status = '{RUNNING}' AND j.locked_at < p_cutoff
           ORDER BY j.locked_at
        $$
    """
    return claim, stale


WORKER_FUNCTIONS = (
    "alita_claim_job(text, text[], timestamptz)",
    "alita_stale_jobs(timestamptz)",
)


def _schema() -> str:
    bind = op.get_bind()
    name = bind.exec_driver_sql("SELECT current_schema()").scalar_one()
    return str(bind.dialect.identifier_preparer.quote_identifier(name))


def upgrade() -> None:
    op.execute(
        f"""
        CREATE OR REPLACE FUNCTION alita_current_institution() RETURNS uuid
        LANGUAGE sql STABLE AS $$ SELECT {_setting("app.institution_id")}::uuid $$
        """
    )
    op.execute(
        f"""
        CREATE OR REPLACE FUNCTION alita_current_user() RETURNS uuid
        LANGUAGE sql STABLE AS $$ SELECT {_setting("app.user_id")}::uuid $$
        """
    )
    for table in TENANT_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_isolation ON {table} "
            "USING (institution_id = alita_current_institution()) "
            "WITH CHECK (institution_id = alita_current_institution())"
        )
    for table in GLOBAL_RLS_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    for table, name, command, using, check in EXTRA_POLICIES:
        sql = f"CREATE POLICY {name} ON {table} FOR {command}"
        if using:
            sql += f" USING ({using})"
        if check:
            sql += f" WITH CHECK ({check})"
        op.execute(sql)

    # The role is created only if missing and only when this role may create
    # roles; otherwise the operator creates it (README) and re-runs this
    # migration to get the grants.
    op.execute(
        f"""
        DO $$
        BEGIN
          IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{ROLE}') THEN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = current_user
                       AND (rolsuper OR rolcreaterole)) THEN
              CREATE ROLE {ROLE} NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE
                NOREPLICATION NOBYPASSRLS;
            ELSE
              RAISE NOTICE 'Role {ROLE} not created: no CREATEROLE. Create it, '
                'then run this migration again to grant its privileges.';
            END IF;
          END IF;
        END $$;
        """
    )
    schema = _schema()
    for sql in _worker_functions(schema):
        op.execute(sql)
    for function in WORKER_FUNCTIONS:
        # Functions are executable by PUBLIC unless revoked.
        op.execute(f"REVOKE ALL ON FUNCTION {schema}.{function} FROM PUBLIC")
    grants = "".join(
        f"EXECUTE 'GRANT {privileges} ON {table} TO {ROLE}';\n"
        for table, privileges in GRANTS.items()
    ) + "".join(
        f"EXECUTE 'GRANT EXECUTE ON FUNCTION {schema}.{function} TO {ROLE}';\n"
        for function in WORKER_FUNCTIONS
    )
    op.execute(
        f"""
        DO $$
        BEGIN
          IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{ROLE}') THEN
            EXECUTE 'GRANT USAGE ON SCHEMA ' || quote_ident(current_schema())
                    || ' TO {ROLE}';
            {grants}
          END IF;
        END $$;
        """
    )


def downgrade() -> None:
    tables = ", ".join(sorted(GRANTS))
    op.execute(
        f"""
        DO $$
        BEGIN
          IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{ROLE}') THEN
            EXECUTE 'REVOKE ALL ON {tables} FROM {ROLE}';
            EXECUTE 'REVOKE USAGE ON SCHEMA ' || quote_ident(current_schema())
                    || ' FROM {ROLE}';
          END IF;
        END $$;
        """
    )
    schema = _schema()
    for function in WORKER_FUNCTIONS:
        op.execute(f"DROP FUNCTION IF EXISTS {schema}.{function}")
    for table, name, _command, _using, _check in EXTRA_POLICIES:
        op.execute(f"DROP POLICY IF EXISTS {name} ON {table}")
    for table in GLOBAL_RLS_TABLES:
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")
    for table in TENANT_TABLES:
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {table}")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")
    op.execute("DROP FUNCTION IF EXISTS alita_current_user()")
    op.execute("DROP FUNCTION IF EXISTS alita_current_institution()")
