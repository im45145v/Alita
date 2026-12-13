"""Two-step sign-in: TOTP (RFC 6238), recovery codes, the sign-in challenge,
the admin requirement, throttling and audit."""

from __future__ import annotations

import base64
import dataclasses
import os
import time
import uuid
from datetime import timedelta
from typing import Any

import pytest
from conftest import CSRF
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from alita import config, mfa, totp
from alita.main import app, check_mfa_key
from alita.models import AuditLog, MfaChallenge, User, UserMfaFactor
from alita.seed import DEMO_PASSWORD

ADMIN = "admin@dim.edu"
STUDENT = "aarav@dim.edu"
LOGIN = "/api/v1/auth/login"
MFA = "/api/v1/auth/mfa"

# ---------------------------------------------------------------------------
# The algorithm


HOTP_VECTORS = [
    "755224",
    "287082",
    "359152",
    "969429",
    "338314",
    "254676",
    "287922",
    "162583",
    "399871",
    "520489",
]


@pytest.mark.parametrize(("counter", "expected"), list(enumerate(HOTP_VECTORS)))
def test_rfc4226_hotp_vectors(counter: int, expected: str) -> None:
    assert totp.hotp(b"12345678901234567890", counter) == expected


RFC6238_KEYS = {
    "sha1": b"12345678901234567890",
    "sha256": b"12345678901234567890123456789012",
    "sha512": b"1234567890123456789012345678901234567890123456789012345678901234",
}
RFC6238 = [
    (59, "94287082", "46119246", "90693936"),
    (1111111109, "07081804", "68084774", "25091201"),
    (1111111111, "14050471", "67062674", "99943326"),
    (1234567890, "89005924", "91819424", "93441116"),
    (2000000000, "69279037", "90698825", "38618901"),
    (20000000000, "65353130", "77737706", "47863826"),
]


@pytest.mark.parametrize(("when", "sha1", "sha256", "sha512"), RFC6238)
def test_rfc6238_totp_vectors(when: int, sha1: str, sha256: str, sha512: str) -> None:
    step = totp.step_at(when)
    for digest, expected in (("sha1", sha1), ("sha256", sha256), ("sha512", sha512)):
        assert totp.hotp(RFC6238_KEYS[digest], step, 8, digest) == expected


def test_six_digit_codes_from_a_base32_secret() -> None:
    secret = totp.new_secret()
    assert len(secret) == 32 and len(totp.secret_bytes(secret)) == 20
    import base64

    key = base64.b32encode(RFC6238_KEYS["sha1"]).decode()
    # The six-digit code is the last six digits of the RFC's eight.
    assert totp.code_at(key, totp.step_at(59)) == "287082"


def test_drift_window_is_one_step_each_way() -> None:
    secret = totp.new_secret()
    when = 1_700_000_015.0
    now = totp.step_at(when)
    for offset in (-1, 0, 1):
        code = totp.code_at(secret, now + offset)
        assert totp.matching_step(secret, code, None, when) == now + offset
    for offset in (-2, 2):
        code = totp.code_at(secret, now + offset)
        assert totp.matching_step(secret, code, None, when) is None
    assert totp.matching_step(secret, "12345", None, when) is None
    assert totp.matching_step(secret, "abcdef", None, when) is None
    spaced = totp.code_at(secret, now)
    assert totp.matching_step(secret, f"{spaced[:3]} {spaced[3:]}", None, when) == now


def test_a_used_step_and_older_ones_are_refused() -> None:
    secret = totp.new_secret()
    when = 1_700_000_015.0
    now = totp.step_at(when)
    code = totp.code_at(secret, now)
    assert totp.matching_step(secret, code, now - 1, when) == now
    assert totp.matching_step(secret, code, now, when) is None
    older = totp.code_at(secret, now - 1)
    assert totp.matching_step(secret, older, now - 1, when) is None


def test_provisioning_uri() -> None:
    secret = totp.new_secret()
    uri = totp.provisioning_uri(secret, "admin@dim.edu")
    assert uri.startswith("otpauth://totp/Alita:admin@dim.edu?")
    for part in (f"secret={secret}", "issuer=Alita", "digits=6", "period=30"):
        assert part in uri


def _settings(monkeypatch: pytest.MonkeyPatch, **changes: Any) -> None:
    monkeypatch.setattr(
        config, "settings", dataclasses.replace(config.settings, **changes)
    )


