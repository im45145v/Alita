"""Two-step sign-in (TOTP) for password accounts, required for admins

Three global tables, keyed to the person rather than an institution, because
an authenticator app belongs to the person whichever institutions they work
in (users is global for the same reason):

* user_mfa_factors: one per person; the TOTP secret (sealed when
  MFA_SECRET_KEY is set, see alita.mfa), when it was confirmed, the last
  time step used so a code can't be replayed, and a pending secret (sealed
  the same way) while the person moves to a new phone: the confirmed secret
  stays in force until a code from the new one is confirmed.
* user_mfa_recovery_codes: one-time codes, stored as salted SHA-256 only.
* mfa_challenges: the short-lived, single-use step between a correct
  password and a session; only the token's SHA-256 is stored.

Row level security. They have no institution_id, so no tenant_isolation;
instead each gets a policy that shows a row only when app.user_id (bound by
the API once a password, a session or a challenge has proven who is asking)
is the row's owner. A challenge is first found by its token hash
(app.mfa_challenge_hash), like a session row. Grants to alita_app are the
four data privileges on these three tables and nothing else; the owner role
bypasses the policies (ENABLE, not FORCE, as in 0010).

Revision ID: 0014_admin_mfa
Revises: 0013_viva_accommodations
Create Date: 2026-12-13 16:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0014_admin_mfa"
down_revision: str | None = "0013_viva_accommodations"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ROLE = "alita_app"
OWNER = "user_id = alita_current_user()"
FULL = "SELECT, INSERT, UPDATE, DELETE"

# Frozen copy of alita.rls.USER_RLS_TABLES at this revision.
USER_RLS_TABLES: tuple[str, ...] = (
    "mfa_challenges",
    "user_mfa_factors",
    "user_mfa_recovery_codes",
)

GRANTS: dict[str, str] = {table: FULL for table in USER_RLS_TABLES}

# (table, policy, command, USING, WITH CHECK)
POLICIES: tuple[tuple[str, str, str, str | None, str | None], ...] = (
    ("user_mfa_factors", "own_mfa_factor", "ALL", OWNER, OWNER),
    ("user_mfa_recovery_codes", "own_recovery_codes", "ALL", OWNER, OWNER),
    ("mfa_challenges", "own_mfa_challenges", "ALL", OWNER, OWNER),
    # POST /auth/mfa/verify finds its challenge before it knows the person.
    (
        "mfa_challenges",
        "mfa_challenge_by_hash",
        "SELECT",
        "token_hash = NULLIF(current_setting('app.mfa_challenge_hash', true), '')",
        None,
    ),
)


def _user_fk() -> sa.ForeignKey:
    return sa.ForeignKey("users.id", ondelete="CASCADE")


def upgrade() -> None:
    op.create_table(
        "user_mfa_factors",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Uuid(), _user_fk(), nullable=False, unique=True),
        sa.Column("secret", sa.String(300), nullable=False),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_used_step", sa.BigInteger(), nullable=True),
        sa.Column("pending_secret", sa.String(300), nullable=True),
        sa.Column("pending_created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "user_mfa_recovery_codes",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Uuid(), _user_fk(), nullable=False),
        sa.Column("code_hash", sa.String(64), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_user_mfa_recovery_codes_user_id", "user_mfa_recovery_codes", ["user_id"]
    )
    op.create_table(
        "mfa_challenges",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Uuid(), _user_fk(), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("purpose", sa.String(20), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_mfa_challenges_user_id", "mfa_challenges", ["user_id"])

    for table in USER_RLS_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    for table, name, command, using, check in POLICIES:
        sql = f"CREATE POLICY {name} ON {table} FOR {command}"
        if using:
            sql += f" USING ({using})"
        if check:
            sql += f" WITH CHECK ({check})"
        op.execute(sql)
    grants = "".join(
        f"EXECUTE 'GRANT {privileges} ON {table} TO {ROLE}';\n"
        for table, privileges in GRANTS.items()
    )
    op.execute(
        f"""
        DO $$
        BEGIN
          IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{ROLE}') THEN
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
          END IF;
        END $$;
        """
    )
    for table, name, _command, _using, _check in POLICIES:
        op.execute(f"DROP POLICY IF EXISTS {name} ON {table}")
    op.drop_table("mfa_challenges")
    op.drop_table("user_mfa_recovery_codes")
    op.drop_table("user_mfa_factors")
