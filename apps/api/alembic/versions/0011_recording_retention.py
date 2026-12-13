"""Record viva recordings deleted under an institution's retention policy

Adds recording_deletions: one row per student answer whose recording file
was deleted by python -m alita.retention purge. interview_turns is
append-only, so a turn keeps its storage key; this table is where the
deletion is recorded. The rows are evidence themselves, so they get the
alita_append_only trigger and alita_app may only read and add them.

The retention setting itself lives in institutions.configuration
("retention": {"recording_days": N}); no schema change is needed for it.

Row level security as in 0010: tenant_isolation on institution_id. The
purge lists institutions from the global institutions directory, which
alita_app can already read (policy institution_directory), and binds each
institution before touching its rows, so no SECURITY DEFINER function is
needed.

Revision ID: 0011_recording_retention
Revises: 0010_row_level_security
Create Date: 2026-12-13 16:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0011_recording_retention"
down_revision: str | None = "0010_row_level_security"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ROLE = "alita_app"
TABLE = "recording_deletions"
# Frozen at this revision: the tables this migration adds to
# alita.rls.TENANT_TABLES, and their grants to alita_app.
TENANT_TABLES: tuple[str, ...] = (TABLE,)
GRANTS: dict[str, str] = {TABLE: "SELECT, INSERT"}


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "institution_id",
            sa.Uuid(),
            sa.ForeignKey("institutions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "interview_id",
            sa.Uuid(),
            sa.ForeignKey("interviews.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("turn_sequence", sa.Integer(), nullable=False),
        sa.Column("reason", sa.String(40), nullable=False),
        sa.Column("policy_days", sa.Integer(), nullable=True),
        sa.Column("file_found", sa.Boolean(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("interview_id", "turn_sequence"),
        sa.ForeignKeyConstraint(
            ["institution_id", "interview_id"],
            ["interviews.institution_id", "interviews.id"],
            name="fk_recording_deletions_interview_id_tenant",
        ),
    )
    for column in ("institution_id", "interview_id"):
        op.create_index(f"ix_{TABLE}_{column}", TABLE, [column])

    # Append-only like the other evidence tables (function from 0002).
    op.execute(
        f"CREATE TRIGGER {TABLE}_append_only BEFORE UPDATE OR DELETE ON {TABLE} "
        "FOR EACH ROW EXECUTE FUNCTION alita_append_only()"
    )
    op.execute(f"ALTER TABLE {TABLE} ENABLE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY tenant_isolation ON {TABLE} "
        "USING (institution_id = alita_current_institution()) "
        "WITH CHECK (institution_id = alita_current_institution())"
    )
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
    op.execute(
        f"""
        DO $$
        BEGIN
          IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{ROLE}') THEN
            EXECUTE 'REVOKE ALL ON {TABLE} FROM {ROLE}';
          END IF;
        END $$;
        """
    )
    op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {TABLE}")
    op.execute(f"DROP TRIGGER IF EXISTS {TABLE}_append_only ON {TABLE}")
    op.drop_table(TABLE)