def _new_key() -> str:
    return base64.urlsafe_b64encode(os.urandom(32)).decode()


def test_secret_is_sealed_with_aes_gcm_only_with_a_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner, other = uuid.uuid4(), uuid.uuid4()
    _settings(monkeypatch, mfa_secret_key=None, environment="development")
    secret = totp.new_secret()
    plain = mfa.seal(secret, owner)
    assert plain == "plain$" + secret and mfa.unseal(plain, owner) == secret

    key = _new_key()
    _settings(monkeypatch, mfa_secret_key=key)
    sealed = mfa.seal(secret, owner)
    assert sealed.startswith("v2$") and secret not in sealed
    blob = base64.urlsafe_b64decode(sealed[3:])
    # 96-bit nonce, then the ciphertext and GCM's 16-byte tag.
    assert len(blob) == 12 + len(secret) + 16
    assert sealed != mfa.seal(secret, owner)  # fresh nonce each time
    assert mfa.unseal(sealed, owner) == secret
    # The key decodes the same with or without padding, URL-safe or not.
    _settings(
        monkeypatch,
        mfa_secret_key=key.rstrip("=").replace("-", "+").replace("_", "/"),
    )
    assert mfa.unseal(sealed, owner) == secret
    _settings(monkeypatch, mfa_secret_key=key)
    assert mfa.unseal(plain, owner) == secret  # rows from before the key
    with pytest.raises(mfa.SecretUnavailable):
        mfa.unseal(sealed, other)  # can't be moved to another account
    raw = bytearray(blob)
    raw[-1] ^= 1
    tampered = "v2$" + base64.urlsafe_b64encode(bytes(raw)).decode()
    with pytest.raises(mfa.SecretUnavailable):
        mfa.unseal(tampered, owner)
    # The hand-written v1 format of earlier drafts is refused, not guessed at.
    with pytest.raises(mfa.SecretUnavailable):
        mfa.unseal("v1$" + base64.urlsafe_b64encode(os.urandom(60)).decode(), owner)
    _settings(monkeypatch, mfa_secret_key=_new_key())
    with pytest.raises(mfa.SecretUnavailable):
        mfa.unseal(sealed, owner)  # another key


@pytest.mark.parametrize(
    "bad",
    [
        "not base64 at all!",
        base64.urlsafe_b64encode(os.urandom(16)).decode(),  # AES-128 size
        "a-long-passphrase-is-not-a-key-" + "x" * 20,
    ],
    ids=["not-base64", "16-bytes", "passphrase"],
)
def test_a_malformed_key_is_refused(monkeypatch: pytest.MonkeyPatch, bad: str) -> None:
    _settings(monkeypatch, mfa_secret_key=bad, environment="development")
    with pytest.raises(mfa.KeyProblem):
        mfa.seal(totp.new_secret(), uuid.uuid4())
    with pytest.raises(mfa.KeyProblem):
        check_mfa_key()


def test_production_needs_a_key(monkeypatch: pytest.MonkeyPatch) -> None:
    _settings(monkeypatch, mfa_secret_key=None, environment="production")
    with pytest.raises(mfa.KeyProblem):
        mfa.seal(totp.new_secret(), uuid.uuid4())
    with pytest.raises(mfa.KeyProblem):
        check_mfa_key()  # the API refuses to start
    _settings(monkeypatch, mfa_secret_key=_new_key())
    check_mfa_key()
    assert mfa.seal(totp.new_secret(), uuid.uuid4()).startswith("v2$")


# ---------------------------------------------------------------------------
# Helpers for the API flows


def _client(ip: str = "198.51.100.20") -> TestClient:
    client = TestClient(app, client=(ip, 1000))
    client.headers.update(CSRF)
    return client


def _password(client: TestClient, email: str) -> dict[str, Any]:
    response = client.post(LOGIN, json={"email": email, "password": DEMO_PASSWORD})
    assert response.status_code == 200, response.text
    return dict(response.json())


def _factor(db_factory: sessionmaker[Session], email: str) -> UserMfaFactor:
    with db_factory() as db:
        factor = db.scalar(
            select(UserMfaFactor)
            .join(User, User.id == UserMfaFactor.user_id)
            .where(User.email == email)
        )
        assert factor is not None
        return factor


