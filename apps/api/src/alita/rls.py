"""PostgreSQL row-level security (RLS): the per-transaction tenant context.

Application code already filters every tenant query by ``institution_id``.
RLS is the database's backstop for the day a query forgets that filter: when
the API connects as the non-owner role ``alita_app`` (migration
0010_row_level_security), PostgreSQL only shows and accepts rows of the
institution named in the transaction setting ``app.institution_id``.

Turning it on is opt-in (``DB_RLS=true``, see the README). Without it this
module does nothing and the API behaves exactly as before.

How the context is kept:

* Code calls :func:`bind` as soon as the server knows who is asking (the
  session's institution in ``alita.deps.get_principal``, a verified login,
  an OIDC state row, a setup-link row). The values live on ``Session.info``
  for the life of that request's session.
* Every time the session begins a database transaction, an ``after_begin``
  listener applies them with ``set_config(name, value, true)``, which is
  ``SET LOCAL``: PostgreSQL forgets them at COMMIT or ROLLBACK. A handler
  that commits half way and keeps working gets them re-applied on its next
  transaction, and a pooled connection never carries them into another
  request.

Pre-authentication lookups use narrow settings instead of a tenant: a row of
``auth_sessions``, ``account_setup_tokens`` or ``oidc_login_states`` becomes
visible only to a transaction that presents that row's token hash, and
``app.user_id`` lets a proven person read their own memberships, links and
setup links in other institutions, and their own two-step sign-in factor
(``app.mfa_challenge_hash`` finds a pending sign-in challenge). See
docs/security/security-architecture.md.

The background worker (``python -m alita.worker``) also connects as
``alita_app``. It claims a job and finds abandoned ones through two narrow
``SECURITY DEFINER`` functions that return only a job's id and institution
(see migration 0010), then calls :func:`scope_to_institution` so that the
job itself, its payload included, is read and processed under
tenant_isolation like a request of that institution.

This is defence in depth against application bugs. It is not a defence
against SQL injection or a compromised API process: anything that can run
SQL as ``alita_app`` can also set ``app.institution_id`` itself.
"""

from __future__ import annotations

import uuid

from sqlalchemy import Connection, event, text
from sqlalchemy.orm import Session, SessionTransaction

from alita import config

APP_ROLE = "alita_app"
INFO_KEY = "alita.rls"

# bind() keyword -> PostgreSQL setting read by the policies.
SETTINGS: dict[str, str] = {
    "institution_id": "app.institution_id",
    "user_id": "app.user_id",
    "session_token_hash": "app.session_token_hash",
    "setup_token_hash": "app.setup_token_hash",
    "oidc_state_hash": "app.oidc_state_hash",
    "mfa_challenge_hash": "app.mfa_challenge_hash",
}

# Every table with an institution_id column. Each one has RLS enabled and a
# tenant_isolation policy (migration 0010). A new tenant table must be added
# here and get the same treatment in its own migration; a test fails
# otherwise.
TENANT_TABLES: tuple[str, ...] = (
    "account_setup_tokens",
    "assignments",
    "audit_logs",
    "auth_sessions",
    "background_jobs",
    "blind_marks",
    "calibration_items",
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
    "recording_deletions",
    "results",
    "rubric_criteria",
    "rubric_versions",
    "score_decisions",
    "submission_versions",
    "submissions",
    "unit_memberships",
    "viva_accommodations",
)

# Global tables that also have row level security (migration 0010): the
# institution directory is readable by all, but only the current
# institution's settings can be changed.
GLOBAL_RLS_TABLES: tuple[str, ...] = ("institutions",)

# Global tables keyed to a person rather than an institution (migration
# 0011, two-step sign-in): row level security shows a row only to a
# transaction whose app.user_id is its owner (or, for a sign-in challenge,
# that presents its token hash).
USER_RLS_TABLES: tuple[str, ...] = (
    "mfa_challenges",
    "user_mfa_factors",
    "user_mfa_recovery_codes",
)

