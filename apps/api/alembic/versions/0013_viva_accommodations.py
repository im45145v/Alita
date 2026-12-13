"""Per-student viva accommodations

Adds viva_accommodations: one row per student per course, set by course
faculty or an institution admin. It holds an answer time multiplier, whether
typed answers are allowed as an accommodation, and a staff-only note. Rows
are settings, not evidence, so alita_app may change and delete them; every
change is in the audit log and each viva answer records the accommodation
that applied to it in its own (append-only) turn meta.

Row level security as in 0010: tenant_isolation on institution_id. The
course reference is a composite tenant foreign key like the others.

Revision ID: 0013_viva_accommodations
Revises: 0012_blind_calibration
Create Date: 2026-12-13 10:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0013_viva_accommodations"
down_revision: str | None = "0012_blind_calibration"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ROLE = "alita_app"
TABLE = "viva_accommodations"
# Frozen at this revision: the tables this migration adds to
# alita.rls.TENANT_TABLES, and their grants to alita_app.
TENANT_TABLES: tuple[str, ...] = (TABLE,)
GRANTS: dict[str, str] = {TABLE: "SELECT, INSERT, UPDATE, DELETE"}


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
            "course_id",
            sa.Uuid(),
            sa.ForeignKey("organization_units.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "student_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("time_multiplier", sa.Float(), nullable=False),
        sa.Column("typed_allowed", sa.Boolean(), nullable=False),
        sa.Column("staff_note", sa.Text(), nullable=False),
        sa.Column(
            "updated_by",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("course_id", "student_id"),
        sa.ForeignKeyConstraint(
            ["institution_id", "course_id"],
            ["organization_units.institution_id", "organization_units.id"],
            name="fk_viva_accommodations_course_id_tenant",
        ),
    )
    for column in ("institution_id", "course_id", "student_id"):
        op.create_index(f"ix_{TABLE}_{column}", TABLE, [column])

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
    op.drop_table(TABLE)
