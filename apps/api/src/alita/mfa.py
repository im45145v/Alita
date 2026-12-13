"""Two-step sign-in for password accounts: the authenticator-app factor,
recovery codes and the short-lived challenge between a correct password and
a full session.

Who must use it: anyone with an institution-wide permission
(``permissions.TWO_STEP_REQUIRED_PERMISSIONS``) in any of their active
memberships. Everyone else may turn it on. People who sign in through their
institution's OpenID Connect provider never see it; that provider decides
how many factors they need. Outside production the seeded demo accounts
(``alita.demo.DEMO_ACCOUNT_EMAILS``) are exempt unless
``DEMO_REQUIRE_TWO_STEP`` is set, so a local demo needs no authenticator app.

Storing the secret. A TOTP secret must be readable by the server to check a
code, so it can't be hashed like a password. Alita has no key management
service, so:

* with ``MFA_SECRET_KEY`` set (base64 of 32 random bytes, see
  ``decode_key``), the secret is encrypted with AES-256-GCM from the
  ``cryptography`` package: a random 96-bit nonce per secret, and the
  factor's user id as associated data, so a row can't be read without the
  key or copied onto another account. Stored as ``v2$`` + base64(nonce +
  ciphertext and tag); the prefix lets the format change later. The
  earlier ``v1$`` format (a hand-written HMAC construction, never released)
  is no longer read: such a row fails loudly as unreadable.
* without it, in development only, the secret is stored as "plain$" +
  base32 and anyone who can read the table can generate codes. Fine for a
  laptop demo. In production (``ALITA_ENV=production``) the API refuses to
  start without a valid key, and sealing refuses too. A plain secret is
  sealed the next time it is used once the key is set. Losing or changing
  the key makes sealed secrets unreadable: those people sign in with a
  recovery code and set up their app again.

Secrets and codes never go into logs or the audit trail.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import secrets
import uuid
from datetime import UTC, datetime, timedelta

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from fastapi import Response
from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.orm import Session

from alita import config, rls, totp
from alita.demo import DEMO_ACCOUNT_EMAILS
from alita.models import (
    Membership,
    MfaChallenge,
    User,
    UserMfaFactor,
    UserMfaRecoveryCode,
)
from alita.permissions import requires_two_step
from alita.security import hash_token, new_session_token

logger = logging.getLogger(__name__)

CHALLENGE_COOKIE = "alita_mfa"
COOKIE_PATH = "/api/v1/auth"
CODE = "code"
ENROL = "enrol"
CHALLENGE_TTL = {CODE: timedelta(minutes=5), ENROL: timedelta(minutes=15)}
# How long a new phone's secret waits to be confirmed while moving phones.
REPLACE_TTL = timedelta(minutes=15)
MAX_ATTEMPTS = 5
RECOVERY_CODES = 10
# 31 letters and digits without look-alikes (no i, l, o, 0, 1): 16 of them
# carry about 79 bits, so an unsalted hash would already resist guessing;
# the user id is mixed in as well.
_RECOVERY_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"
_RECOVERY_LENGTH = 16

_PLAIN = "plain$"
_SEALED = "v2$"
_NONCE = 12  # 96 bits, the size GCM is built for
_KEY_BYTES = 32  # AES-256
_AAD = b"alita mfa secret v2:"


def now() -> datetime:
    return datetime.now(UTC)


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


class SecretUnavailable(Exception):
    """A sealed secret can't be read (no key, wrong key, old format or
    tampered row)."""


class KeyProblem(Exception):
    """MFA_SECRET_KEY is malformed, or missing in production."""


# ---------------------------------------------------------------------------
# Sealing the secret


def decode_key(value: str) -> bytes:
    """MFA_SECRET_KEY is base64 (standard or URL-safe, padding optional) of
    exactly 32 random bytes. Generate one with (README, "Two-step
    sign-in"): ``python -c "import base64, os;
    print(base64.urlsafe_b64encode(os.urandom(32)).decode())"``
    """
    cleaned = value.strip()
    padded = cleaned + "=" * (-len(cleaned) % 4)
    try:
        raw = base64.b64decode(
            padded.replace("-", "+").replace("_", "/"), validate=True
        )
    except ValueError as exc:
        raise KeyProblem("MFA_SECRET_KEY is not valid base64") from exc
    if len(raw) != _KEY_BYTES:
        raise KeyProblem(
            f"MFA_SECRET_KEY must decode to {_KEY_BYTES} bytes, not {len(raw)}"
        )
    return raw


def _key() -> bytes | None:
    """The AES key, or None in development without one. Raises KeyProblem
    for a malformed key, or for no key in production."""
    value = config.settings.mfa_secret_key
    if not value:
        if config.settings.is_production:
            raise KeyProblem("MFA_SECRET_KEY is required in production")
        return None
    return decode_key(value)


def check_key() -> None:
    """Startup check: raises KeyProblem if two-step sign-in can't store
    secrets safely with this configuration."""
    _key()


def _aad(user_id: uuid.UUID) -> bytes:
    return _AAD + user_id.bytes


def seal(secret: str, user_id: uuid.UUID) -> str:
    key = _key()
    if key is None:
        return _PLAIN + secret
    nonce = secrets.token_bytes(_NONCE)
    sealed = AESGCM(key).encrypt(nonce, secret.encode(), _aad(user_id))
    return _SEALED + base64.urlsafe_b64encode(nonce + sealed).decode()


def unseal(stored: str, user_id: uuid.UUID) -> str:
    if stored.startswith(_PLAIN):
        return stored[len(_PLAIN) :]
    if not stored.startswith(_SEALED):
        raise SecretUnavailable("unknown secret format")
    try:
        key = _key()
    except KeyProblem as exc:
        raise SecretUnavailable(str(exc)) from exc
    if key is None:
        raise SecretUnavailable("sealed secret and no MFA_SECRET_KEY")
    try:
        blob = base64.urlsafe_b64decode(stored[len(_SEALED) :])
    except ValueError as exc:
        raise SecretUnavailable("malformed secret") from exc
    if len(blob) <= _NONCE + 16:
        raise SecretUnavailable("malformed secret")
    try:
        data = AESGCM(key).decrypt(blob[:_NONCE], blob[_NONCE:], _aad(user_id))
    except InvalidTag as exc:
        raise SecretUnavailable("secret does not authenticate") from exc
    return data.decode()


# ---------------------------------------------------------------------------
# Factors and codes. Callers bind the person (rls.bind user_id) first.


def factor_for(db: Session, user_id: uuid.UUID) -> UserMfaFactor | None:
    return db.scalar(select(UserMfaFactor).where(UserMfaFactor.user_id == user_id))


def confirmed_factor(db: Session, user_id: uuid.UUID) -> UserMfaFactor | None:
    factor = factor_for(db, user_id)
    return factor if factor is not None and factor.confirmed_at else None


def demo_exempt(db: Session, user_id: uuid.UUID) -> bool:
    """Outside production, a seeded demo account may skip the required
    second step (unless DEMO_REQUIRE_TWO_STEP is set), so a local demo works
    without an authenticator app. Never true in production."""
    settings = config.settings
    if settings.is_production or settings.demo_require_two_step:
        return False
    email = db.scalar(select(User.email).where(User.id == user_id))
    return email is not None and email.lower() in DEMO_ACCOUNT_EMAILS


def required_for(db: Session, user_id: uuid.UUID) -> bool:
    """True if any of the person's active memberships, in any institution,
    carries an institution-wide permission. A seeded demo account outside
    production is the one exception (see ``demo_exempt``)."""
    if demo_exempt(db, user_id):
        return False
    roles = list(
        db.scalars(
            select(Membership.role_code).where(
                Membership.user_id == user_id, Membership.status == "active"
            )
        )
    )
    return requires_two_step(roles)


def start_enrolment(db: Session, user_id: uuid.UUID) -> str:
    """A new unconfirmed factor (replacing an unconfirmed one); returns the
    plain secret to show once."""
    secret = totp.new_secret()
    factor = factor_for(db, user_id)
    if factor is None:
        db.add(UserMfaFactor(user_id=user_id, secret=seal(secret, user_id)))
    else:
        factor.secret = seal(secret, user_id)
        factor.confirmed_at = None
        factor.last_used_step = None
        factor.created_at = now()
        cancel_replacement(factor)
    return secret


def accept_code(db: Session, factor: UserMfaFactor, code: str) -> bool:
    """Check a code and spend its time step. The step is recorded with a
    conditional UPDATE, so two requests racing with the same code can't
    both succeed."""
    try:
        secret = unseal(factor.secret, factor.user_id)
    except SecretUnavailable as exc:
        # Wrong or missing key, old format or a tampered row: the person
        # can't pass with a code until they re-enrol (recovery code). Say so
        # to operators; the reason holds no secret.
        logger.error("mfa_secret_unreadable", extra={"reason": str(exc)})
        return False
    step = totp.matching_step(secret, code, factor.last_used_step)
    if step is None:
        return False
    result = db.execute(
        update(UserMfaFactor)
        .where(
            UserMfaFactor.id == factor.id,
            or_(
                UserMfaFactor.last_used_step.is_(None),
                UserMfaFactor.last_used_step < step,
            ),
        )
        .values(last_used_step=step)
        .execution_options(synchronize_session=False)
    )
    if int(result.rowcount or 0) != 1:  # type: ignore[attr-defined]
        return False
    factor.last_used_step = step
    if factor.secret.startswith(_PLAIN) and _key() is not None:
        factor.secret = seal(secret, factor.user_id)
    return True


# ---------------------------------------------------------------------------
# Moving to a new phone. The confirmed secret stays in force (and required)
# until a code from the new one is confirmed, so there is never a window in
# which a password alone could set up an app. The new secret waits in
# ``pending_secret``, sealed like ``secret``; it is never checked at sign-in.


def replacement_pending(factor: UserMfaFactor) -> bool:
    """True while an unexpired new-phone secret waits to be confirmed."""
    return (
        factor.pending_secret is not None
        and factor.pending_created_at is not None
        and _aware(factor.pending_created_at) + REPLACE_TTL > now()
    )


def start_replacement(factor: UserMfaFactor) -> str:
    """Store a new pending secret (replacing any earlier one) beside the
    confirmed one; returns the plain secret to show once. The caller has
    already checked a code from the current factor or a recovery code."""
    secret = totp.new_secret()
    factor.pending_secret = seal(secret, factor.user_id)
    factor.pending_created_at = now()
    return secret


def cancel_replacement(factor: UserMfaFactor) -> None:
    factor.pending_secret = None
    factor.pending_created_at = None


def confirm_replacement(db: Session, factor: UserMfaFactor, code: str) -> bool:
    """Check a code against the pending secret and, if it matches, swap the
    pending secret in as the factor's secret in one conditional UPDATE
    (only if the pending secret is still the one checked), recording the
    code's step as the last used one. False if nothing is pending, it has
    expired, the code is wrong, or another request changed it meanwhile."""
    stored = factor.pending_secret
    if stored is None or not replacement_pending(factor):
        return False
    try:
        secret = unseal(stored, factor.user_id)
    except SecretUnavailable as exc:
        logger.error("mfa_secret_unreadable", extra={"reason": str(exc)})
        return False
    step = totp.matching_step(secret, code, None)
    if step is None:
        return False
    confirmed = now()
    sealed = seal(secret, factor.user_id)
    result = db.execute(
        update(UserMfaFactor)
        .where(UserMfaFactor.id == factor.id, UserMfaFactor.pending_secret == stored)
        .values(
            secret=sealed,
            pending_secret=None,
            pending_created_at=None,
            last_used_step=step,
            confirmed_at=confirmed,
        )
        .execution_options(synchronize_session=False)
    )
    if int(result.rowcount or 0) != 1:  # type: ignore[attr-defined]
        return False
    factor.secret = sealed
    cancel_replacement(factor)
    factor.last_used_step = step
    factor.confirmed_at = confirmed
    return True


def _recovery_hash(user_id: uuid.UUID, code: str) -> str:
    cleaned = "".join(ch for ch in code.lower() if ch.isalnum())
    return hashlib.sha256(f"{user_id}:{cleaned}".encode()).hexdigest()


def new_recovery_codes(db: Session, user_id: uuid.UUID) -> list[str]:
    """Replace every recovery code with ten fresh ones, returned once."""
    db.execute(
        delete(UserMfaRecoveryCode).where(UserMfaRecoveryCode.user_id == user_id)
    )
    codes = []
    for _ in range(RECOVERY_CODES):
        raw = "".join(
            secrets.choice(_RECOVERY_ALPHABET) for _ in range(_RECOVERY_LENGTH)
        )
        code = "-".join(raw[i : i + 4] for i in range(0, _RECOVERY_LENGTH, 4))
        codes.append(code)
        db.add(
            UserMfaRecoveryCode(
                user_id=user_id, code_hash=_recovery_hash(user_id, code)
            )
        )
    return codes


def accept_recovery_code(db: Session, user_id: uuid.UUID, code: str) -> bool:
    """Spend one unused recovery code (conditional UPDATE, single use)."""
    wanted = _recovery_hash(user_id, code)
    rows = db.execute(
        select(UserMfaRecoveryCode.id, UserMfaRecoveryCode.code_hash).where(
            UserMfaRecoveryCode.user_id == user_id,
            UserMfaRecoveryCode.used_at.is_(None),
        )
    ).all()
    match = None
    for row_id, code_hash in rows:
        if hmac.compare_digest(code_hash, wanted):
            match = row_id
    if match is None:
        return False
    result = db.execute(
        update(UserMfaRecoveryCode)
        .where(UserMfaRecoveryCode.id == match, UserMfaRecoveryCode.used_at.is_(None))
        .values(used_at=now())
        .execution_options(synchronize_session=False)
    )
    return int(result.rowcount or 0) == 1  # type: ignore[attr-defined]


def recovery_codes_left(db: Session, user_id: uuid.UUID) -> int:
    return int(
        db.scalar(
            select(func.count())
            .select_from(UserMfaRecoveryCode)
            .where(
                UserMfaRecoveryCode.user_id == user_id,
                UserMfaRecoveryCode.used_at.is_(None),
            )
        )
        or 0
    )


def remove(db: Session, user_id: uuid.UUID) -> None:
    db.execute(
        delete(UserMfaRecoveryCode).where(UserMfaRecoveryCode.user_id == user_id)
    )
    db.execute(delete(UserMfaFactor).where(UserMfaFactor.user_id == user_id))


# ---------------------------------------------------------------------------
# Sign-in challenges


def open_challenge(db: Session, user_id: uuid.UUID, purpose: str) -> str:
    """Start the second step for a person whose password is proven. Any
    earlier challenge of theirs is dropped. Returns the token for the
    cookie; only its hash is stored."""
    db.execute(delete(MfaChallenge).where(MfaChallenge.user_id == user_id))
    token = new_session_token()
    db.add(
        MfaChallenge(
            user_id=user_id,
            token_hash=hash_token(token),
            purpose=purpose,
            expires_at=now() + CHALLENGE_TTL[purpose],
        )
    )
    return token


def find_challenge(db: Session, token: str | None, purpose: str) -> MfaChallenge | None:
    """The live challenge for this cookie, or None (unknown, other purpose,
    used, expired or out of attempts). Binds the person when found."""
    if not token or len(token) > 200:
        return None
    token_hash = hash_token(token)
    rls.bind(db, mfa_challenge_hash=token_hash)
    row = db.scalar(select(MfaChallenge).where(MfaChallenge.token_hash == token_hash))
    if (
        row is None
        or row.purpose != purpose
        or row.used_at is not None
        or _aware(row.expires_at) <= now()
        or row.attempts >= MAX_ATTEMPTS
    ):
        return None
    rls.bind(db, user_id=row.user_id)
    return row


def claim_attempt(db: Session, challenge: MfaChallenge) -> bool:
    """Spend one of the challenge's attempts before a code is checked; False
    once they are gone (or the challenge was used or expired meanwhile). A
    single conditional UPDATE, so requests racing on the same challenge
    queue on the row and can't try more than MAX_ATTEMPTS codes between
    them (an ORM ``attempts += 1`` on a row each request read earlier would
    lose updates)."""
    result = db.execute(
        update(MfaChallenge)
        .where(
            MfaChallenge.id == challenge.id,
            MfaChallenge.used_at.is_(None),
            MfaChallenge.attempts < MAX_ATTEMPTS,
            MfaChallenge.expires_at > now(),
        )
        .values(attempts=MfaChallenge.attempts + 1)
        .execution_options(synchronize_session=False)
    )
    return int(result.rowcount or 0) == 1  # type: ignore[attr-defined]


def spend_challenge(db: Session, challenge: MfaChallenge) -> bool:
    """Mark the challenge used; False if another request already did."""
    result = db.execute(
        update(MfaChallenge)
        .where(MfaChallenge.id == challenge.id, MfaChallenge.used_at.is_(None))
        .values(used_at=now())
        .execution_options(synchronize_session=False)
    )
    return int(result.rowcount or 0) == 1  # type: ignore[attr-defined]


def set_challenge_cookie(response: Response, token: str, purpose: str) -> None:
    response.set_cookie(
        CHALLENGE_COOKIE,
        token,
        max_age=int(CHALLENGE_TTL[purpose].total_seconds()),
        httponly=True,
        secure=config.settings.cookie_secure,
        samesite="strict",
        path=COOKIE_PATH,
    )


def clear_challenge_cookie(response: Response) -> None:
    response.delete_cookie(CHALLENGE_COOKIE, path=COOKIE_PATH)