def _next_code(db_factory: sessionmaker[Session], email: str) -> str:
    """A code the server will still accept: the current step, or the next
    one if the current step was just used (one step of drift is allowed)."""
    factor = _factor(db_factory, email)
    now = totp.step_at(time.time())
    step = now if (factor.last_used_step or 0) < now else factor.last_used_step + 1
    assert step <= now + 1, "tests used more than two codes in 30 seconds"
    return totp.code_at(mfa.unseal(factor.secret, factor.user_id), step)


def _enrol_admin(client: TestClient) -> tuple[str, list[str]]:
    assert _password(client, ADMIN) == {"ok": False, "next": "mfa_enrol"}
    start = client.post(f"{MFA}/enrol/start")
    assert start.status_code == 200, start.text
    secret = start.json()["secret"]
    code = totp.code_at(secret, totp.step_at(time.time()))
    confirm = client.post(f"{MFA}/enrol/confirm", json={"code": code})
    assert confirm.status_code == 200, confirm.text
    return secret, confirm.json()["recovery_codes"]


def _actions(db_factory: sessionmaker[Session], email: str) -> list[tuple[str, str]]:
    with db_factory() as db:
        uid = db.scalar(select(User.id).where(User.email == email))
        return [
            (a.action, a.outcome)
            for a in db.scalars(
                select(AuditLog)
                .where(AuditLog.actor_id == uid)
                .order_by(AuditLog.occurred_at)
            )
        ]


# ---------------------------------------------------------------------------
# Admins must enrol


def test_admin_without_factor_can_only_enrol_then_gets_a_session(
    session_factory: sessionmaker[Session],
) -> None:
    client = _client()
    assert _password(client, ADMIN) == {"ok": False, "next": "mfa_enrol"}
    assert "alita_session" not in client.cookies
    assert mfa.CHALLENGE_COOKIE in client.cookies
    # The enrolment challenge opens nothing else.
    assert client.get("/api/v1/auth/me").status_code == 401
    assert client.get("/api/v1/admin/audit").status_code == 401
    assert client.get(MFA).status_code == 401
    assert client.post(f"{MFA}/verify", json={"code": "123456"}).status_code == 401

    start = client.post(f"{MFA}/enrol/start")
    assert start.status_code == 200, start.text
    assert start.headers["cache-control"] == "no-store"
    body = start.json()
    assert body["account"] == ADMIN
    assert body["otpauth_uri"].startswith("otpauth://totp/Alita:admin@dim.edu?")
    assert f"secret={body['secret']}" in body["otpauth_uri"]

    wrong = client.post(f"{MFA}/enrol/confirm", json={"code": "000000"})
    assert wrong.status_code == 401
    assert client.get("/api/v1/auth/me").status_code == 401

    code = totp.code_at(body["secret"], totp.step_at(time.time()))
    confirm = client.post(f"{MFA}/enrol/confirm", json={"code": code})
    assert confirm.status_code == 200, confirm.text
    codes = confirm.json()["recovery_codes"]
    assert confirm.json()["signed_in"] is True
    assert len(codes) == 10 and len(set(codes)) == 10
    me = client.get("/api/v1/auth/me").json()
    assert me["two_step"] == {
        "enabled": True,
        "required": True,
        "password_sign_in": True,
    }
    assert client.get("/api/v1/admin/audit").status_code == 200
    status = client.get(MFA).json()
    assert status["enabled"] and status["recovery_codes_left"] == 10
    # Already on: can't be restarted, and an admin can't turn it off.
    assert client.post(f"{MFA}/enrol/start").status_code == 409
    off = client.post(
        f"{MFA}/disable", json={"code": _next_code(session_factory, ADMIN)}
    )
    assert off.status_code == 403

    actions = _actions(session_factory, ADMIN)
    assert ("auth.mfa_challenge", "success") in actions
    assert ("auth.mfa_enrol", "failure") in actions
    assert ("auth.mfa_enabled", "success") in actions
    assert actions.count(("auth.login", "success")) == 1
    with session_factory() as db:
        login = db.scalar(select(AuditLog).where(AuditLog.action == "auth.login"))
        assert login is not None and login.details == {"second_step": "enrolled"}
        stored = _factor(session_factory, ADMIN).secret
        # Secrets and codes never reach the audit trail.
        for row in db.scalars(select(AuditLog)):
            text = str(row.details)
            assert body["secret"] not in text and code not in text
        assert stored == "plain$" + body["secret"] or stored.startswith("v2$")


