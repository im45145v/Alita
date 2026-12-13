"""Blind calibration set for the AI agreement report

Adds calibration_items (submissions placed in an assessment's calibration
set, sampled at random or picked) and blind_marks (faculty marks per
criterion given without seeing the AI's marks, evidence or other faculty
marks). Both are evidence about how the AI was measured, so both get the
alita_append_only trigger and alita_app may only read and add them.

Every reference to another tenant table has a composite tenant key, and
calibration_items gets UNIQUE (institution_id, id) so blind_marks can use
one. Row level security as in 0010: tenant_isolation on institution_id.

Revision ID: 0012_blind_calibration
Revises: 0011_recording_retention
Create Date: 2026-12-13 18:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0012_blind_calibration"
down_revision: str | None = "0011_recording_retention"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ROLE = "alita_app"
ITEMS = "calibration_items"
MARKS = "blind_marks"
# Frozen at this revision: the tables this migration adds to
# alita.rls.TENANT_TABLES, and their grants to alita_app.
TENANT_TABLES: tuple[str, ...] = (ITEMS, MARKS)
GRANTS: dict[str, str] = {ITEMS: "SELECT, INSERT", MARKS: "SELECT, INSERT"}


def _tenant_fk(child: str, column: str, parent: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["institution_id", column],
        [f"{parent}.institution_id", f"{parent}.id"],
        name=f"fk_{child}_{column}_tenant",
    )


def _institution() -> sa.Column:  # type: ignore[type-arg]
    return sa.Column(
        "institution_id",
        sa.Uuid(),
        sa.ForeignKey("institutions.id", ondelete="CASCADE"),
        nullable=False,
    )


def upgrade() -> None:
    op.create_table(
        ITEMS,
        sa.Column("id", sa.Uuid(), primary_key=True),
        _institution(),
        sa.Column(
            "assignment_id",
            sa.Uuid(),
            sa.ForeignKey("assignments.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "submission_id",
            sa.Uuid(),
            sa.ForeignKey("submissions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("how", sa.String(20), nullable=False),
        sa.Column("added_by", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("submission_id"),
        sa.UniqueConstraint("institution_id", "id", name=f"uq_{ITEMS}_tenant_id"),
        _tenant_fk(ITEMS, "assignment_id", "assignments"),
        _tenant_fk(ITEMS, "submission_id", "submissions"),
    )
    for column in ("institution_id", "assignment_id", "submission_id"):
        op.create_index(f"ix_{ITEMS}_{column}", ITEMS, [column])

    op.create_table(
        MARKS,
        sa.Column("id", sa.Uuid(), primary_key=True),
        _institution(),
        sa.Column(
            "calibration_item_id",
            sa.Uuid(),
            sa.ForeignKey(f"{ITEMS}.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "evaluation_run_id",
            sa.Uuid(),
            sa.ForeignKey("evaluation_runs.id"),
            nullable=False,
        ),
        sa.Column(
            "criterion_id",
            sa.Uuid(),
            sa.ForeignKey("rubric_criteria.id"),
            nullable=False,
        ),
        sa.Column("reviewer_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("marks", sa.Float(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        _tenant_fk(MARKS, "calibration_item_id", ITEMS),
        _tenant_fk(MARKS, "evaluation_run_id", "evaluation_runs"),
        _tenant_fk(MARKS, "criterion_id", "rubric_criteria"),
    )
    for column in ("institution_id", "calibration_item_id"):
        op.create_index(f"ix_{MARKS}_{column}", MARKS, [column])

    for table in TENANT_TABLES:
        # Append-only like the other evidence tables (function from 0002).
        op.execute(
            f"CREATE TRIGGER {table}_append_only BEFORE UPDATE OR DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION alita_append_only()"
        )
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_isolation ON {table} "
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
    revokes = "".join(
        f"EXECUTE 'REVOKE ALL ON {table} FROM {ROLE}';\n" for table in TENANT_TABLES
    )
    op.execute(
        f"""
        DO $$
        BEGIN
          IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{ROLE}') THEN
            {revokes}
          END IF;
        END $$;
        """
    )
    for table in (MARKS, ITEMS):
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {table}")
        op.execute(f"DROP TRIGGER IF EXISTS {table}_append_only ON {table}")
        op.drop_table(table)
