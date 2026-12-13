"""Finish a password sign-in that asked for the second step, the way a
person with an authenticator app would. Used by the ``login`` fixture (the
demo admin must use two-step sign-in) and by test_rls_postgres.py."""

from __future__ import annotations

import time

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from alita import mfa, totp
from alita.models import User, UserMfaFactor

CSRF = {"x-alita-csrf": "1"}


def current_code(secret: str) -> str:
    return totp.code_at(secret, totp.step_at(time.time()))


def complete_login(
    client: TestClient,
    response_json: dict[str, object],
    email: str,
    owner: sessionmaker[Session],
) -> None:
    step = response_json.get("next")
    if step is None:
        return
    if step == "mfa_enrol":
        start = client.post("/api/v1/auth/mfa/enrol/start", headers=CSRF)
        assert start.status_code == 200, start.text
        confirm = client.post(
            "/api/v1/auth/mfa/enrol/confirm",
            json={"code": current_code(start.json()["secret"])},
            headers=CSRF,
        )
        assert confirm.status_code == 200, confirm.text
        assert confirm.json()["signed_in"] is True
        return
    assert step == "mfa_code", response_json
    # A real person waits for the next code; tests sign the same admin in
    # several times a minute, so forget the last used step first (as the
    # owner role, outside the API). Replay refusal has its own tests.
    with owner() as db:
        factor = db.scalar(
            select(UserMfaFactor)
            .join(User, User.id == UserMfaFactor.user_id)
            .where(User.email == email)
        )
        assert factor is not None
        factor.last_used_step = None
        secret = mfa.unseal(factor.secret, factor.user_id)
        db.commit()
    verify = client.post(
        "/api/v1/auth/mfa/verify", json={"code": current_code(secret)}, headers=CSRF
    )
    assert verify.status_code == 200, verify.text
