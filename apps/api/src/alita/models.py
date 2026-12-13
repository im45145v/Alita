"""ORM model for the ALITA MVP.

Every tenant-owned row carries ``institution_id``; the API always derives it
from the authenticated session, never from a request body.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

JsonType = JSON().with_variant(JSONB(), "postgresql")


def utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    pass


def _pk() -> Mapped[uuid.UUID]:
    return mapped_column(Uuid, primary_key=True, default=uuid.uuid4)


def _tenant() -> Mapped[uuid.UUID]:
    return mapped_column(
        Uuid, ForeignKey("institutions.id", ondelete="CASCADE"), index=True
    )


def _created() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), default=utcnow)


# ---------------------------------------------------------------------------
# Identity & tenancy


class Institution(Base):
    __tablename__ = "institutions"
    id: Mapped[uuid.UUID] = _pk()
    name: Mapped[str] = mapped_column(String(200))
    slug: Mapped[str] = mapped_column(String(80), unique=True)
    status: Mapped[str] = mapped_column(String(20), default="active")
    configuration: Mapped[dict[str, Any]] = mapped_column(JsonType, default=dict)
    created_at: Mapped[datetime] = _created()


class User(Base):
    __tablename__ = "users"
    id: Mapped[uuid.UUID] = _pk()
    email: Mapped[str] = mapped_column(String(254), unique=True)
    display_name: Mapped[str] = mapped_column(String(200))
    password_hash: Mapped[str | None] = mapped_column(String(300), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="active")
    created_at: Mapped[datetime] = _created()


class Membership(Base):
    """A user's role inside one institution (role = permission bundle)."""

    __tablename__ = "institution_memberships"
    __table_args__ = (UniqueConstraint("institution_id", "user_id", "role_code"),)
    id: Mapped[uuid.UUID] = _pk()
    institution_id: Mapped[uuid.UUID] = _tenant()
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    role_code: Mapped[str] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(20), default="active")
    external_ref: Mapped[str | None] = mapped_column(String(80), nullable=True)
    created_at: Mapped[datetime] = _created()


class AuthSession(Base):
    __tablename__ = "auth_sessions"
    id: Mapped[uuid.UUID] = _pk()
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    institution_id: Mapped[uuid.UUID] = _tenant()
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = _created()
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    user_agent: Mapped[str | None] = mapped_column(String(300), nullable=True)


class AccountSetupToken(Base):
    """One-time link that lets an imported person choose their password.

    Only the SHA-256 of the token is stored. A token is issued only for an
    account that has no password yet, so an admin can never use one to take
    over an account someone already uses. Using a token revokes the others.
    """

    __tablename__ = "account_setup_tokens"
    id: Mapped[uuid.UUID] = _pk()
    institution_id: Mapped[uuid.UUID] = _tenant()
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = _created()
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class IdentityProvider(Base):
    """An institution's OpenID Connect sign-in (Google Workspace, Microsoft
    Entra ID, Okta, Keycloak and so on).

    Rows are added by the platform operator with ``python -m alita.sso``,
    not by institution admins: whoever controls the provider can sign in as
    anyone on the institution's roster. The client secret is never stored;
    ``client_secret_env`` names the environment variable that holds it.
    """

    __tablename__ = "identity_providers"
    id: Mapped[uuid.UUID] = _pk()
    institution_id: Mapped[uuid.UUID] = _tenant()
    slug: Mapped[str] = mapped_column(String(80), unique=True)
    display_name: Mapped[str] = mapped_column(String(120))
    issuer: Mapped[str] = mapped_column(String(300))
    client_id: Mapped[str] = mapped_column(String(300))
    client_secret_env: Mapped[str] = mapped_column(String(120))
    # Lower-case email domains this provider may sign in for.
    email_domains: Mapped[list[str]] = mapped_column(JsonType, default=list)
    # Accept the ID token's email without an email_verified claim. Only for
    # an issuer that belongs to one organisation (for example a single
    # Microsoft Entra tenant), which leaves email_verified out.
    trust_email: Mapped[bool] = mapped_column(Boolean, default=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = _created()


class ExternalIdentity(Base):
    """Links a provider's stable subject to an Alita user. Created the first
    time a rostered person signs in with their institution."""

    __tablename__ = "external_identities"
    __table_args__ = (UniqueConstraint("provider_id", "subject"),)
    id: Mapped[uuid.UUID] = _pk()
    institution_id: Mapped[uuid.UUID] = _tenant()
    provider_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("identity_providers.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    subject: Mapped[str] = mapped_column(String(255))
    email: Mapped[str] = mapped_column(String(254))
    created_at: Mapped[datetime] = _created()
    last_login_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class OidcLoginState(Base):
    """One sign-in attempt between the redirect to the provider and its
    callback. Only hashes of the state and the browser binding are kept;
    the nonce and PKCE verifier live for minutes and are used once."""

    __tablename__ = "oidc_login_states"
    id: Mapped[uuid.UUID] = _pk()
    institution_id: Mapped[uuid.UUID] = _tenant()
    provider_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("identity_providers.id", ondelete="CASCADE"), index=True
    )
    state_hash: Mapped[str] = mapped_column(String(64), unique=True)
    browser_hash: Mapped[str] = mapped_column(String(64))
    nonce: Mapped[str] = mapped_column(String(100))
    code_verifier: Mapped[str] = mapped_column(String(128))
    created_at: Mapped[datetime] = _created()
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class LoginAttempt(Base):
    """Persisted login attempts for throttling (survives restarts, shared by
    API workers). Pre-authentication, so not tenant-scoped; keyed by the
    normalised email and client address. An admin unlock sets cleared_at."""

    __tablename__ = "login_attempts"
    id: Mapped[uuid.UUID] = _pk()
    email: Mapped[str] = mapped_column(String(254), index=True)
    client: Mapped[str] = mapped_column(String(64), index=True)
    succeeded: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, index=True
    )
    cleared_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


