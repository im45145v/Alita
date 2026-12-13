"""Outside production the seeded demo accounts may skip the required second
step, so a demo needs no authenticator app. Production never makes that
exception, and DEMO_REQUIRE_TWO_STEP turns it off for a demo of the setup."""

from __future__ import annotations

import dataclasses
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from alita import config, mfa
from alita.demo import DEMO_ACCOUNT_EMAILS
from alita.main import app
from alita.models import Institution, Membership, User
from alita.security import hash_password
from alita.seed import DEMO_PASSWORD

LOGIN = "/api/v1/auth/login"
CSRF = {"x-alita-csrf": "1"}
ADMIN = "admin@dim.edu"


def _settings(monkeypatch: pytest.MonkeyPatch, **changes: Any) -> None:
    monkeypatch.setattr(
        config, "settings", dataclasses.replace(config.settings, **changes)
    )


def test_every_seeded_account_is_listed_as_a_demo_account(
    session_factory: sessionmaker[Session],
) -> None:
    with session_factory() as db:
        emails = set(db.scalars(select(User.email)))
    assert emails == set(DEMO_ACCOUNT_EMAILS)


def test_demo_admin_signs_in_with_one_step_outside_production(
    monkeypatch: pytest.MonkeyPatch, session_factory: sessionmaker[Session]
) -> None:
    _settings(monkeypatch, environment="development", demo_require_two_step=False)
    client = TestClient(app)
    response = client.post(LOGIN, json={"email": ADMIN, "password": DEMO_PASSWORD})
    assert response.status_code == 200, response.text
    assert "next" not in response.json()
    me = client.get("/api/v1/auth/me")
    assert me.status_code == 200, me.text
    assert me.json()["two_step"]["required"] is False
    assert "institution_admin" in me.json()["roles"]


def test_demo_admin_can_still_set_up_two_step_by_choice(
    monkeypatch: pytest.MonkeyPatch, session_factory: sessionmaker[Session]
) -> None:
    _settings(monkeypatch, environment="development", demo_require_two_step=False)
    client = TestClient(app)
    client.post(LOGIN, json={"email": ADMIN, "password": DEMO_PASSWORD})
    start = client.post("/api/v1/auth/mfa/enrol/start", headers=CSRF)
    assert start.status_code == 200, start.text


def test_production_always_requires_it_for_the_demo_admin(
    monkeypatch: pytest.MonkeyPatch, session_factory: sessionmaker[Session]
) -> None:
    _settings(monkeypatch, environment="production", demo_require_two_step=False)
    with session_factory() as db:
        user_id = db.scalar(select(User.id).where(User.email == ADMIN))
        assert user_id is not None
        assert mfa.demo_exempt(db, user_id) is False
        assert mfa.required_for(db, user_id) is True


def test_the_setting_brings_back_the_setup_step_in_a_demo(
    monkeypatch: pytest.MonkeyPatch, session_factory: sessionmaker[Session]
) -> None:
    _settings(monkeypatch, environment="development", demo_require_two_step=True)
    client = TestClient(app)
    response = client.post(LOGIN, json={"email": ADMIN, "password": DEMO_PASSWORD})
    assert response.json() == {"ok": False, "next": "mfa_enrol"}


def test_an_admin_outside_the_demo_list_still_needs_it(
    monkeypatch: pytest.MonkeyPatch, session_factory: sessionmaker[Session]
) -> None:
    _settings(monkeypatch, environment="development", demo_require_two_step=False)
    with session_factory() as db:
        inst = db.scalar(select(Institution).where(Institution.slug != "nbs"))
        assert inst is not None
        user = User(
            email="registrar@dim.edu",
            display_name="Registrar",
            password_hash=hash_password(DEMO_PASSWORD),
        )
        db.add(user)
        db.flush()
        db.add(
            Membership(
                institution_id=inst.id, user_id=user.id, role_code="institution_admin"
            )
        )
        db.commit()
    client = TestClient(app)
    response = client.post(
        LOGIN, json={"email": "registrar@dim.edu", "password": DEMO_PASSWORD}
    )
    assert response.json() == {"ok": False, "next": "mfa_enrol"}
