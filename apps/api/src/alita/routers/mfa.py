"""Two-step sign-in endpoints (see alita.mfa for the design).

* ``POST /verify`` finishes a password sign-in with a code or a recovery
  code, using the challenge cookie the login set.
* ``/enrol/start`` and ``/enrol/confirm`` work for a signed-in person, or
  for an admin whose login returned ``mfa_enrol``: that challenge can do
  nothing but set up the app, and confirming it opens the session.
* ``GET ""``, ``/recovery-codes``, ``/replace`` (new phone, with
  ``/replace/confirm`` and ``/replace/cancel``) and ``/disable`` need a
  session. While moving phones the old factor stays confirmed and required;
  the new secret only replaces it once a code from it is confirmed.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field

from alita import audit, mfa, rls, sign_in_policy, throttle, totp
from alita.deps import CSRF_HEADER, CurrentPrincipal, DbSession, get_principal
from alita.models import MfaChallenge, User
from alita.routers.auth import first_membership, start_session

router = APIRouter(prefix="/api/v1/auth/mfa", tags=["auth"])

STEP_EXPIRED = "This sign-in step has expired. Sign in again."
WRONG_CODE = "That code did not work. Check your authenticator app and try again."
THROTTLED = "Too many attempts. Try again later."
NO_STORE = {"Cache-Control": "no-store"}


class CodeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: str = Field(min_length=1, max_length=20)


class VerifyBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: str | None = Field(default=None, max_length=20)
    recovery_code: str | None = Field(default=None, max_length=40)


@dataclass
class Person:
    """Who is acting: from a session, or from a sign-in challenge."""

    user: User
    institution_id: uuid.UUID
    challenge: MfaChallenge | None


def _client(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _request_id(request: Request) -> str | None:
    return getattr(request.state, "request_id", None)


def _check_csrf(request: Request) -> None:
    if request.headers.get(CSRF_HEADER) != "1":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Missing CSRF header")


def _from_challenge(request: Request, db: DbSession, purpose: str) -> Person | None:
    row = mfa.find_challenge(db, request.cookies.get(mfa.CHALLENGE_COOKIE), purpose)
    if row is None:
        return None
    user = db.get(User, row.user_id)
    if user is None or user.status != "active":
        return None
    # The same institution the password step chose: never one that now
    # requires its own sign-in for this email.
    blocked = sign_in_policy.blocking_institution(db, user.email)
    membership = first_membership(db, user.id, blocked[0].id if blocked else None)
    if membership is None:
        return None
    rls.bind(db, institution_id=membership.institution_id)
    return Person(user, membership.institution_id, row)


def _enroller(request: Request, db: DbSession) -> Person:
    _check_csrf(request)
    person = _from_challenge(request, db, mfa.ENROL)
    if person is not None:
        return person
    principal = get_principal(request, db)
    return Person(principal.user, principal.institution_id, None)


def _guard_throttle(db: DbSession, request: Request, person: Person) -> None:
    rule = throttle.blocked(db, person.user.email, _client(request))
    if rule:
        audit.record(
            db,
            institution_id=person.institution_id,
            actor_id=person.user.id,
            action="auth.mfa_throttled",
            outcome="denied",
            details={"rule": rule},
            request_id=_request_id(request),
        )
        db.commit()
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, THROTTLED)


def _claim_attempt(db: DbSession, person: Person) -> None:
    """For a sign-in challenge, count this try before the code is checked
    (see mfa.claim_attempt); a session holder is limited by the throttle."""
    if person.challenge is not None and not mfa.claim_attempt(db, person.challenge):
        db.rollback()
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, STEP_EXPIRED)


def _fail(
    db: DbSession,
    request: Request,
    person: Person,
    action: str,
    status_code: int,
    message: str = WRONG_CODE,
) -> HTTPException:
    """Count a wrong code (throttle and challenge), audit it, commit."""
    throttle.record(db, person.user.email, _client(request), succeeded=False)
    audit.record(
        db,
        institution_id=person.institution_id,
        actor_id=person.user.id,
        action=action,
        outcome="failure",
        request_id=_request_id(request),
    )
    db.commit()
    return HTTPException(status_code, message)


def _finish_sign_in(
    db: DbSession,
    request: Request,
    response: Response,
    person: Person,
    second_step: str,
) -> None:
    """Spend the challenge and open the session. The caller commits."""
    assert person.challenge is not None
    if not mfa.spend_challenge(db, person.challenge):
        db.rollback()
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, STEP_EXPIRED)
    throttle.record(db, person.user.email, _client(request), succeeded=True)
    start_session(db, request, response, person.user.id, person.institution_id)
    audit.record(
        db,
        institution_id=person.institution_id,
        actor_id=person.user.id,
        action="auth.login",
        details={"second_step": second_step},
        request_id=_request_id(request),
    )
    mfa.clear_challenge_cookie(response)


@router.post("/verify")
def verify(
    body: VerifyBody, request: Request, response: Response, db: DbSession
) -> dict[str, bool]:
    _check_csrf(request)
    person = _from_challenge(request, db, mfa.CODE)
    if person is None:
        audit.record(
            db,
            institution_id=None,
            actor_id=None,
            action="auth.mfa_verify",
            outcome="failure",
            details={"reason": "no_challenge"},
            request_id=_request_id(request),
        )
        db.commit()
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, STEP_EXPIRED)
    if not (body.code or body.recovery_code):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Enter a code.")
    _guard_throttle(db, request, person)
    _claim_attempt(db, person)
    factor = mfa.confirmed_factor(db, person.user.id)
    if body.recovery_code:
        ok = factor is not None and mfa.accept_recovery_code(
            db, person.user.id, body.recovery_code
        )
        second_step = "recovery_code"
    else:
        ok = factor is not None and mfa.accept_code(db, factor, body.code or "")
        second_step = "totp"
    if not ok:
        raise _fail(db, request, person, "auth.mfa_verify", 401)
    _finish_sign_in(db, request, response, person, second_step)
    if second_step == "recovery_code":
        audit.record(
            db,
            institution_id=person.institution_id,
            actor_id=person.user.id,
            action="auth.mfa_recovery_code_used",
            target_type="user",
            target_id=person.user.id,
            details={"remaining": mfa.recovery_codes_left(db, person.user.id)},
            request_id=_request_id(request),
        )
    db.commit()
    return {"ok": True}


@router.get("")
def status_(principal: CurrentPrincipal, db: DbSession) -> dict[str, Any]:
    factor = mfa.factor_for(db, principal.user_id)
    enabled = factor is not None and factor.confirmed_at is not None
    return {
        "enabled": enabled,
        "pending": factor is not None and not enabled,
        "moving": factor is not None and enabled and mfa.replacement_pending(factor),
        "required": mfa.required_for(db, principal.user_id),
        "password_sign_in": principal.user.password_hash is not None,
        "recovery_codes_left": (
            mfa.recovery_codes_left(db, principal.user_id) if enabled else 0
        ),
    }


@router.post("/enrol/start")
def enrol_start(request: Request, response: Response, db: DbSession) -> dict[str, str]:
    person = _enroller(request, db)
    if person.user.password_hash is None:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "You sign in through your institution, which looks after two-step "
            "sign-in for your account.",
        )
    if mfa.confirmed_factor(db, person.user.id) is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Two-step sign-in is already on.")
    secret = mfa.start_enrolment(db, person.user.id)
    audit.record(
        db,
        institution_id=person.institution_id,
        actor_id=person.user.id,
        action="auth.mfa_enrolment_started",
        target_type="user",
        target_id=person.user.id,
        request_id=_request_id(request),
    )
    db.commit()
    response.headers.update(NO_STORE)
    return {
        "secret": secret,
        "otpauth_uri": totp.provisioning_uri(secret, person.user.email),
        "account": person.user.email,
        "issuer": totp.ISSUER,
    }


@router.post("/enrol/confirm")
def enrol_confirm(
    body: CodeBody, request: Request, response: Response, db: DbSession
) -> dict[str, Any]:
    person = _enroller(request, db)
    factor = mfa.factor_for(db, person.user.id)
    if factor is None or factor.confirmed_at is not None:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Start setting up two-step sign-in first."
        )
    _guard_throttle(db, request, person)
    _claim_attempt(db, person)
    if not mfa.accept_code(db, factor, body.code):
        raise _fail(
            db,
            request,
            person,
            "auth.mfa_enrol",
            401 if person.challenge else 400,
        )
    factor.confirmed_at = mfa.now()
    codes = mfa.new_recovery_codes(db, person.user.id)
    audit.record(
        db,
        institution_id=person.institution_id,
        actor_id=person.user.id,
        action="auth.mfa_enabled",
        target_type="user",
        target_id=person.user.id,
        request_id=_request_id(request),
    )
    signed_in = person.challenge is not None
    if signed_in:
        _finish_sign_in(db, request, response, person, "enrolled")
    db.commit()
    response.headers.update(NO_STORE)
    return {"recovery_codes": codes, "signed_in": signed_in}


def _signed_in_with_factor(
    principal: CurrentPrincipal, request: Request, db: DbSession, body: CodeBody
) -> Person:
    """A session holder proving they still have the app (current code)."""
    person = Person(principal.user, principal.institution_id, None)
    factor = mfa.confirmed_factor(db, principal.user_id)
    if factor is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Two-step sign-in is not on.")
    _guard_throttle(db, request, person)
    if not mfa.accept_code(db, factor, body.code):
        raise _fail(db, request, person, "auth.mfa_code_check", 400)
    return person


@router.post("/recovery-codes")
def new_recovery_codes(
    body: CodeBody,
    principal: CurrentPrincipal,
    request: Request,
    response: Response,
    db: DbSession,
) -> dict[str, list[str]]:
    person = _signed_in_with_factor(principal, request, db, body)
    codes = mfa.new_recovery_codes(db, person.user.id)
    audit.record(
        db,
        institution_id=person.institution_id,
        actor_id=person.user.id,
        action="auth.mfa_recovery_codes_replaced",
        target_type="user",
        target_id=person.user.id,
        request_id=_request_id(request),
    )
    db.commit()
    response.headers.update(NO_STORE)
    return {"recovery_codes": codes}


@router.post("/replace")
def replace(
    body: VerifyBody,
    principal: CurrentPrincipal,
    request: Request,
    response: Response,
    db: DbSession,
) -> dict[str, str]:
    """Move to a new phone: prove the old factor (a current code, or a
    recovery code if the phone is lost), then get a new secret to set up.
    The old factor and recovery codes keep working, and stay required at
    sign-in, until ``/replace/confirm`` checks a code from the new app; the
    new secret expires unconfirmed after ``mfa.REPLACE_TTL``."""
    person = Person(principal.user, principal.institution_id, None)
    factor = mfa.confirmed_factor(db, principal.user_id)
    if factor is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Two-step sign-in is not on.")
    if not (body.code or body.recovery_code):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Enter a code.")
    _guard_throttle(db, request, person)
    ok = (
        mfa.accept_recovery_code(db, principal.user_id, body.recovery_code)
        if body.recovery_code
        else mfa.accept_code(db, factor, body.code or "")
    )
    if not ok:
        raise _fail(db, request, person, "auth.mfa_code_check", 400)
    secret = mfa.start_replacement(factor)
    audit.record(
        db,
        institution_id=person.institution_id,
        actor_id=person.user.id,
        action="auth.mfa_replace_started",
        target_type="user",
        target_id=person.user.id,
        details={"proof": "recovery_code" if body.recovery_code else "totp"},
        request_id=_request_id(request),
    )
    db.commit()
    response.headers.update(NO_STORE)
    return {
        "secret": secret,
        "otpauth_uri": totp.provisioning_uri(secret, person.user.email),
        "account": person.user.email,
        "issuer": totp.ISSUER,
    }


@router.post("/replace/confirm")
def replace_confirm(
    body: CodeBody,
    principal: CurrentPrincipal,
    request: Request,
    response: Response,
    db: DbSession,
) -> dict[str, Any]:
    """Finish moving: a code from the new app swaps it in, the old app's
    codes stop working, and the recovery codes are replaced."""
    person = Person(principal.user, principal.institution_id, None)
    factor = mfa.confirmed_factor(db, principal.user_id)
    if factor is None or factor.pending_secret is None:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Start moving to a new phone first."
        )
    if not mfa.replacement_pending(factor):
        mfa.cancel_replacement(factor)
        db.commit()
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Setting up the new phone took too long. Your current app still "
            "works. Start again.",
        )
    _guard_throttle(db, request, person)
    if not mfa.confirm_replacement(db, factor, body.code):
        raise _fail(db, request, person, "auth.mfa_replace", 400)
    codes = mfa.new_recovery_codes(db, person.user.id)
    audit.record(
        db,
        institution_id=person.institution_id,
        actor_id=person.user.id,
        action="auth.mfa_replaced",
        target_type="user",
        target_id=person.user.id,
        request_id=_request_id(request),
    )
    db.commit()
    response.headers.update(NO_STORE)
    return {"recovery_codes": codes, "signed_in": False}


@router.post("/replace/cancel")
def replace_cancel(
    principal: CurrentPrincipal, request: Request, db: DbSession
) -> dict[str, bool]:
    """Drop an unconfirmed new phone; the current app stays as it is."""
    factor = mfa.confirmed_factor(db, principal.user_id)
    if factor is not None and factor.pending_secret is not None:
        mfa.cancel_replacement(factor)
        audit.record(
            db,
            institution_id=principal.institution_id,
            actor_id=principal.user_id,
            action="auth.mfa_replace_cancelled",
            target_type="user",
            target_id=principal.user_id,
            request_id=_request_id(request),
        )
        db.commit()
    return {"ok": True}


@router.post("/disable")
def disable(
    body: CodeBody, principal: CurrentPrincipal, request: Request, db: DbSession
) -> dict[str, bool]:
    if mfa.required_for(db, principal.user_id):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Two-step sign-in is required for your role, so it can't be turned off.",
        )
    person = _signed_in_with_factor(principal, request, db, body)
    mfa.remove(db, person.user.id)
    audit.record(
        db,
        institution_id=person.institution_id,
        actor_id=person.user.id,
        action="auth.mfa_disabled",
        target_type="user",
        target_id=person.user.id,
        request_id=_request_id(request),
    )
    db.commit()
    return {"ok": True}
