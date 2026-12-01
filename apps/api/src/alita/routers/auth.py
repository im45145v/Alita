import time
from collections import defaultdict, deque
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from alita import audit
from alita.config import settings
from alita.deps import SESSION_COOKIE, CurrentPrincipal, DbSession
from alita.models import AuthSession, Institution, Membership, User
from alita.permissions import ROLE_LABELS
from alita.security import DUMMY_HASH, hash_token, new_session_token, verify_password

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])

_FAILURES: dict[str, deque[float]] = defaultdict(deque)
_WINDOW_SECONDS = 15 * 60
_MAX_FAILURES = 8
# Per-account cap across all IPs (stops distributed guessing of one account).
_MAX_ACCOUNT_FAILURES = 20


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=200)


def _throttled(key: str, limit: int = _MAX_FAILURES) -> bool:
    window = _FAILURES[key]
    cutoff = time.monotonic() - _WINDOW_SECONDS
    while window and window[0] < cutoff:
        window.popleft()
    return len(window) >= limit


def me_payload(principal: CurrentPrincipal, db: DbSession) -> dict[str, Any]:
    memberships = db.execute(
        select(Institution.id, Institution.name, Membership.role_code)
        .join(Membership, Membership.institution_id == Institution.id)
        .where(Membership.user_id == principal.user_id, Membership.status == "active")
    ).all()
    return {
        "user": {
            "id": str(principal.user.id),
            "email": principal.user.email,
            "display_name": principal.user.display_name,
        },
        "institution": {
            "id": str(principal.institution.id),
            "name": principal.institution.name,
            "slug": principal.institution.slug,
            "configuration": principal.institution.configuration,
        },
        "roles": list(principal.roles),
        "role_labels": [ROLE_LABELS.get(r, r) for r in principal.roles],
        "permissions": sorted(p.value for p in principal.permissions),
        "memberships": [
            {"institution_id": str(i), "institution": n, "role": r}
            for i, n, r in memberships
        ],
    }


@router.post("/login")
def login(
    body: LoginRequest, request: Request, response: Response, db: DbSession
) -> dict[str, Any]:
    email = body.email.strip().lower()
    client = request.client.host if request.client else "unknown"
    key = f"{email}|{client}"
    account_key = f"account|{email}"
    if _throttled(key) or _throttled(account_key, _MAX_ACCOUNT_FAILURES):
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS, "Too many attempts. Try again later."
        )
    user = db.scalar(select(User).where(User.email == email))
    valid = verify_password(body.password, user.password_hash if user else DUMMY_HASH)
    membership = (
        db.scalar(
            select(Membership)
            .where(Membership.user_id == user.id, Membership.status == "active")
            .order_by(Membership.created_at)
            .limit(1)
        )
        if user and valid
        else None
    )
    if user is None or not valid or user.status != "active" or membership is None:
        _FAILURES[key].append(time.monotonic())
        _FAILURES[account_key].append(time.monotonic())
        audit.record(
            db,
            institution_id=None,
            actor_id=user.id if user else None,
            action="auth.login",
            outcome="failure",
            request_id=getattr(request.state, "request_id", None),
        )
        db.commit()
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid email or password")
    _FAILURES.pop(key, None)
    token = new_session_token()
    expires = datetime.now(UTC) + timedelta(hours=settings.session_ttl_hours)
    db.add(
        AuthSession(
            user_id=user.id,
            institution_id=membership.institution_id,
            token_hash=hash_token(token),
            expires_at=expires,
            user_agent=(request.headers.get("user-agent") or "")[:300],
        )
    )
    audit.record(
        db,
        institution_id=membership.institution_id,
        actor_id=user.id,
        action="auth.login",
        request_id=getattr(request.state, "request_id", None),
    )
    db.commit()
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=settings.session_ttl_hours * 3600,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
    )
    return {"ok": True}


@router.post("/logout")
def logout(
    principal: CurrentPrincipal, request: Request, response: Response, db: DbSession
) -> dict[str, bool]:
    session = db.get(AuthSession, principal.session_id)
    if session is not None:
        session.revoked_at = datetime.now(UTC)
    audit.record(
        db,
        institution_id=principal.institution_id,
        actor_id=principal.user_id,
        action="auth.logout",
        request_id=getattr(request.state, "request_id", None),
    )
    db.commit()
    response.delete_cookie(SESSION_COOKIE, path="/")
    return {"ok": True}


@router.get("/me")
def me(principal: CurrentPrincipal, db: DbSession) -> dict[str, Any]:
    return me_payload(principal, db)