# ---------------------------------------------------------------------------
# Two-step sign-in (TOTP). The factor belongs to the person, not to an
# institution, so these tables are global like users. Row level security
# keys them to the person instead (policies own_* in migration 0011): a
# request sees only rows of the user it has proven.


class UserMfaFactor(Base):
    """A person's authenticator app. ``secret`` is the encoded TOTP secret
    (encrypted when MFA_SECRET_KEY is set, see alita.mfa). The factor counts
    only once ``confirmed_at`` is set; ``last_used_step`` refuses replays.
    ``pending_secret`` (sealed the same way) is a new phone being set up:
    it never signs anyone in, and replaces ``secret`` only once a code from
    it is confirmed within ``mfa.REPLACE_TTL`` of ``pending_created_at``."""

    __tablename__ = "user_mfa_factors"
    id: Mapped[uuid.UUID] = _pk()
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), unique=True
    )
    secret: Mapped[str] = mapped_column(String(300))
    confirmed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_used_step: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    pending_secret: Mapped[str | None] = mapped_column(String(300), nullable=True)
    pending_created_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = _created()


class UserMfaRecoveryCode(Base):
    """A one-time recovery code; only its salted SHA-256 is stored."""

    __tablename__ = "user_mfa_recovery_codes"
    id: Mapped[uuid.UUID] = _pk()
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    code_hash: Mapped[str] = mapped_column(String(64))
    used_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = _created()


class MfaChallenge(Base):
    """The step between a correct password and a full session: either "code"
    (type a code) or "enrol" (an admin must set up an app first). Short
    lived, single use, limited attempts; only the token's hash is kept."""

    __tablename__ = "mfa_challenges"
    id: Mapped[uuid.UUID] = _pk()
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    purpose: Mapped[str] = mapped_column(String(20))
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = _created()
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


# ---------------------------------------------------------------------------
# Configurable academic organisation (programme / term / course / section)


class OrgUnit(Base):
    __tablename__ = "organization_units"
    __table_args__ = (UniqueConstraint("institution_id", "kind", "code"),)
    id: Mapped[uuid.UUID] = _pk()
    institution_id: Mapped[uuid.UUID] = _tenant()
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("organization_units.id", ondelete="SET NULL"), nullable=True
    )
    kind: Mapped[str] = mapped_column(String(40))
    code: Mapped[str] = mapped_column(String(60))
    name: Mapped[str] = mapped_column(String(200))
    attributes: Mapped[dict[str, Any]] = mapped_column(JsonType, default=dict)
    created_at: Mapped[datetime] = _created()


