"""Institution sign-in (OpenID Connect). See ``alita.oidc`` for the checks."""

from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from alita import audit, oidc
from alita.config import settings
from alita.deps import DbSession
from alita.models import IdentityProvider
from alita.routers.auth import start_session

router = APIRouter(prefix="/api/v1/auth/oidc", tags=["auth"])


class Discover(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(min_length=3, max_length=254)


@router.post("/discover")
def discover(body: Discover, db: DbSession) -> dict[str, Any]:
    """Which institution sign-in, if any, covers this email's domain. Says
    nothing about whether the person has an account."""
    provider = oidc.provider_for_email(db, body.email)
    if provider is None:
        return {"available": False}
    return {
        "available": True,
        "provider": provider.slug,
        "display_name": provider.display_name,
    }


def _to_web(path: str) -> RedirectResponse:
    return RedirectResponse(f"{settings.web_base_url}/#{path}", status_code=303)


def _failed(code: str) -> RedirectResponse:
    response = _to_web(f"/login?sso={quote(code)}")
    response.delete_cookie(oidc.BROWSER_COOKIE, path=oidc.COOKIE_PATH)
    return response


@router.get("/{slug}/start")
def start(
    slug: str, request: Request, db: DbSession, login_hint: str | None = None
) -> RedirectResponse:
    provider = db.scalar(
        select(IdentityProvider).where(
            IdentityProvider.slug == slug, IdentityProvider.enabled.is_(True)
        )
    )
    if provider is None:
        return _failed("unknown_provider")
    try:
        location, browser = oidc.start(
            db, provider, (login_hint or "").strip().lower()[:254] or None
        )
    except oidc.SignInError as exc:
        db.rollback()
        audit.record(
            db,
            institution_id=provider.institution_id,
            actor_id=None,
            action="auth.sso_login",
            outcome="failure",
            details={"provider": provider.slug, "reason": exc.detail},
            request_id=getattr(request.state, "request_id", None),
        )
        db.commit()
        return _failed(exc.code)
    db.commit()
    response = RedirectResponse(location, status_code=303)
    response.set_cookie(
        oidc.BROWSER_COOKIE,
        browser,
        max_age=int(oidc.STATE_TTL.total_seconds()),
        httponly=True,
        secure=settings.cookie_secure,
        # Lax still sends the cookie on the provider's top-level redirect
        # back to the callback.
        samesite="lax",
        path=oidc.COOKIE_PATH,
    )
    return response


@router.get("/callback")
def callback(
    request: Request,
    db: DbSession,
    state: str | None = None,
    code: str | None = None,
    error: str | None = None,
) -> RedirectResponse:
    request_id = getattr(request.state, "request_id", None)
    if not state:
        return _failed("expired")
    try:
        row, provider = oidc.take_state(
            db, state[:500], request.cookies.get(oidc.BROWSER_COOKIE)
        )
    except oidc.SignInError as exc:
        db.rollback()
        return _failed(exc.code)
    # The attempt is spent whatever happens next.
    db.commit()
    try:
        if error or not code:
            raise oidc.SignInError(
                "cancelled", f"provider returned {(error or 'no code')[:80]}"
            )
        claims = oidc.exchange(provider, row, code[:2000])
        user, new_link = oidc.resolve_user(db, provider, claims)
    except oidc.SignInError as exc:
        db.rollback()
        audit.record(
            db,
            institution_id=provider.institution_id,
            actor_id=None,
            action="auth.sso_login",
            outcome="failure",
            details={"provider": provider.slug, "reason": exc.detail},
            request_id=request_id,
        )
        db.commit()
        return _failed(exc.code)
    response = _to_web("/")
    response.delete_cookie(oidc.BROWSER_COOKIE, path=oidc.COOKIE_PATH)
    start_session(db, request, response, user.id, provider.institution_id)
    if new_link:
        audit.record(
            db,
            institution_id=provider.institution_id,
            actor_id=user.id,
            action="auth.sso_linked",
            target_type="user",
            target_id=user.id,
            details={"provider": provider.slug},
            request_id=request_id,
        )
    audit.record(
        db,
        institution_id=provider.institution_id,
        actor_id=user.id,
        action="auth.sso_login",
        details={"provider": provider.slug},
        request_id=request_id,
    )
    db.commit()
    return response