def test_enrolment_challenge_cannot_verify_and_code_challenge_cannot_enrol(
    session_factory: sessionmaker[Session],
) -> None:
    _enrol_admin(_client())
    client = _client()
    assert _password(client, ADMIN) == {"ok": False, "next": "mfa_code"}
    assert client.post(f"{MFA}/enrol/start").status_code == 401
    assert client.get("/api/v1/auth/me").status_code == 401


# ---------------------------------------------------------------------------
# Signing in with a code


def test_code_finishes_sign_in_and_cannot_be_replayed(
    session_factory: sessionmaker[Session],
) -> None:
    _enrol_admin(_client())
    client = _client()
    assert _password(client, ADMIN)["next"] == "mfa_code"
    code = _next_code(session_factory, ADMIN)
    ok = client.post(f"{MFA}/verify", json={"code": code})
    assert ok.status_code == 200, ok.text
    assert client.get("/api/v1/auth/me").status_code == 200
    assert mfa.CHALLENGE_COOKIE not in client.cookies

    # The same code in a second sign-in, inside its 30 seconds: refused.
    other = _client()
    assert _password(other, ADMIN)["next"] == "mfa_code"
    again = other.post(f"{MFA}/verify", json={"code": code})
    assert again.status_code == 401
    assert "did not work" in again.json()["detail"]
    assert other.get("/api/v1/auth/me").status_code == 401
    actions = _actions(session_factory, ADMIN)
    assert ("auth.mfa_verify", "failure") in actions


def test_challenge_is_single_use(session_factory: sessionmaker[Session]) -> None:
    _enrol_admin(_client())
    client = _client()
    _password(client, ADMIN)
    token = client.cookies[mfa.CHALLENGE_COOKIE]
    ok = client.post(f"{MFA}/verify", json={"code": _next_code(session_factory, ADMIN)})
    assert ok.status_code == 200
    replay = _client()
    replay.cookies.set(mfa.CHALLENGE_COOKIE, token, path=mfa.COOKIE_PATH)
    with session_factory() as db:
        db.execute(update(UserMfaFactor).values(last_used_step=None))
        db.commit()
    again = replay.post(
        f"{MFA}/verify", json={"code": _next_code(session_factory, ADMIN)}
    )
    assert again.status_code == 401
    assert again.json()["detail"] == "This sign-in step has expired. Sign in again."
    assert replay.get("/api/v1/auth/me").status_code == 401


def test_challenge_expires(session_factory: sessionmaker[Session]) -> None:
    _enrol_admin(_client())
    client = _client()
    _password(client, ADMIN)
    with session_factory() as db:
        challenge = db.scalar(select(MfaChallenge))
        assert challenge is not None and challenge.purpose == "code"
        lifetime = challenge.expires_at - challenge.created_at
        assert timedelta(minutes=4) < lifetime <= timedelta(minutes=5)
        challenge.expires_at = challenge.created_at
        db.commit()
    late = client.post(
        f"{MFA}/verify", json={"code": _next_code(session_factory, ADMIN)}
    )
    assert late.status_code == 401
    assert "expired" in late.json()["detail"]
    assert client.get("/api/v1/auth/me").status_code == 401


def test_challenge_dies_after_five_wrong_codes(
    session_factory: sessionmaker[Session],
) -> None:
    _enrol_admin(_client())
    client = _client()
    _password(client, ADMIN)
    for _ in range(mfa.MAX_ATTEMPTS):
        assert client.post(f"{MFA}/verify", json={"code": "000000"}).status_code == 401
    right = client.post(
        f"{MFA}/verify", json={"code": _next_code(session_factory, ADMIN)}
    )
    assert right.status_code == 401 and "expired" in right.json()["detail"]
    # Signing in with the password again starts a fresh challenge.
    _password(client, ADMIN)
    right = client.post(
        f"{MFA}/verify", json={"code": _next_code(session_factory, ADMIN)}
    )
    assert right.status_code == 200, right.text


