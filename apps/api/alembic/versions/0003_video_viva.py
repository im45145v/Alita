"""Video viva: per-interview media state (device check, consent, retries)

Recordings themselves live in object storage; their metadata (storage key,
checksum, duration, speech-to-text engine, detected signals) is written once
into the append-only interview_turns.meta of the student's answer turn.

Revision ID: 0003_video_viva
Revises: 0002_mvp_core
Create Date: 2026-12-01 22:20:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003_video_viva"
down_revision: str | None = "0002_mvp_core"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "interviews",
        sa.Column(
            "media",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
    )


def downgrade() -> None:
    op.drop_column("interviews", "media")