_APPLY = text(
    "SELECT "
    + ", ".join(f"set_config('{name}', :{key}, true)" for key, name in SETTINGS.items())
)


def enabled() -> bool:
    return config.settings.db_rls


def bind(db: Session, **values: uuid.UUID | str | None) -> None:
    """Add to this session's tenant context and apply it at once if a
    transaction is already open. ``None`` clears a value. No-op unless
    ``DB_RLS`` is on."""
    unknown = set(values) - set(SETTINGS)
    if unknown:
        raise ValueError(f"Unknown RLS setting: {', '.join(sorted(unknown))}")
    if not enabled():
        return
    context: dict[str, str] = db.info.setdefault(INFO_KEY, {})
    for key, value in values.items():
        context[key] = "" if value is None else str(value)
    if db.in_transaction():
        _apply(db.connection(), context)


def scope_to_institution(db: Session, institution_id: uuid.UUID) -> None:
    """Scope this session to one institution and nothing else, whether or
    not ``DB_RLS`` is on. For the background worker, which has no request:
    it binds each job's institution after claiming it, so the job's own
    queries run under tenant_isolation when it connects as alita_app (and
    the setting is simply ignored when it connects as the owner)."""
    context: dict[str, str] = db.info.setdefault(INFO_KEY, {})
    context.clear()
    context.update({key: "" for key in SETTINGS})
    context["institution_id"] = str(institution_id)
    if db.in_transaction():
        _apply(db.connection(), context)


def context(db: Session) -> dict[str, str]:
    return dict(db.info.get(INFO_KEY, {}))


def _apply(connection: Connection, values: dict[str, str]) -> None:
    if connection.dialect.name != "postgresql":
        return
    connection.execute(_APPLY, {key: values.get(key, "") for key in SETTINGS})


@event.listens_for(Session, "after_begin")
def _after_begin(
    session: Session, transaction: SessionTransaction, connection: Connection
) -> None:
    values = session.info.get(INFO_KEY)
    if values:
        _apply(connection, values)


def enforcement_problems(connection: Connection) -> list[str]:
    """Why RLS would not apply to this connection's role (empty if it does).
    Used at startup when DB_RLS is on, and by the tests."""
    if connection.dialect.name != "postgresql":
        return ["the database is not PostgreSQL"]
    problems: list[str] = []
    role = connection.execute(
        text(
            "SELECT current_user, rolsuper, rolbypassrls FROM pg_roles "
            "WHERE rolname = current_user"
        )
    ).one()
    if role.rolsuper:
        problems.append(f"role {role.current_user} is a superuser")
    if role.rolbypassrls:
        problems.append(f"role {role.current_user} has BYPASSRLS")
    rows = connection.execute(
        text(
            "SELECT c.relname, c.relrowsecurity, "
            "pg_has_role(current_user, c.relowner, 'USAGE') AS owns "
            "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = current_schema() AND c.relkind = 'r' "
            "AND c.relname = ANY(:tables)"
        ),
        {"tables": [*TENANT_TABLES, *GLOBAL_RLS_TABLES, *USER_RLS_TABLES]},
    ).all()
    found = {r.relname for r in rows}
    missing = sorted(
        (set(TENANT_TABLES) | set(GLOBAL_RLS_TABLES) | set(USER_RLS_TABLES)) - found
    )
    if missing:
        problems.append("tables missing: " + ", ".join(missing))
    off = sorted(r.relname for r in rows if not r.relrowsecurity)
    if off:
        problems.append("row level security is off on: " + ", ".join(off))
    owned = sorted(r.relname for r in rows if r.owns)
    if owned:
        problems.append(
            f"role {role.current_user} owns (or inherits the owner of) "
            + ", ".join(owned[:3])
            + (" and others" if len(owned) > 3 else "")
            + "; owners bypass row level security"
        )
    return problems