def test_racing_requests_cannot_try_more_than_five_codes(
    session_factory: sessionmaker[Session],
) -> None:
    """Requests that all read the challenge before any of them failed (as
    concurrent requests do) still share the five attempts: the count is
    one conditional UPDATE, not a read-modify-write of a stale row."""
    _enrol_admin(_client())
    client = _client()
    _password(client, ADMIN)
    token = client.cookies[mfa.CHALLENGE_COOKIE]
    sessions = [session_factory() for _ in range(mfa.MAX_ATTEMPTS + 2)]
    try:
        stale = [mfa.find_challenge(db, token, mfa.CODE) for db in sessions]
        assert all(c is not None and c.attempts == 0 for c in stale)
        claimed = []
        for db, challenge in zip(sessions, stale, strict=True):
            assert challenge is not None
            claimed.append(mfa.claim_attempt(db, challenge))
            db.commit()
    finally:
        for db in sessions:
            db.close()
    assert claimed.count(True) == mfa.MAX_ATTEMPTS
    right = client.post(
        f"{MFA}/verify", json={"code": _next_code(session_factory, ADMIN)}
    )
    assert right.status_code == 401 and "expired" in right.json()["detail"]


def test_wrong_codes_count_in_the_login_throttle(
    session_factory: sessionmaker[Session],
) -> None:
    _enrol_admin(_client("192.0.2.99"))
    client = _client()
    for _ in range(2):
        _password(client, ADMIN)
        for _ in range(4):
            client.post(f"{MFA}/verify", json={"code": "000000"})
    # Eight wrong codes from this address: the password step and the code
    # step both wait, even with the right password and code.
    blocked = client.post(LOGIN, json={"email": ADMIN, "password": DEMO_PASSWORD})
    assert blocked.status_code == 429
    actions = _actions(session_factory, ADMIN)
    assert actions.count(("auth.mfa_verify", "failure")) == 8


def test_a_correct_password_alone_does_not_reset_the_throttle(
    session_factory: sessionmaker[Session],
) -> None:
    _enrol_admin(_client("192.0.2.99"))
    client = _client()
    for _ in range(4):
        _password(client, ADMIN)  # would clear failures if it counted
        for _ in range(2):
            client.post(f"{MFA}/verify", json={"code": "000000"})
    assert (
        client.post(LOGIN, json={"email": ADMIN, "password": DEMO_PASSWORD}).status_code
        == 429
    )


# ---------------------------------------------------------------------------
# Recovery codes


def test_recovery_code_signs_in_once(session_factory: sessionmaker[Session]) -> None:
    _, codes = _enrol_admin(_client())
    client = _client()
    _password(client, ADMIN)
    # Typed loosely: upper case, spaces instead of hyphens.
    loose = codes[0].upper().replace("-", " ")
    ok = client.post(f"{MFA}/verify", json={"recovery_code": loose})
    assert ok.status_code == 200, ok.text
    assert client.get(MFA).json()["recovery_codes_left"] == 9

    other = _client()
    _password(other, ADMIN)
    again = other.post(f"{MFA}/verify", json={"recovery_code": codes[0]})
    assert again.status_code == 401
    assert other.post(f"{MFA}/verify", json={}).status_code == 422
    assert other.post(
        f"{MFA}/verify", json={"recovery_code": codes[1]}
    ).status_code == (200)
    with session_factory() as db:
        used = db.scalars(
            select(AuditLog).where(AuditLog.action == "auth.mfa_recovery_code_used")
        ).all()
        assert [u.details for u in used] == [{"remaining": 9}, {"remaining": 8}]
        for row in db.scalars(select(AuditLog)):
            assert codes[0] not in str(row.details)


def test_new_recovery_codes_replace_the_old_ones(
    session_factory: sessionmaker[Session],
    login,  # type: ignore[no-untyped-def]
) -> None:
    _, old = _enrol_admin(_client())
    admin = _client()
    _password(admin, ADMIN)
    admin.post(f"{MFA}/verify", json={"code": _next_code(session_factory, ADMIN)})
    assert (
        admin.post(f"{MFA}/recovery-codes", json={"code": "000000"}).status_code == 400
    )
    with session_factory() as db:
        db.execute(update(UserMfaFactor).values(last_used_step=None))
        db.commit()
    fresh = admin.post(
        f"{MFA}/recovery-codes", json={"code": _next_code(session_factory, ADMIN)}
    )
    assert fresh.status_code == 200, fresh.text
    new = fresh.json()["recovery_codes"]
    assert len(new) == 10 and not set(new) & set(old)
    client = _client()
    _password(client, ADMIN)
    assert (
        client.post(f"{MFA}/verify", json={"recovery_code": old[2]}).status_code == 401
    )
    assert (
        client.post(f"{MFA}/verify", json={"recovery_code": new[2]}).status_code == 200
    )
    assert ("auth.mfa_recovery_codes_replaced", "success") in _actions(
        session_factory, ADMIN
    )