class UnitMembership(Base):
    """Course staffing / enrolment. ``role`` is ``faculty`` or ``student``."""

    __tablename__ = "unit_memberships"
    __table_args__ = (UniqueConstraint("unit_id", "user_id", "role"),)
    id: Mapped[uuid.UUID] = _pk()
    institution_id: Mapped[uuid.UUID] = _tenant()
    unit_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("organization_units.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    role: Mapped[str] = mapped_column(String(20))
    created_at: Mapped[datetime] = _created()


class VivaAccommodation(Base):
    """Viva accommodations for one student in one course, set by course
    faculty or an institution admin.

    ``time_multiplier`` extends the answer time cap (1.0 means none);
    ``typed_allowed`` lets the student type answers without a reason and
    without the typed-answer integrity signal. ``staff_note`` is for staff
    only and is never sent to the student or written to the audit log.

    These are settings, not evidence: every change is audited, and each viva
    answer records the accommodation that applied to it in its turn meta.
    """

    __tablename__ = "viva_accommodations"
    __table_args__ = (UniqueConstraint("course_id", "student_id"),)
    id: Mapped[uuid.UUID] = _pk()
    institution_id: Mapped[uuid.UUID] = _tenant()
    course_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("organization_units.id", ondelete="CASCADE"), index=True
    )
    student_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    time_multiplier: Mapped[float] = mapped_column(Float, default=1.0)
    typed_allowed: Mapped[bool] = mapped_column(Boolean, default=False)
    staff_note: Mapped[str] = mapped_column(Text, default="")
    updated_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = _created()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


# ---------------------------------------------------------------------------
# Assignments & immutable rubric versions


class Assignment(Base):
    __tablename__ = "assignments"
    id: Mapped[uuid.UUID] = _pk()
    institution_id: Mapped[uuid.UUID] = _tenant()
    course_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("organization_units.id"), index=True
    )
    created_by: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"))
    title: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(40))
    brief: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="draft")
    due_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    viva_required: Mapped[bool] = mapped_column(Boolean, default=True)
    viva_question_count: Mapped[int] = mapped_column(Integer, default=6)
    settings: Mapped[dict[str, Any]] = mapped_column(JsonType, default=dict)
    created_at: Mapped[datetime] = _created()
    published_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class RubricVersion(Base):
    __tablename__ = "rubric_versions"
    __table_args__ = (UniqueConstraint("assignment_id", "version"),)
    id: Mapped[uuid.UUID] = _pk()
    institution_id: Mapped[uuid.UUID] = _tenant()
    assignment_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("assignments.id", ondelete="CASCADE"), index=True
    )
    version: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20), default="draft")
    template_code: Mapped[str | None] = mapped_column(String(60), nullable=True)
    content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_by: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"))
    created_at: Mapped[datetime] = _created()
    published_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class RubricCriterion(Base):
    __tablename__ = "rubric_criteria"
    id: Mapped[uuid.UUID] = _pk()
    institution_id: Mapped[uuid.UUID] = _tenant()
    rubric_version_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("rubric_versions.id", ondelete="CASCADE"), index=True
    )
    ordinal: Mapped[int] = mapped_column(Integer)
    key: Mapped[str] = mapped_column(String(60))
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    max_marks: Mapped[float] = mapped_column(Float)
    evidence_source: Mapped[str] = mapped_column(String(20), default="document")
    descriptors: Mapped[dict[str, Any]] = mapped_column(JsonType, default=dict)
    signals: Mapped[list[str]] = mapped_column(JsonType, default=list)


# ---------------------------------------------------------------------------
# Assurance of learning: programme learning goals and criterion mappings


class LearningGoal(Base):
    """A programme learning goal or objective (for example "LG2 Analytical
    thinking") that accreditation evidence is reported against."""

    __tablename__ = "learning_goals"
    __table_args__ = (UniqueConstraint("institution_id", "code"),)
    id: Mapped[uuid.UUID] = _pk()
    institution_id: Mapped[uuid.UUID] = _tenant()
    code: Mapped[str] = mapped_column(String(20))
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = _created()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class CriterionLearningGoal(Base):
    """Maps one rubric criterion (of one rubric version) to a learning goal.

    Reporting metadata kept outside the rubric: adding or removing a mapping
    never changes a published rubric version, its criteria or content hash.
    """

    __tablename__ = "criterion_learning_goals"
    __table_args__ = (UniqueConstraint("criterion_id", "goal_id"),)
    id: Mapped[uuid.UUID] = _pk()
    institution_id: Mapped[uuid.UUID] = _tenant()
    criterion_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("rubric_criteria.id", ondelete="CASCADE"), index=True
    )
    goal_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("learning_goals.id", ondelete="CASCADE"), index=True
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = _created()


# ---------------------------------------------------------------------------
# Submissions & documents


