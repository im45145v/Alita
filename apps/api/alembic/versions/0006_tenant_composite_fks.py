"""Tenant-consistent composite foreign keys

Every reference between tenant-owned rows must stay inside one institution.
Adds UNIQUE (institution_id, id) on each referenced table and a composite
foreign key (institution_id, <ref>_id) -> parent (institution_id, id) on each
referencing column. The existing single-column keys keep their ON DELETE
behaviour; the new ones only check tenancy.

Before adding anything, the migration looks for rows that already point at
another institution's record and stops with a readable list if it finds any,
so nothing is silently "fixed".

Revision ID: 0006_tenant_composite_fks
Revises: 0005_account_setup_tokens
Create Date: 2026-12-13 10:30:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006_tenant_composite_fks"
down_revision: str | None = "0005_account_setup_tokens"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen copy of alita.models.TENANT_REFERENCES at this revision.
REFERENCES: tuple[tuple[str, str, str], ...] = (
    ("organization_units", "parent_id", "organization_units"),
    ("unit_memberships", "unit_id", "organization_units"),
    ("assignments", "course_id", "organization_units"),
    ("rubric_versions", "assignment_id", "assignments"),
    ("rubric_criteria", "rubric_version_id", "rubric_versions"),
    ("submissions", "assignment_id", "assignments"),
    ("submission_versions", "submission_id", "submissions"),
    ("documents", "submission_version_id", "submission_versions"),
    ("document_chunks", "document_id", "documents"),
    ("interviews", "submission_id", "submissions"),
    ("interview_turns", "interview_id", "interviews"),
    ("evaluation_runs", "submission_id", "submissions"),
    ("evaluation_runs", "submission_version_id", "submission_versions"),
    ("evaluation_runs", "rubric_version_id", "rubric_versions"),
    ("evaluation_runs", "interview_id", "interviews"),
    ("criterion_recommendations", "evaluation_run_id", "evaluation_runs"),
    ("criterion_recommendations", "criterion_id", "rubric_criteria"),
    ("score_decisions", "submission_id", "submissions"),
    ("score_decisions", "criterion_id", "rubric_criteria"),
    ("score_decisions", "evaluation_run_id", "evaluation_runs"),
    ("results", "submission_id", "submissions"),
    ("results", "evaluation_run_id", "evaluation_runs"),
)
PARENTS = sorted({parent for _, _, parent in REFERENCES})


def _cross_tenant_rows() -> list[str]:
    bind = op.get_bind()
    problems = []
    for child, column, parent in REFERENCES:
        count = bind.execute(
            sa.text(
                f"SELECT count(*) FROM {child} c JOIN {parent} p "
                f"ON p.id = c.{column} WHERE p.institution_id <> c.institution_id"
            )
        ).scalar_one()
        if count:
            problems.append(f"{child}.{column} -> {parent}: {count} row(s)")
    return problems


def upgrade() -> None:
    problems = _cross_tenant_rows()
    if problems:
        raise RuntimeError(
            "Rows reference another institution's records; fix them before "
            "upgrading:\n  " + "\n  ".join(problems)
        )
    for parent in PARENTS:
        op.create_unique_constraint(
            f"uq_{parent}_tenant_id", parent, ["institution_id", "id"]
        )
    for child, column, parent in REFERENCES:
        op.create_foreign_key(
            f"fk_{child}_{column}_tenant",
            child,
            parent,
            ["institution_id", column],
            ["institution_id", "id"],
        )


def downgrade() -> None:
    for child, column, _ in REFERENCES:
        op.drop_constraint(f"fk_{child}_{column}_tenant", child, type_="foreignkey")
    for parent in PARENTS:
        op.drop_constraint(f"uq_{parent}_tenant_id", parent, type_="unique")