# ---------------------------------------------------------------------------
# Everyone else may opt in


def test_student_signs_in_without_it_and_may_turn_it_on_and_off(
    session_factory: sessionmaker[Session],
    login,  # type: ignore[no-untyped-def]
) -> None:
    student = login(STUDENT)  # one step: not required
    status = student.get(MFA).json()
    assert status == {
        "enabled": False,
        "pending": False,
        "moving": False,
        "required": False,
        "password_sign_in": True,
        "recovery_codes_left": 0,
    }
    start = student.post(f"{MFA}/enrol/start").json()
    assert student.get(MFA).json()["pending"] is True
    # An unconfirmed factor does not change sign-in.
    assert _password(_client(), STUDENT) == {"ok": True}
    code = totp.code_at(start["secret"], totp.step_at(time.time()))
    confirm = student.post(f"{MFA}/enrol/confirm", json={"code": code})
    assert confirm.status_code == 200 and confirm.json()["signed_in"] is False

    client = _client()
    assert _password(client, STUDENT) == {"ok": False, "next": "mfa_code"}
    assert (
        client.post(
            f"{MFA}/verify", json={"code": _next_code(session_factory, STUDENT)}
        ).status_code
        == 200
    )

    wrong = student.post(f"{MFA}/disable", json={"code": "000000"})
    assert wrong.status_code == 400
    with session_factory() as db:
        db.execute(update(UserMfaFactor).values(last_used_step=None))
        db.commit()
    off = student.post(
        f"{MFA}/disable", json={"code": _next_code(session_factory, STUDENT)}
    )
    assert off.status_code == 200, off.text
    assert _password(_client(), STUDENT) == {"ok": True}
    actions = _actions(session_factory, STUDENT)
    assert ("auth.mfa_code_check", "failure") in actions
    assert ("auth.mfa_disabled", "success") in actions


def test_endpoints_need_the_csrf_header(session_factory: sessionmaker[Session]) -> None:
    client = TestClient(app)
    client.post(LOGIN, json={"email": ADMIN, "password": DEMO_PASSWORD})
    assert client.post(f"{MFA}/enrol/start").status_code == 403
    assert client.post(f"{MFA}/verify", json={"code": "1"}).status_code == 403


def test_a_challenge_finishes_only_its_own_persons_sign_in(
    session_factory: sessionmaker[Session],
) -> None:
    """A challenge only ever finishes the sign-in of the person whose
    password started it, and dropping it on a new sign-in is per person."""
    _enrol_admin(_client())
    admin = _client()
    _password(admin, ADMIN)
    token = admin.cookies[mfa.CHALLENGE_COOKIE]
    student = _client()
    _password(student, STUDENT)
    # The admin's challenge is still there after the student signed in.
    with session_factory() as db:
        assert len(db.scalars(select(MfaChallenge)).all()) == 1
    stolen = _client()
    stolen.cookies.set(mfa.CHALLENGE_COOKIE, token, path=mfa.COOKIE_PATH)
    ok = stolen.post(f"{MFA}/verify", json={"code": _next_code(session_factory, ADMIN)})
    assert ok.status_code == 200
    assert stolen.get("/api/v1/auth/me").json()["user"]["email"] == ADMIN


