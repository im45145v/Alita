import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from alita import rls
from alita.database import get_db
from alita.models import AuthSession, Institution, Membership, User
from alita.permissions import Perm, permissions_for
from alita.security import hash_token

SESSION_COOKIE = "alita_session"
CSRF_HEADER = "x-alita-csrf"


@dataclass(frozen=True)
class Principal:
    user: User
    institution: Institution
    roles: tuple[str, ...]
    permissions: frozenset[Perm]
    session_id: uuid.UUID

    @property
    def user_id(self) -> uuid.UUID:
        return self.user.id

    @property
    def institution_id(self) -> uuid.UUID:
        return self.institution.id

    def can(self, perm: Perm) -> bool:
        return perm in self.permissions


DbSession = Annotated[Session, Depends(get_db)]


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def get_principal(request: Request, db: DbSession) -> Principal:
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not signed in")
    token_hash = hash_token(token)
    # Under row-level security only the session row whose hash we present
    # is visible until the institution is known.
    rls.bind(db, session_token_hash=token_hash)
    session = db.scalar(select(AuthSession).where(AuthSession.token_hash == token_hash))
    now = datetime.now(UTC)
    if (
        session is None
        or session.revoked_at is not None
        or _aware(session.expires_at) <= now
    ):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Session expired")
    # Every later query in this request is scoped to the session's
    # institution (and this person, for their own memberships elsewhere).
    rls.bind(db, institution_id=session.institution_id, user_id=session.user_id)
    # Mutating requests must carry a custom header; browsers cannot send it
    # cross-site without a CORS pre-flight we do not allow (CSRF defence in
    # addition to the SameSite=Lax cookie).
    if request.method not in {"GET", "HEAD", "OPTIONS"} and (
        request.headers.get(CSRF_HEADER) != "1"
    ):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Missing CSRF header")
    user = db.get(User, session.user_id)
    institution = db.get(Institution, session.institution_id)
    if user is None or user.status != "active" or institution is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Account inactive")
    roles = tuple(
        db.scalars(
            select(Membership.role_code).where(
                Membership.user_id == user.id,
                Membership.institution_id == institution.id,
                Membership.status == "active",
            )
        )
    )
    if not roles:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "No active membership")
    return Principal(
        user=user,
        institution=institution,
        roles=roles,
        permissions=permissions_for(list(roles)),
        session_id=session.id,
    )


CurrentPrincipal = Annotated[Principal, Depends(get_principal)]


def require(perm: Perm) -> Callable[[Principal], Principal]:
    def dependency(principal: CurrentPrincipal) -> Principal:
        if not principal.can(perm):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Not permitted")
        return principal

    return dependency


def not_found() -> HTTPException:
    # Same response for "missing" and "not yours" to avoid enumeration.
    return HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
