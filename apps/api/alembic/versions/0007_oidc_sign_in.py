"""Institution sign-in with OpenID Connect

Revision ID: 0007_oidc_sign_in
Revises: 0006_tenant_composite_fks
Create Date: 2026-12-13 12:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0007_oidc_sign_in"
down_revision: str | None = "0006_tenant_composite_fks"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _tenant_column() -> sa.Column[object]:
    return sa.Column(
        "institution_id",
        sa.Uuid(),
        sa.ForeignKey("institutions.id", ondelete="CASCADE"),
        nullable=False,
    )


def _provider_column() -> sa.Column[object]:
    return sa.Column(
        "provider_id",
        sa.Uuid(),
        sa.ForeignKey("identity_providers.id", ondelete="CASCADE"),
        nullable=False,
    )


def _tenant_fk(child: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["institution_id", "provider_id"],
        ["identity_providers.institution_id", "identity_providers.id"],
        name=f"fk_{child}_provider_id_tenant",
    )


def upgrade() -> None:
    op.create_table(
        "identity_providers",
        sa.Column("id", sa.Uuid(), primary_key=True),
        _tenant_column(),
        sa.Column("slug", sa.String(80), nullable=False, unique=True),
        sa.Column("display_name", sa.String(120), nullable=False),
        sa.Column("issuer", sa.String(300), nullable=False),
        sa.Column("client_id", sa.String(300), nullable=False),
        sa.Column("client_secret_env", sa.String(120), nullable=False),
        sa.Column("email_domains", postgresql.JSONB(), nullable=False),
        sa.Column("trust_email", sa.Boolean(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "institution_id", "id", name="uq_identity_providers_tenant_id"
        ),
    )
    op.create_index(
        "ix_identity_providers_institution_id",
        "identity_providers",
        ["institution_id"],
    )

    op.create_table(
        "external_identities",
        sa.Column("id", sa.Uuid(), primary_key=True),
        _tenant_column(),
        _provider_column(),
        sa.Column(
            "user_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("subject", sa.String(255), nullable=False),
        sa.Column("email", sa.String(254), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("provider_id", "subject"),
        _tenant_fk("external_identities"),
    )
    for column in ("institution_id", "provider_id", "user_id"):
        op.create_index(
            f"ix_external_identities_{column}", "external_identities", [column]
        )

    op.create_table(
        "oidc_login_states",
        sa.Column("id", sa.Uuid(), primary_key=True),
        _tenant_column(),
        _provider_column(),
        sa.Column("state_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("browser_hash", sa.String(64), nullable=False),
        sa.Column("nonce", sa.String(100), nullable=False),
        sa.Column("code_verifier", sa.String(128), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        _tenant_fk("oidc_login_states"),
    )
    for column in ("institution_id", "provider_id"):
        op.create_index(
            f"ix_oidc_login_states_{column}", "oidc_login_states", [column]
        )


def downgrade() -> None:
    op.drop_table("oidc_login_states")
    op.drop_table("external_identities")
    op.drop_table("identity_providers")