def test_admin_moves_to_a_new_phone_with_a_recovery_code(
    session_factory: sessionmaker[Session],
) -> None:
    old_secret, codes = _enrol_admin(_client())
    admin = _client()
    _password(admin, ADMIN)
    assert admin.post(
        f"{MFA}/verify", json={"recovery_code": codes[0]}
    ).status_code == (200)
    # Proof is needed, and a used recovery code is no proof.
    assert admin.post(f"{MFA}/replace", json={"code": "000000"}).status_code == 400
    used = admin.post(f"{MFA}/replace", json={"recovery_code": codes[0]})
    assert used.status_code == 400
    moved = admin.post(f"{MFA}/replace", json={"recovery_code": codes[1]})
    assert moved.status_code == 200, moved.text
    assert moved.headers["cache-control"] == "no-store"
    new_secret = moved.json()["secret"]
    assert new_secret != old_secret
    status = admin.get(MFA).json()
    assert status["enabled"] is True and status["moving"] is True
    assert status["pending"] is False
    # The first-time setup path stays closed while moving.
    assert admin.post(f"{MFA}/enrol/start").status_code == 409
    new_code = totp.code_at(new_secret, totp.step_at(time.time()))
    enrol = admin.post(f"{MFA}/enrol/confirm", json={"code": new_code})
    assert enrol.status_code == 409
    wrong = admin.post(f"{MFA}/replace/confirm", json={"code": "000000"})
    assert wrong.status_code == 400
    confirm = admin.post(f"{MFA}/replace/confirm", json={"code": new_code})
    assert confirm.status_code == 200, confirm.text
    assert confirm.json()["signed_in"] is False
    assert len(confirm.json()["recovery_codes"]) == 10
    status = admin.get(MFA).json()
    assert status["enabled"] is True and status["moving"] is False
    factor = _factor(session_factory, ADMIN)
    assert factor.pending_secret is None and factor.pending_created_at is None
    assert mfa.unseal(factor.secret, factor.user_id) == new_secret
    assert factor.last_used_step == totp.step_at(time.time()) or (
        factor.last_used_step == totp.step_at(time.time()) - 1
    )
    # The confirming code can't be replayed at sign-in.
    client = _client()
    _password(client, ADMIN)
    assert client.post(f"{MFA}/verify", json={"code": new_code}).status_code == 401
    # The old phone's codes and the old recovery codes no longer work.
    old_code = totp.code_at(old_secret, totp.step_at(time.time()) + 1)
    assert client.post(f"{MFA}/verify", json={"code": old_code}).status_code == 401
    assert client.post(
        f"{MFA}/verify", json={"recovery_code": codes[2]}
    ).status_code == (401)
    # The new phone signs in.
    client = _client()
    _password(client, ADMIN)
    ok = client.post(f"{MFA}/verify", json={"code": _next_code(session_factory, ADMIN)})
    assert ok.status_code == 200, ok.text
    actions = _actions(session_factory, ADMIN)
    assert ("auth.mfa_replace_started", "success") in actions
    assert ("auth.mfa_replace", "failure") in actions
    assert ("auth.mfa_replaced", "success") in actions


def _fresh_code(db_factory: sessionmaker[Session], email: str) -> str:
    """The current code from the person's confirmed app, after forgetting
    the last used step as the owner role (a real person would wait for the
    next code; replay refusal has its own tests)."""
    with db_factory() as db:
        db.execute(
            update(UserMfaFactor)
            .where(
                UserMfaFactor.user_id
                == select(User.id).where(User.email == email).scalar_subquery()
            )
            .values(last_used_step=None)
        )
        db.commit()
    return _next_code(db_factory, email)


def _start_move(session_factory: sessionmaker[Session]) -> tuple[str, TestClient]:
    """An enrolled admin, signed in, who has started moving to a new phone
    with a current code. Returns the old secret and the signed-in client."""
    old_secret, _codes = _enrol_admin(_client())
    admin = _client()
    _password(admin, ADMIN)
    ok = admin.post(f"{MFA}/verify", json={"code": _fresh_code(session_factory, ADMIN)})
    assert ok.status_code == 200, ok.text
    moved = admin.post(
        f"{MFA}/replace", json={"code": _fresh_code(session_factory, ADMIN)}
    )
    assert moved.status_code == 200, moved.text
    return old_secret, admin


def test_during_a_move_a_password_alone_cannot_set_up_an_app(
    session_factory: sessionmaker[Session],
) -> None:
    """The gap this guards: once a move started, someone with only the
    password must still face the old factor, not a fresh setup."""
    _start_move(session_factory)
    attacker = _client("203.0.113.9")
    assert _password(attacker, ADMIN) == {"ok": False, "next": "mfa_code"}
    assert attacker.post(f"{MFA}/enrol/start").status_code == 401
    enrol = attacker.post(f"{MFA}/enrol/confirm", json={"code": "123456"})
    assert enrol.status_code == 401
    assert attacker.get("/api/v1/auth/me").status_code == 401
    factor = _factor(session_factory, ADMIN)
    assert factor.confirmed_at is not None and factor.pending_secret is not None


