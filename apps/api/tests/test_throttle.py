"""Login throttle: persisted, expires, and can't be used to lock an owner out."""

from datetime import timedelta

import pytest
from conftest import CSRF
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from alita import throttle
from alita.main import app
from alita.models import AuditLog, Membership, User
from alita.seed import DEMO_PASSWORD

VICTIM = "aarav@dim.edu"


def _client(ip: str) -> TestClient:
    c = TestClient(app, client=(ip, 1000))
    c.headers.update(CSRF)
    return c


def _try(ip: str, email: str = VICTIM, password: str = "wrong") -> int:
    return (
        _client(ip)
        .post("/api/v1/auth/login", json={"email": email, "password": password})
        .status_code
    )


def _spray_account(n: int = 25) -> None:
    for i in range(n):
        _try(f"203.0.{i // 200}.{i % 200}")


def test_failures_are_persisted_not_in_process_memory(
    session_factory: sessionmaker[Session],
) -> None:
    for _ in range(8):
        assert _try("198.51.100.7") == 401
    # Nothing is kept in the process; a fresh client (as after a restart)
    # still sees the stored failures.
    assert _try("198.51.100.7", password=DEMO_PASSWORD) == 429
    with session_factory() as db:
        assert throttle._failures(db) == 8


def test_distributed_guessing_blocks_new_addresses_not_the_owners_usual_one(
    session_factory: sessionmaker[Session],
) -> None:
    assert _try("10.1.1.1", password=DEMO_PASSWORD) == 200  # owner's usual place
    _spray_account()
    assert _try("192.0.2.50", password=DEMO_PASSWORD) == 429  # unknown address
    assert _try("10.1.1.1", password=DEMO_PASSWORD) == 200  # owner still gets in


def test_blocks_expire_after_the_window(
    session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    _spray_account()
    assert _try("192.0.2.50", password=DEMO_PASSWORD) == 429
    later = throttle.now() + throttle.WINDOW + timedelta(minutes=1)
    monkeypatch.setattr(throttle, "now", lambda: later)
    assert _try("192.0.2.50", password=DEMO_PASSWORD) == 200


def test_admin_can_unlock_an_account_and_it_is_audited(
    session_factory: sessionmaker[Session],
    login,  # type: ignore[no-untyped-def]
) -> None:
    _spray_account()
    assert _try("192.0.2.50", password=DEMO_PASSWORD) == 429
    with session_factory() as db:
        uid = db.scalar(select(User.id).where(User.email == VICTIM))
    admin = login("admin@dim.edu")
    members = admin.get("/api/v1/admin/members").json()
    assert (
        next(m for m in members if m["email"] == VICTIM)["recent_failed_logins"] >= 20
    )
    # Faculty can't unlock; another institution's admin can't see the member.
    assert (
        login("ananya.rao@dim.edu")
        .post(f"/api/v1/admin/members/{uid}/unlock-login")
        .status_code
        == 403
    )
    with session_factory() as db:  # give Northfield an admin for this test
        nf = db.scalar(select(User).where(User.email == "faculty@northfield.edu"))
        assert nf is not None
        inst = db.scalar(
            select(Membership.institution_id).where(Membership.user_id == nf.id)
        )
        db.add(
            Membership(
                institution_id=inst, user_id=nf.id, role_code="institution_admin"
            )
        )
        db.commit()
    assert (
        login("faculty@northfield.edu")
        .post(f"/api/v1/admin/members/{uid}/unlock-login")
        .status_code
        == 404
    )
    res = admin.post(f"/api/v1/admin/members/{uid}/unlock-login")
    assert res.status_code == 200 and res.json()["cleared_failures"] >= 20
    assert _try("192.0.2.50", password=DEMO_PASSWORD) == 200
    with session_factory() as db:
        actions = set(db.scalars(select(AuditLog.action)))
    assert {"auth.login_unlocked", "auth.login_throttled"} <= actions


def test_password_spraying_from_one_address_is_throttled(
    session_factory: sessionmaker[Session],
) -> None:
    for i in range(throttle.CLIENT_LIMIT):
        _try("198.51.100.9", email=f"nobody{i}@dim.edu")
    assert _try("198.51.100.9", email="diya@dim.edu", password=DEMO_PASSWORD) == 429
    # Other addresses are unaffected.
    assert _try("198.51.100.10", email="diya@dim.edu", password=DEMO_PASSWORD) == 200
