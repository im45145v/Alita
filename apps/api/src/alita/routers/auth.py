import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, NoReturn

from fastapi import APIRouter, HTTPException, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from alita import audit, mfa, oidc, rls, roster, sign_in_policy, throttle
from alita.config import settings
from alita.deps import SESSION_COOKIE, CurrentPrincipal, DbSession
from alita.models import (
    AccountSetupToken,
    AuthSession,
    IdentityProvider,
    Institution,
    Membership,
    User,
)
from alita.permissions import ROLE_LABELS
from alita.security import (
    DUMMY_HASH,
    hash_password,
    hash_token,
    new_session_token,
    verify_password,
)

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=200)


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
        "two_step": {
            "enabled": mfa.confirmed_factor(db, principal.user_id) is not None,
            "required": mfa.required_for(db, principal.user_id),
            "password_sign_in": principal.user.password_hash is not None,
        },
    }


def first_membership(
    db: DbSession, user_id: uuid.UUID, blocked_id: uuid.UUID | None
) -> Membership | None:
    """The institution a password sign-in opens: the oldest active
    membership, never in ``blocked_id``, the institution that requires its
    own sign-in for this person's email (sign_in_policy). The caller has
    bound the person (row-level security)."""
    allowed = select(Membership).where(
        Membership.user_id == user_id, Membership.status == "active"
    )
    if blocked_id is not None:
        # A password never opens a session in an institution that requires
        # its own sign-in for this email; another institution the person
        # belongs to may still allow it.
        allowed = allowed.where(Membership.institution_id != blocked_id)
    return db.scalar(allowed.order_by(Membership.created_at).limit(1))


@router.post("/login")
def login(
    body: LoginRequest, request: Request, response: Response, db: DbSession
) -> dict[str, Any]:
    email = body.email.strip().lower()
    client = request.client.host if request.client else "unknown"
    rule = throttle.blocked(db, email, client)
    if rule:
        audit.record(
            db,
            institution_id=None,
            actor_id=None,
            action="auth.login_throttled",
            outcome="denied",
            details={"rule": rule},
            request_id=getattr(request.state, "request_id", None),
        )
        db.commit()
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS, "Too many attempts. Try again later."
        )
    # Looked up for every attempt, before the password is checked, so the
    # work done does not depend on whether the account exists.
    blocked = sign_in_policy.blocking_institution(db, email)
    user = db.scalar(select(User).where(User.email == email))
    valid = verify_password(body.password, user.password_hash if user else DUMMY_HASH)
    if user and valid:
        # The password is proven: this person may see their own memberships
        # in every institution (row-level security), nothing else yet.
        rls.bind(db, user_id=user.id)
    membership = (
        first_membership(db, user.id, blocked[0].id if blocked else None)
        if user and valid
        else None
    )
    if user is None or not valid or user.status != "active" or membership is None:
        if blocked is not None:
            _refuse_password(db, request, email, client, user, *blocked)
        throttle.record(db, email, client, succeeded=False)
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
    rls.bind(db, institution_id=membership.institution_id)
    factor = mfa.confirmed_factor(db, user.id)
    if factor is not None or mfa.required_for(db, user.id):
        # The password is right but it is not enough: no session yet, only a
        # short-lived challenge for the code (or, for an admin without an
        # app, for setting one up). Nothing is recorded as a successful
        # sign-in in the throttle until the second step passes, so wrong
        # codes keep counting against this email and address.
        purpose = mfa.CODE if factor is not None else mfa.ENROL
        mfa.set_challenge_cookie(
            response, mfa.open_challenge(db, user.id, purpose), purpose
        )
        audit.record(
            db,
            institution_id=membership.institution_id,
            actor_id=user.id,
            action="auth.mfa_challenge",
            details={"step": purpose},
            request_id=getattr(request.state, "request_id", None),
        )
        db.commit()
        return {"ok": False, "next": f"mfa_{purpose}"}
    throttle.record(db, email, client, succeeded=True)
    start_session(db, request, response, user.id, membership.institution_id)
    audit.record(
        db,
        institution_id=membership.institution_id,
        actor_id=user.id,
        action="auth.login",
        request_id=getattr(request.state, "request_id", None),
    )
    db.commit()
    return {"ok": True}


def _refuse_password(
    db: DbSession,
    request: Request,
    email: str,
    client: str,
    user: User | None,
    institution: Institution,
    provider: IdentityProvider,
) -> NoReturn:
    """Refuse a password sign-in for an email whose institution requires its
    own sign-in. The answer is the same for every email in the domain,
    whether or not the account exists or the password was right, so it
    reveals neither."""
    throttle.record(db, email, client, succeeded=False)
    # The refusal is audited in the institution that owns the policy.
    rls.bind(db, institution_id=institution.id)
    member = (
        db.scalar(
            select(Membership.id).where(
                Membership.user_id == user.id,
                Membership.institution_id == institution.id,
            )
        )
        if user
        else None
    )
    audit.record(
        db,
        institution_id=institution.id,
        actor_id=user.id if user and member else None,
        action="auth.password_login_refused",
        outcome="denied",
        details={"reason": "sso_only", "provider": provider.slug},
        request_id=getattr(request.state, "request_id", None),
    )
    db.commit()
    raise HTTPException(
        status.HTTP_403_FORBIDDEN,
        {
            "code": "sso_required",
            "message": sign_in_policy.SSO_REQUIRED,
            "provider": provider.slug,
            "display_name": provider.display_name,
        },
    )