class Submission(Base):
    __tablename__ = "submissions"
    __table_args__ = (UniqueConstraint("assignment_id", "student_id"),)
    id: Mapped[uuid.UUID] = _pk()
    institution_id: Mapped[uuid.UUID] = _tenant()
    assignment_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("assignments.id", ondelete="CASCADE"), index=True
    )
    student_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id"), index=True
    )
    status: Mapped[str] = mapped_column(String(30), default="submitted")
    current_version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = _created()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class SubmissionVersion(Base):
    __tablename__ = "submission_versions"
    __table_args__ = (UniqueConstraint("submission_id", "version"),)
    id: Mapped[uuid.UUID] = _pk()
    institution_id: Mapped[uuid.UUID] = _tenant()
    submission_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("submissions.id", ondelete="CASCADE"), index=True
    )
    version: Mapped[int] = mapped_column(Integer)
    student_note: Mapped[str] = mapped_column(Text, default="")
    project_profile: Mapped[dict[str, Any]] = mapped_column(JsonType, default=dict)
    created_at: Mapped[datetime] = _created()
    finalized_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class Document(Base):
    __tablename__ = "documents"
    id: Mapped[uuid.UUID] = _pk()
    institution_id: Mapped[uuid.UUID] = _tenant()
    submission_version_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("submission_versions.id", ondelete="CASCADE"), index=True
    )
    filename: Mapped[str] = mapped_column(String(255))
    content_type: Mapped[str] = mapped_column(String(120))
    size_bytes: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64))
    storage_key: Mapped[str] = mapped_column(String(300))
    processing_status: Mapped[str] = mapped_column(String(20), default="pending")
    extraction_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    extracted_text: Mapped[str] = mapped_column(Text, default="")
    word_count: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = _created()


class DocumentChunk(Base):
    __tablename__ = "document_chunks"
    id: Mapped[uuid.UUID] = _pk()
    institution_id: Mapped[uuid.UUID] = _tenant()
    document_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("documents.id", ondelete="CASCADE"), index=True
    )
    ordinal: Mapped[int] = mapped_column(Integer)
    locator: Mapped[str] = mapped_column(String(120))
    text: Mapped[str] = mapped_column(Text)
    char_start: Mapped[int] = mapped_column(Integer)
    char_end: Mapped[int] = mapped_column(Integer)


# ---------------------------------------------------------------------------
# Interview (viva) — append-only turn log


class Interview(Base):
    __tablename__ = "interviews"
    id: Mapped[uuid.UUID] = _pk()
    institution_id: Mapped[uuid.UUID] = _tenant()
    submission_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("submissions.id", ondelete="CASCADE"), index=True
    )
    student_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"))
    state: Mapped[str] = mapped_column(String(20), default="in_progress")
    max_questions: Mapped[int] = mapped_column(Integer, default=6)
    plan: Mapped[list[dict[str, Any]]] = mapped_column(JsonType, default=list)
    summary: Mapped[dict[str, Any]] = mapped_column(JsonType, default=dict)
    provider: Mapped[str] = mapped_column(String(60), default="heuristic")
    # Video viva: device check, consent, per-question retry counters.
    media: Mapped[dict[str, Any]] = mapped_column(JsonType, default=dict)
    started_at: Mapped[datetime] = _created()
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class InterviewTurn(Base):
    __tablename__ = "interview_turns"
    __table_args__ = (UniqueConstraint("interview_id", "sequence"),)
    id: Mapped[uuid.UUID] = _pk()
    institution_id: Mapped[uuid.UUID] = _tenant()
    interview_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("interviews.id", ondelete="CASCADE"), index=True
    )
    sequence: Mapped[int] = mapped_column(Integer)
    speaker: Mapped[str] = mapped_column(String(20))
    content: Mapped[str] = mapped_column(Text)
    meta: Mapped[dict[str, Any]] = mapped_column(JsonType, default=dict)
    created_at: Mapped[datetime] = _created()


class RecordingDeletion(Base):
    """A viva recording file that was deleted, and why.

    ``interview_turns`` is append-only, so a turn keeps its ``storage_key``
    after the file is gone; this row is the record that the file was
    deleted (python -m alita.retention purge). One row per student turn;
    the row is itself append-only evidence of the deletion.
    """

    __tablename__ = "recording_deletions"
    __table_args__ = (UniqueConstraint("interview_id", "turn_sequence"),)
    id: Mapped[uuid.UUID] = _pk()
    institution_id: Mapped[uuid.UUID] = _tenant()
    interview_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("interviews.id", ondelete="CASCADE"), index=True
    )
    turn_sequence: Mapped[int] = mapped_column(Integer)
    # "retention_policy" for now; room for an erasure request later.
    reason: Mapped[str] = mapped_column(String(40), default="retention_policy")
    # The period that applied: the shorter of the policy and the notice the
    # student agreed to (alita.retention.effective_days).
    policy_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # False when the file was already gone (deleted by hand, lost storage).
    file_found: Mapped[bool] = mapped_column(Boolean, default=True)
    deleted_at: Mapped[datetime] = _created()


