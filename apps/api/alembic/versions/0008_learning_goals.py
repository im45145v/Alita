"""Programme learning goals and rubric criterion mappings (assurance of learning)

Revision ID: 0008_learning_goals
Revises: 0007_oidc_sign_in
Create Date: 2026-12-13 13:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0008_learning_goals"
down_revision: str | None = "0007_oidc_sign_in"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _tenant_column() -> sa.Column[object]:
    return sa.Column(
        "institution_id",
        sa.Uuid(),
        sa.ForeignKey("institutions.id", ondelete="CASCADE"),
        nullable=False,
    )


def upgrade() -> None:
    op.create_table(
        "learning_goals",
        sa.Column("id", sa.Uuid(), primary_key=True),
        _tenant_column(),
        sa.Column("code", sa.String(20), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("institution_id", "code"),
        sa.UniqueConstraint("institution_id", "id", name="uq_learning_goals_tenant_id"),
    )
    op.create_index(
        "ix_learning_goals_institution_id", "learning_goals", ["institution_id"]
    )

    op.create_table(
        "criterion_learning_goals",
        sa.Column("id", sa.Uuid(), primary_key=True),
        _tenant_column(),
        sa.Column(
            "criterion_id",
            sa.Uuid(),
            sa.ForeignKey("rubric_criteria.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "goal_id",
            sa.Uuid(),
            sa.ForeignKey("learning_goals.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "created_by",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("criterion_id", "goal_id"),
        sa.ForeignKeyConstraint(
            ["institution_id", "criterion_id"],
            ["rubric_criteria.institution_id", "rubric_criteria.id"],
            name="fk_criterion_learning_goals_criterion_id_tenant",
        ),
        sa.ForeignKeyConstraint(
            ["institution_id", "goal_id"],
            ["learning_goals.institution_id", "learning_goals.id"],
            name="fk_criterion_learning_goals_goal_id_tenant",
        ),
    )
    for column in ("institution_id", "criterion_id", "goal_id"):
        op.create_index(
            f"ix_criterion_learning_goals_{column}",
            "criterion_learning_goals",
            [column],
        )


def downgrade() -> None:
    op.drop_table("criterion_learning_goals")
    op.drop_table("learning_goals")