def start_session(
    db: DbSession,
    request: Request,
    response: Response,
    user_id: uuid.UUID,
    institution_id: uuid.UUID,
) -> None:
    """Add a session row and set its cookie. The caller commits."""
    token = new_session_token()
    expires = datetime.now(UTC) + timedelta(hours=settings.session_ttl_hours)
    db.add(
        AuthSession(
            user_id=user_id,
            institution_id=institution_id,
            token_hash=hash_token(token),
            expires_at=expires,
            user_agent=(request.headers.get("user-agent") or "")[:300],
        )
    )
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=settings.session_ttl_hours * 3600,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
    )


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


# Failed setup-link attempts are counted in the login throttle table under a
# reserved key that no real email can take (it has no "@"). Tokens carry 256
# bits, so this only slows scripted noise; the limit is generous because a
# whole hostel can share one address.
SETUP_THROTTLE_KEY = "(account-setup)"
SETUP_FAILURE_LIMIT = 50
MIN_PASSWORD = 10
LINK_UNUSABLE = (
    "This setup link has expired or was already used. Ask your institution's "
    "Alita admin for a new one."
)


class SetupCheck(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: str = Field(min_length=1, max_length=200)


class SetupPassword(SetupCheck):
    password: str = Field(min_length=MIN_PASSWORD, max_length=200)


def _setup_target(
    body: SetupCheck, request: Request, db: DbSession
) -> tuple[Any, User, Institution]:
    client = request.client.host if request.client else "unknown"
    if throttle.pair_failures(db, SETUP_THROTTLE_KEY, client) >= SETUP_FAILURE_LIMIT:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS, "Too many attempts. Try again later."
        )
    row = roster.find_token(db, body.token)
    if row is not None:
        # Holding the link proves who it is for: scope to that person and
        # the institution that issued it.
        rls.bind(db, institution_id=row.institution_id, user_id=row.user_id)
    user = db.get(User, row.user_id) if row else None
    institution = db.get(Institution, row.institution_id) if row else None
    member = (
        db.scalar(
            select(Membership.id).where(
                Membership.user_id == row.user_id,
                Membership.institution_id == row.institution_id,
                Membership.status == "active",
            )
        )
        if row
        else None
    )
    if (
        row is None
        or user is None
        or institution is None
        or member is None
        or user.status != "active"
        or user.password_hash is not None
        or oidc.linked_users(db, [user.id])
    ):
        throttle.record(db, SETUP_THROTTLE_KEY, client, succeeded=False)
        db.commit()
        raise HTTPException(status.HTTP_410_GONE, LINK_UNUSABLE)
    if sign_in_policy.covered_in(db, institution, user.email):
        # Issued before the institution turned on "institution account
        # only". Holding the link proves whose it is, so say why.
        audit.record(
            db,
            institution_id=row.institution_id,
            actor_id=None,
            action="account.setup_refused",
            outcome="denied",
            target_type="user",
            target_id=user.id,
            details={"reason": "sso_only"},
            request_id=getattr(request.state, "request_id", None),
        )
        db.commit()
        raise HTTPException(status.HTTP_410_GONE, sign_in_policy.SETUP_LINK_OFF)
    return row, user, institution


@router.post("/setup-password/check")
def setup_check(body: SetupCheck, request: Request, db: DbSession) -> dict[str, str]:
    """Tell the setup page whose account the link is for (no session needed)."""
    _, user, institution = _setup_target(body, request, db)
    return {
        "email": user.email,
        "display_name": user.display_name,
        "institution": institution.name,
    }


@router.post("/setup-password")
def setup_password(
    body: SetupPassword, request: Request, db: DbSession
) -> dict[str, bool]:
    """Set the first password with a one-time link. The person then signs in
    as usual; the link can't be used again."""
    row, user, _ = _setup_target(body, request, db)
    if body.password.strip().lower() == user.email:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Choose a password that isn't your email address.",
        )
    when = roster.now()
    user.password_hash = hash_password(body.password)
    row.used_at = when
    # Any other outstanding link for this person dies with this one.
    for other in db.scalars(
        select(AccountSetupToken).where(
            AccountSetupToken.user_id == user.id,
            AccountSetupToken.id != row.id,
            AccountSetupToken.used_at.is_(None),
            AccountSetupToken.revoked_at.is_(None),
        )
    ):
        other.revoked_at = when
    audit.record(
        db,
        institution_id=row.institution_id,
        actor_id=user.id,
        action="account.setup_completed",
        target_type="user",
        target_id=user.id,
        request_id=getattr(request.state, "request_id", None),
    )
    db.commit()
    return {"ok": True}