# ---------------------------------------------------------------------------
# Evaluation: immutable AI recommendations, separate human decisions


class EvaluationRun(Base):
    __tablename__ = "evaluation_runs"
    id: Mapped[uuid.UUID] = _pk()
    institution_id: Mapped[uuid.UUID] = _tenant()
    submission_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("submissions.id", ondelete="CASCADE"), index=True
    )
    submission_version_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("submission_versions.id")
    )
    rubric_version_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("rubric_versions.id")
    )
    interview_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("interviews.id"), nullable=True
    )
    provider: Mapped[str] = mapped_column(String(60))
    model: Mapped[str] = mapped_column(String(120))
    status: Mapped[str] = mapped_column(String(20), default="completed")
    total_recommended: Mapped[float] = mapped_column(Float, default=0)
    max_total: Mapped[float] = mapped_column(Float, default=0)
    summary: Mapped[str] = mapped_column(Text, default="")
    integrity: Mapped[dict[str, Any]] = mapped_column(JsonType, default=dict)
    created_at: Mapped[datetime] = _created()


class CriterionRecommendation(Base):
    __tablename__ = "criterion_recommendations"
    id: Mapped[uuid.UUID] = _pk()
    institution_id: Mapped[uuid.UUID] = _tenant()
    evaluation_run_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("evaluation_runs.id", ondelete="CASCADE"), index=True
    )
    criterion_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("rubric_criteria.id")
    )
    recommended_marks: Mapped[float] = mapped_column(Float)
    max_marks: Mapped[float] = mapped_column(Float)
    level: Mapped[str] = mapped_column(String(30))
    confidence: Mapped[str] = mapped_column(String(20))
    rationale: Mapped[str] = mapped_column(Text)
    evidence: Mapped[list[dict[str, Any]]] = mapped_column(JsonType, default=list)


class ScoreDecision(Base):
    """Append-only faculty decision per criterion; latest row wins."""

    __tablename__ = "score_decisions"
    id: Mapped[uuid.UUID] = _pk()
    institution_id: Mapped[uuid.UUID] = _tenant()
    submission_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("submissions.id", ondelete="CASCADE"), index=True
    )
    criterion_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("rubric_criteria.id")
    )
    evaluation_run_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("evaluation_runs.id")
    )
    reviewer_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"))
    ai_marks: Mapped[float] = mapped_column(Float)
    final_marks: Mapped[float] = mapped_column(Float)
    reason: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = _created()


class CalibrationItem(Base):
    """A submission placed in its assessment's blind calibration set.

    Faculty mark calibration items without seeing the AI's marks, its
    evidence or anyone else's marks (``blind_marks``), so the agreement
    report can compare the AI with marks it could not have anchored.
    ``how`` records whether the item was sampled at random or picked by
    hand. Append-only: the set is a record of how the sample was drawn.
    """

    __tablename__ = "calibration_items"
    __table_args__ = (UniqueConstraint("submission_id"),)
    id: Mapped[uuid.UUID] = _pk()
    institution_id: Mapped[uuid.UUID] = _tenant()
    assignment_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("assignments.id", ondelete="CASCADE"), index=True
    )
    submission_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("submissions.id", ondelete="CASCADE"), index=True
    )
    how: Mapped[str] = mapped_column(String(20))
    added_by: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"))
    created_at: Mapped[datetime] = _created()


class BlindMark(Base):
    """Append-only blind faculty mark on one criterion of a calibration item;
    the latest row per (item, criterion, reviewer) counts.

    Evidence for calibration only: never read by decisions, release or any
    student view. ``evaluation_run_id`` fixes which AI recommendation the
    mark is compared with (the latest run when the mark was given)."""

    __tablename__ = "blind_marks"
    id: Mapped[uuid.UUID] = _pk()
    institution_id: Mapped[uuid.UUID] = _tenant()
    calibration_item_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("calibration_items.id", ondelete="CASCADE"), index=True
    )
    evaluation_run_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("evaluation_runs.id")
    )
    criterion_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("rubric_criteria.id")
    )
    reviewer_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"))
    marks: Mapped[float] = mapped_column(Float)
    created_at: Mapped[datetime] = _created()