def test_old_codes_keep_working_until_the_new_phone_is_confirmed(
    session_factory: sessionmaker[Session],
) -> None:
    old_secret, admin = _start_move(session_factory)
    # The old app still signs in, and still proves the person.
    client = _client()
    _password(client, ADMIN)
    code = _fresh_code(session_factory, ADMIN)
    ok = client.post(f"{MFA}/verify", json={"code": code})
    assert ok.status_code == 200, ok.text
    factor = _factor(session_factory, ADMIN)
    assert mfa.unseal(factor.secret, factor.user_id) == old_secret
    assert admin.get(MFA).json()["moving"] is True
    # Cancelling drops the new secret and leaves the old app in place.
    assert admin.post(f"{MFA}/replace/cancel").status_code == 200
    factor = _factor(session_factory, ADMIN)
    assert factor.pending_secret is None and factor.pending_created_at is None
    assert admin.get(MFA).json()["moving"] is False
    gone = admin.post(f"{MFA}/replace/confirm", json={"code": "123456"})
    assert gone.status_code == 409
    assert ("auth.mfa_replace_cancelled", "success") in _actions(session_factory, ADMIN)


def test_a_pending_secret_never_signs_in(
    session_factory: sessionmaker[Session],
) -> None:
    _start_move(session_factory)
    factor = _factor(session_factory, ADMIN)
    assert factor.pending_secret is not None
    pending = mfa.unseal(factor.pending_secret, factor.user_id)
    client = _client()
    _password(client, ADMIN)
    code = totp.code_at(pending, totp.step_at(time.time()) + 1)
    assert client.post(f"{MFA}/verify", json={"code": code}).status_code == 401
    assert client.get("/api/v1/auth/me").status_code == 401


def test_an_unconfirmed_new_phone_expires(
    session_factory: sessionmaker[Session],
) -> None:
    old_secret, admin = _start_move(session_factory)
    factor = _factor(session_factory, ADMIN)
    assert factor.pending_secret is not None
    pending = mfa.unseal(factor.pending_secret, factor.user_id)
    with session_factory() as db:
        db.execute(
            update(UserMfaFactor)
            .where(UserMfaFactor.id == factor.id)
            .values(pending_created_at=mfa.now() - mfa.REPLACE_TTL - timedelta(1))
        )
        db.commit()
    assert admin.get(MFA).json()["moving"] is False
    late = admin.post(
        f"{MFA}/replace/confirm",
        json={"code": totp.code_at(pending, totp.step_at(time.time()))},
    )
    assert late.status_code == 409
    factor = _factor(session_factory, ADMIN)
    assert factor.pending_secret is None
    assert mfa.unseal(factor.secret, factor.user_id) == old_secret


def test_the_pending_secret_is_sealed_like_the_main_one(
    monkeypatch: pytest.MonkeyPatch, session_factory: sessionmaker[Session]
) -> None:
    _settings(monkeypatch, mfa_secret_key=_new_key())
    _start_move(session_factory)
    factor = _factor(session_factory, ADMIN)
    assert factor.pending_secret is not None
    assert factor.pending_secret.startswith("v2$")
    # Bound to the person: it won't open as anyone else's.
    with pytest.raises(mfa.SecretUnavailable):
        mfa.unseal(factor.pending_secret, uuid.uuid4())


@pytest.mark.skipif(
    not os.getenv("ALITA_TEST_RLS_PG_URL"),
    reason="needs PostgreSQL (ALITA_TEST_RLS_PG_URL): real concurrent writers",
)
def test_concurrent_requests_with_one_code_let_only_one_through(
    session_factory: sessionmaker[Session], login: Any
) -> None:
    """The same TOTP code sent by several requests at once, as alita_app
    under row-level security: the conditional UPDATE on last_used_step lets
    exactly one of them pass."""
    import threading

    admin = login(ADMIN)
    code = _next_code(session_factory, ADMIN)
    clients = []
    for _ in range(4):
        c = _client()
        for name, value in admin.cookies.items():
            c.cookies.set(name, value)
        clients.append(c)
    barrier = threading.Barrier(len(clients))
    statuses: list[int] = []

    def send(c: TestClient) -> None:
        barrier.wait()
        statuses.append(
            c.post(f"{MFA}/recovery-codes", json={"code": code}).status_code
        )

    threads = [threading.Thread(target=send, args=(c,)) for c in clients]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(statuses) == [200, 400, 400, 400], statuses