class Result(Base):
    __tablename__ = "results"
    id: Mapped[uuid.UUID] = _pk()
    institution_id: Mapped[uuid.UUID] = _tenant()
    submission_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("submissions.id", ondelete="CASCADE"), unique=True
    )
    evaluation_run_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("evaluation_runs.id")
    )
    total_marks: Mapped[float] = mapped_column(Float)
    max_marks: Mapped[float] = mapped_column(Float)
    grade: Mapped[str] = mapped_column(String(10))
    breakdown: Mapped[list[dict[str, Any]]] = mapped_column(JsonType, default=list)
    feedback: Mapped[str] = mapped_column(Text, default="")
    released_by: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"))
    released_at: Mapped[datetime] = _created()


class AuditLog(Base):
    __tablename__ = "audit_logs"
    id: Mapped[uuid.UUID] = _pk()
    institution_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid,
        ForeignKey("institutions.id", ondelete="CASCADE"),
        index=True,
        nullable=True,
    )
    actor_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id"), nullable=True
    )
    action: Mapped[str] = mapped_column(String(80))
    target_type: Mapped[str | None] = mapped_column(String(60), nullable=True)
    target_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    outcome: Mapped[str] = mapped_column(String(20), default="success")
    request_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    details: Mapped[dict[str, Any]] = mapped_column(JsonType, default=dict)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, index=True
    )


# ---------------------------------------------------------------------------
# Background work (PostgreSQL-backed queue, no extra infrastructure)


class BackgroundJob(Base):
    """One unit of slow work for ``python -m alita.worker``.

    Workers claim rows with ``SELECT ... FOR UPDATE SKIP LOCKED`` so several
    can run at once without taking the same job. ``payload`` holds ids and
    measured facts, never media bytes. Rows are kept after they finish as an
    operational record; they are not evidence (the interview turn and the
    audit log are).
    """

    __tablename__ = "background_jobs"
    id: Mapped[uuid.UUID] = _pk()
    institution_id: Mapped[uuid.UUID] = _tenant()
    kind: Mapped[str] = mapped_column(String(60))
    payload: Mapped[dict[str, Any]] = mapped_column(JsonType, default=dict)
    # queued -> running -> done | failed (running -> queued again on retry)
    status: Mapped[str] = mapped_column(String(20), default="queued")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3)
    run_after: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    locked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    locked_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = _created()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )
    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


Index("ix_background_jobs_claim", BackgroundJob.status, BackgroundJob.run_after)


# ---------------------------------------------------------------------------
# Tenant-consistent references
#
# Every reference from one tenant-owned row to another also goes through a
# composite foreign key on (institution_id, id). The database then refuses a
# row that points at another institution's record, even if application code
# has a bug. The single-column keys above stay as they are: they carry the
# ON DELETE behaviour; the composite keys only check tenancy.
# References to users stay single-column because users are global.

TENANT_REFERENCES: tuple[tuple[str, str, str], ...] = (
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
    ("recording_deletions", "interview_id", "interviews"),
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
    ("external_identities", "provider_id", "identity_providers"),
    ("oidc_login_states", "provider_id", "identity_providers"),
    ("criterion_learning_goals", "criterion_id", "rubric_criteria"),
    ("criterion_learning_goals", "goal_id", "learning_goals"),
    ("calibration_items", "assignment_id", "assignments"),
    ("calibration_items", "submission_id", "submissions"),
    ("blind_marks", "calibration_item_id", "calibration_items"),
    ("blind_marks", "evaluation_run_id", "evaluation_runs"),
    ("blind_marks", "criterion_id", "rubric_criteria"),
    ("viva_accommodations", "course_id", "organization_units"),
)


def tenant_key_name(parent: str) -> str:
    return f"uq_{parent}_tenant_id"


def tenant_fk_name(child: str, column: str) -> str:
    return f"fk_{child}_{column}_tenant"


def _add_tenant_constraints() -> None:
    tables = Base.metadata.tables
    for parent in sorted({p for _, _, p in TENANT_REFERENCES}):
        tables[parent].append_constraint(
            UniqueConstraint("institution_id", "id", name=tenant_key_name(parent))
        )
    for child, column, parent in TENANT_REFERENCES:
        tables[child].append_constraint(
            ForeignKeyConstraint(
                ["institution_id", column],
                [f"{parent}.institution_id", f"{parent}.id"],
                name=tenant_fk_name(child, column),
            )
        )


_add_tenant_constraints()
