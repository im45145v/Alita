""" "Institution account only" (SSO-only) sign-in policy per institution."""

import secrets
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mfa_support import complete_login
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from alita import sign_in_policy
from alita.main import app
from alita.models import (
    AccountSetupToken,
    AuditLog,
    Institution,
    Membership,
    User,
)
from alita.security import hash_password
from alita.seed import DEMO_PASSWORD
from alita.sso import (
    ConfigError,
    add_provider,
    main,
    set_enabled,
    set_sign_in_policy,
    sign_in_policy_report,
)

CSRF = {"x-alita-csrf": "1"}
# Made at run time so no password-like literal sits in the source.
WRONG_PASSWORD = secrets.token_urlsafe(12)


def _provider(
    db: Session, institution: str = "dim", slug: str = "dim-sso", domain: str = ""
) -> None:
    add_provider(
        db,
        institution_slug=institution,
        slug=slug,
        name=f"{institution.upper()} sign-in",
        issuer=f"https://idp.{institution}.example",
        client_id=f"alita-{institution}",
        secret_env="OIDC_TEST_POLICY_SECRET",
        domains=[domain or f"{institution}.edu"],
    )


@pytest.fixture
def dim_sso(session_factory: sessionmaker[Session]) -> sessionmaker[Session]:
    """DIM has an enabled provider for dim.edu; the policy is still off."""
    with session_factory() as db:
        _provider(db)
        db.commit()
    return session_factory


def _policy(factory: sessionmaker[Session], on: bool, institution: str = "dim") -> Any:
    with factory() as db:
        report = set_sign_in_policy(db, institution, sso_only=on)
        db.commit()
    return report


def _login(email: str, secret: str = DEMO_PASSWORD) -> Any:
    client = TestClient(app)
    response = client.post(
        "/api/v1/auth/login", json={"email": email, "password": secret}
    )
    return client, response


def _institution_id(db: Session, slug: str) -> Any:
    institution = db.scalar(select(Institution).where(Institution.slug == slug))
    assert institution is not None
    return institution.id


def _refusals(db: Session) -> list[AuditLog]:
    return list(
        db.scalars(
            select(AuditLog).where(AuditLog.action == "auth.password_login_refused")
        )
    )


def test_policy_off_keeps_password_sign_in(dim_sso: sessionmaker[Session]) -> None:
    client, response = _login("aarav@dim.edu")
    assert response.status_code == 200, response.text
    assert client.get("/api/v1/auth/me").status_code == 200


def test_policy_on_refuses_password_with_one_generic_answer(
    dim_sso: sessionmaker[Session], worker_factory: sessionmaker[Session]
) -> None:
    # Set as the API's own role: under row-level security this checks that
    # the change stays inside the institution it names.
    _policy(worker_factory, True)
    right_client, right = _login("aarav@dim.edu")
    _, wrong = _login("aarav@dim.edu", WRONG_PASSWORD)
    _, nobody = _login("nobody@dim.edu")
    # The same answer whether the account exists or the password was right.
    for response in (right, wrong, nobody):
        assert response.status_code == 403
        assert response.json() == right.json()
    detail = right.json()["detail"]
    assert detail["code"] == "sso_required"
    assert detail["provider"] == "dim-sso"
    assert detail["message"] == sign_in_policy.SSO_REQUIRED
    assert right_client.get("/api/v1/auth/me").status_code == 401
    with dim_sso() as db:
        dim = _institution_id(db, "dim")
        aarav = db.scalar(select(User).where(User.email == "aarav@dim.edu"))
        assert aarav is not None
        rows = _refusals(db)
        assert len(rows) == 3
        assert all(r.institution_id == dim and r.outcome == "denied" for r in rows)
        assert all(
            r.details == {"reason": "sso_only", "provider": "dim-sso"} for r in rows
        )
        assert sorted(str(r.actor_id) for r in rows) == sorted(
            [str(aarav.id), str(aarav.id), "None"]
        )


def test_refusals_count_toward_the_login_throttle(
    dim_sso: sessionmaker[Session],
) -> None:
    _policy(dim_sso, True)
    from alita.throttle import PAIR_LIMIT

    for _ in range(PAIR_LIMIT):
        _login("aarav@dim.edu", WRONG_PASSWORD)
    _, response = _login("aarav@dim.edu")
    assert response.status_code == 429


def test_uncovered_domain_keeps_password(dim_sso: sessionmaker[Session]) -> None:
    password = secrets.token_urlsafe(16)
    with dim_sso() as db:
        guest = User(
            email="visiting@gmail.com",
            display_name="Visiting Faculty",
            password_hash=hash_password(password),
        )
        db.add(guest)
        db.flush()
        db.add(
            Membership(
                institution_id=_institution_id(db, "dim"),
                user_id=guest.id,
                role_code="faculty",
            )
        )
        db.commit()
    _policy(dim_sso, True)
    client, response = _login("visiting@gmail.com", password)
    assert response.status_code == 200, response.text
    assert client.get("/api/v1/auth/me").json()["institution"]["slug"] == "dim"


def test_disabled_provider_covers_nobody(dim_sso: sessionmaker[Session]) -> None:
    _policy(dim_sso, True)
    with dim_sso() as db:
        set_enabled(db, "dim-sso", False)
        db.commit()
        report = sign_in_policy_report(db, "dim")
    assert report.sso_only and report.providers == []
    _, response = _login("aarav@dim.edu")
    assert response.status_code == 200, response.text


def test_enabling_the_provider_again_ends_break_glass_sessions(
    dim_sso: sessionmaker[Session],
) -> None:
    # Break-glass by disabling the provider, someone signs in with a
    # password, then the provider comes back: that session must not
    # outlive the policy.
    _policy(dim_sso, True)
    with dim_sso() as db:
        set_enabled(db, "dim-sso", False)
        db.commit()
    client, response = _login("aarav@dim.edu")
    assert response.status_code == 200, response.text
    assert client.get("/api/v1/auth/me").status_code == 200
    with dim_sso() as db:
        set_enabled(db, "dim-sso", True)
        db.commit()
        enabled = db.scalars(
            select(AuditLog).where(AuditLog.action == "sso.provider_enabled")
        ).one()
    assert client.get("/api/v1/auth/me").status_code == 401
    assert enabled.details["ended_sessions"] == 1
    assert _login("aarav@dim.edu")[1].status_code == 403


def test_adding_a_provider_under_the_policy_ends_newly_covered_sessions(
    dim_sso: sessionmaker[Session], login
) -> None:  # type: ignore[no-untyped-def]
    with dim_sso() as db:
        dim = _institution_id(db, "dim")
        db.add(User(email="guest@partner.example", display_name="Guest"))
        db.flush()
        guest = db.scalars(
            select(User).where(User.email == "guest@partner.example")
        ).one()
        guest.password_hash = hash_password(DEMO_PASSWORD)
        db.add(Membership(institution_id=dim, user_id=guest.id, role_code="student"))
        db.commit()
    _policy(dim_sso, True)
    client, response = _login("guest@partner.example")
    assert response.status_code == 200, response.text
    with dim_sso() as db:
        _provider(db, slug="dim-partner", domain="partner.example")
        db.commit()
    assert client.get("/api/v1/auth/me").status_code == 401


def test_operator_turns_policy_off_as_break_glass(
    dim_sso: sessionmaker[Session],
) -> None:
    _policy(dim_sso, True)
    assert _login("admin@dim.edu")[1].status_code == 403
    report = _policy(dim_sso, False)
    assert report.changed and not report.sso_only
    assert _login("admin@dim.edu")[1].status_code == 200
    with dim_sso() as db:
        changes = list(
            db.scalars(
                select(AuditLog)
                .where(AuditLog.action == "sso.policy_changed")
                .order_by(AuditLog.occurred_at)
            )
        )
        dim = _institution_id(db, "dim")
    assert [c.details["sso_only"] for c in changes] == [True, False]
    assert all(c.institution_id == dim and c.actor_id is None for c in changes)
    assert changes[0].details["previous"] is False


def test_policy_needs_an_enabled_provider(
    session_factory: sessionmaker[Session],
) -> None:
    with session_factory() as db:
        with pytest.raises(ConfigError, match="no enabled sign-in provider"):
            set_sign_in_policy(db, "dim", sso_only=True)
        with pytest.raises(ConfigError):
            set_sign_in_policy(db, "nope", sso_only=True)
        _provider(db)
        set_enabled(db, "dim-sso", False)
        with pytest.raises(ConfigError):
            set_sign_in_policy(db, "dim", sso_only=True)
        assert not db.scalars(
            select(AuditLog).where(AuditLog.action == "sso.policy_changed")
        ).all()


def test_setting_the_same_value_changes_nothing(
    dim_sso: sessionmaker[Session],
) -> None:
    _policy(dim_sso, True)
    again = _policy(dim_sso, True)
    assert not again.changed and again.sso_only
    with dim_sso() as db:
        assert (
            len(
                db.scalars(
                    select(AuditLog).where(AuditLog.action == "sso.policy_changed")
                ).all()
            )
            == 1
        )


def test_turning_on_ends_sessions_and_setup_links_of_covered_members(
    dim_sso: sessionmaker[Session], login
) -> None:  # type: ignore[no-untyped-def]
    student = login("aarav@dim.edu")
    other_tenant = login("student@northfield.edu")
    admin = login("admin@dim.edu")
    csv = "email,name,role,courses\nisha@dim.edu,Isha Kapoor,student,SM-401\n"
    token = (
        admin.post("/api/v1/admin/roster/import", json={"csv": csv})
        .json()["setup_links"][0]["link"]
        .rsplit("/", 1)[-1]
    )
    report = _policy(dim_sso, True)
    assert report.revoked_setup_links == 1
    assert report.ended_sessions == 2  # Aarav's and the admin's
    assert student.get("/api/v1/auth/me").status_code == 401
    assert admin.get("/api/v1/auth/me").status_code == 401
    # Another institution's member keeps their session.
    assert other_tenant.get("/api/v1/auth/me").status_code == 200
    gone = TestClient(app).post(
        "/api/v1/auth/setup-password/check", json={"token": token}
    )
    assert gone.status_code == 410


def test_link_issued_before_the_policy_says_why_it_stopped(
    dim_sso: sessionmaker[Session], login
) -> None:  # type: ignore[no-untyped-def]
    admin = login("admin@dim.edu")
    csv = "email,name,role,courses\nisha@dim.edu,Isha Kapoor,student,SM-401\n"
    token = (
        admin.post("/api/v1/admin/roster/import", json={"csv": csv})
        .json()["setup_links"][0]["link"]
        .rsplit("/", 1)[-1]
    )
    # Turned on without the revocation the operator command does, so the
    # check at the moment of use is what stops the link.
    with dim_sso() as db:
        dim = db.scalar(select(Institution).where(Institution.slug == "dim"))
        assert dim is not None
        sign_in_policy.set_sso_only(dim, True)
        db.commit()
    response = TestClient(app).post(
        "/api/v1/auth/setup-password",
        json={"token": token, "password": secrets.token_urlsafe(16)},
    )
    assert response.status_code == 410
    assert response.json()["detail"] == sign_in_policy.SETUP_LINK_OFF
    with dim_sso() as db:
        isha = db.scalar(select(User).where(User.email == "isha@dim.edu"))
        assert isha is not None and isha.password_hash is None
        refused = db.scalar(
            select(AuditLog).where(AuditLog.action == "account.setup_refused")
        )
        assert refused is not None and refused.target_id == str(isha.id)
        assert refused.institution_id == _institution_id(db, "dim")


def _office_admin(factory: sessionmaker[Session]) -> TestClient:
    """A DIM admin whose email is outside the covered domain."""
    with factory() as db:
        password = secrets.token_urlsafe(16)
        keeper = User(
            email="office@dim-office.org",
            display_name="Programme Office",
            password_hash=hash_password(password),
        )
        db.add(keeper)
        db.flush()
        db.add(
            Membership(
                institution_id=_institution_id(db, "dim"),
                user_id=keeper.id,
                role_code="institution_admin",
            )
        )
        db.commit()
    office, response = _login("office@dim-office.org", password)
    assert response.status_code == 200, response.text
    # An admin: the first password sign-in sets up two-step sign-in.
    complete_login(office, response.json(), "office@dim-office.org", factory)
    office.headers.update(CSRF)
    return office


def test_no_setup_links_for_covered_people(dim_sso: sessionmaker[Session]) -> None:
    _policy(dim_sso, True)
    office = _office_admin(dim_sso)
    csv = (
        "email,name,role,courses\n"
        "isha@dim.edu,Isha Kapoor,student,SM-401\n"
        "guest@gmail.com,Guest Student,student,SM-401\n"
    )
    preview = office.post("/api/v1/admin/roster/preview", json={"csv": csv}).json()
    notes = {r["email"]: r["notes"] for r in preview["rows"]}
    assert notes["isha@dim.edu"] == [
        "Signs in with the institution account only, so no setup link is issued."
    ]
    assert notes["guest@gmail.com"] == []
    result = office.post("/api/v1/admin/roster/import", json={"csv": csv}).json()
    assert [link["email"] for link in result["setup_links"]] == ["guest@gmail.com"]
    with dim_sso() as db:
        isha = db.scalar(select(User).where(User.email == "isha@dim.edu"))
        assert isha is not None
        assert not db.scalars(
            select(AccountSetupToken).where(AccountSetupToken.user_id == isha.id)
        ).all()
    members = {m["email"]: m for m in office.get("/api/v1/admin/members").json()}
    assert members["isha@dim.edu"]["sign_in"] == "institution"
    assert members["guest@gmail.com"]["sign_in"] == "any"
    assert members["office@dim-office.org"]["sign_in"] == "any"
    refused = office.post(
        f"/api/v1/admin/members/{members['isha@dim.edu']['id']}/setup-link"
    )
    assert refused.status_code == 409
    assert refused.json()["detail"] == sign_in_policy.ISSUE_REFUSED
    allowed = office.post(
        f"/api/v1/admin/members/{members['guest@gmail.com']['id']}/setup-link"
    )
    assert allowed.status_code == 200
    status = office.get("/api/v1/admin/sign-in-policy").json()
    assert status["sso_only"] is True and status["in_effect"] is True
    assert status["covered_domains"] == ["dim.edu"]
    assert status["providers"] == [{"name": "DIM sign-in", "domains": ["dim.edu"]}]


def test_policy_status_is_read_only_for_admins(
    dim_sso: sessionmaker[Session], login
) -> None:  # type: ignore[no-untyped-def]
    admin = login("admin@dim.edu")
    assert admin.get("/api/v1/admin/sign-in-policy").json()["sso_only"] is False
    for method in ("post", "put", "patch"):
        response = getattr(admin, method)(
            "/api/v1/admin/sign-in-policy", json={"sso_only": True}
        )
        assert response.status_code == 405
    faculty = login("ananya.rao@dim.edu")
    assert faculty.get("/api/v1/admin/sign-in-policy").status_code == 403
    # Admin settings that share the configuration column leave it alone.
    _policy(dim_sso, True)
    office = _office_admin(dim_sso)
    saved = office.put(
        "/api/v1/admin/aol/settings",
        json={"meets_at": 55, "exceeds_at": 85, "sign_in": {"sso_only": False}},
    )
    assert saved.status_code == 422
    saved = office.put(
        "/api/v1/admin/aol/settings", json={"meets_at": 55, "exceeds_at": 85}
    )
    assert saved.status_code == 200, saved.text
    with dim_sso() as db:
        dim = db.scalar(select(Institution).where(Institution.slug == "dim"))
        assert dim is not None and sign_in_policy.sso_only(dim)
        assert dim.configuration["aol"]["meets_at"] == 55


def test_multi_institution_person_signs_in_where_passwords_are_allowed(
    dim_sso: sessionmaker[Session],
) -> None:
    with dim_sso() as db:
        aarav = db.scalar(select(User).where(User.email == "aarav@dim.edu"))
        assert aarav is not None
        db.add(
            Membership(
                institution_id=_institution_id(db, "nbs"),
                user_id=aarav.id,
                role_code="student",
            )
        )
        db.commit()
    # Today the oldest membership wins: DIM.
    client, response = _login("aarav@dim.edu")
    assert response.status_code == 200
    assert client.get("/api/v1/auth/me").json()["institution"]["slug"] == "dim"
    _policy(dim_sso, True)
    # A password never opens DIM now, but Northfield allows passwords.
    client, response = _login("aarav@dim.edu")
    assert response.status_code == 200, response.text
    assert client.get("/api/v1/auth/me").json()["institution"]["slug"] == "nbs"
    # A wrong password gets the same answer as any covered email.
    _, wrong = _login("aarav@dim.edu", WRONG_PASSWORD)
    assert wrong.status_code == 403
    with dim_sso() as db:
        assert len(_refusals(db)) == 1


def test_two_step_sign_in_opens_the_institution_the_password_step_chose(
    dim_sso: sessionmaker[Session],
) -> None:
    # Admin at Northfield (two-step required), student at DIM (older
    # membership, institution account only for dim.edu): finishing the
    # second step must open Northfield, never DIM.
    with dim_sso() as db:
        aarav = db.scalar(select(User).where(User.email == "aarav@dim.edu"))
        assert aarav is not None
        db.add(
            Membership(
                institution_id=_institution_id(db, "nbs"),
                user_id=aarav.id,
                role_code="institution_admin",
            )
        )
        db.commit()
    _policy(dim_sso, True)
    client, response = _login("aarav@dim.edu")
    assert response.status_code == 200, response.text
    assert response.json()["next"] == "mfa_enrol"
    complete_login(client, response.json(), "aarav@dim.edu", dim_sso)
    assert client.get("/api/v1/auth/me").json()["institution"]["slug"] == "nbs"
    # And again with the app set up: the code step opens Northfield too.
    client, response = _login("aarav@dim.edu")
    assert response.json()["next"] == "mfa_code"
    complete_login(client, response.json(), "aarav@dim.edu", dim_sso)
    assert client.get("/api/v1/auth/me").json()["institution"]["slug"] == "nbs"


def test_one_institutions_policy_never_affects_another(
    dim_sso: sessionmaker[Session],
) -> None:
    with dim_sso() as db:
        _provider(db, institution="nbs", slug="nbs-sso", domain="northfield.edu")
        db.commit()
    _policy(dim_sso, True)
    # DIM's policy leaves Northfield's members alone.
    for email in ("faculty@northfield.edu", "student@northfield.edu"):
        client, response = _login(email)
        assert response.status_code == 200, response.text
    # Northfield's policy leaves DIM's (uncovered after DIM turns it off).
    _policy(dim_sso, False)
    _policy(dim_sso, True, institution="nbs")
    assert _login("aarav@dim.edu")[1].status_code == 200
    assert _login("student@northfield.edu")[1].status_code == 403
    with dim_sso() as db:
        nbs = _institution_id(db, "nbs")
        dim = _institution_id(db, "dim")
        refused = _refusals(db)
        assert [r.institution_id for r in refused] == [nbs]
        assert refused[0].details["provider"] == "nbs-sso"
        dim_row = db.get(Institution, dim)
        assert dim_row is not None and not sign_in_policy.sso_only(dim_row)


def test_a_provider_for_another_tenants_domain_covers_only_its_own_members(
    dim_sso: sessionmaker[Session],
) -> None:
    """Northfield's people are not DIM members, so DIM's policy on a domain
    they use leaves them a password into Northfield."""
    with dim_sso() as db:
        _provider(db, slug="dim-partner", domain="northfield.edu")
        db.commit()
    _policy(dim_sso, True)
    client, response = _login("student@northfield.edu")
    assert response.status_code == 200, response.text
    assert client.get("/api/v1/auth/me").json()["institution"]["slug"] == "nbs"


def test_operator_command(
    dim_sso: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import alita.database

    monkeypatch.setattr(alita.database, "SessionLocal", dim_sso)
    assert main(["policy", "dim"]) == 0
    assert "password allowed" in capsys.readouterr().out
    assert main(["policy", "dim", "--sso-only", "on"]) == 0
    out = capsys.readouterr().out
    assert "is now: institution account only" in out
    assert "Enabled providers: dim-sso" in out
    assert main(["policy", "nbs", "--sso-only", "on"]) == 2
    assert "no enabled sign-in provider" in capsys.readouterr().err
    assert main(["disable", "dim-sso"]) == 0
    assert "passwords again" in capsys.readouterr().out
    assert main(["policy", "dim", "--sso-only", "off"]) == 0
    with dim_sso() as db:
        dim = db.scalar(select(Institution).where(Institution.slug == "dim"))
        assert dim is not None and not sign_in_policy.sso_only(dim)


def test_institution_sign_in_still_works_under_the_policy(
    monkeypatch: pytest.MonkeyPatch, session_factory: sessionmaker[Session]
) -> None:
    from test_sso import CLIENT_ID, ISSUER, SECRET, SECRET_ENV, FakeProvider

    from alita import oidc

    fake = FakeProvider()
    monkeypatch.setattr(oidc, "http_get_json", fake.get_json)
    monkeypatch.setattr(oidc, "http_post_form", fake.post_form)
    monkeypatch.setattr(oidc, "_discovery_cache", {})
    monkeypatch.setattr(oidc, "_jwks_cache", {})
    monkeypatch.setenv(SECRET_ENV, SECRET)
    with session_factory() as db:
        add_provider(
            db,
            institution_slug="dim",
            slug="dim-sso",
            name="DIM single sign-on",
            issuer=ISSUER,
            client_id=CLIENT_ID,
            secret_env=SECRET_ENV,
            domains=["dim.edu"],
        )
        db.commit()
    _policy(session_factory, True)
    fake.claims = {"sub": "sub-aarav", "email": "aarav@dim.edu"}
    client = TestClient(app)
    start = client.get("/api/v1/auth/oidc/dim-sso/start", follow_redirects=False)
    assert start.status_code == 303, start.text
    done = client.get(fake.authorize(start.headers["location"]), follow_redirects=False)
    assert "sso=" not in done.headers["location"]
    me = client.get("/api/v1/auth/me").json()
    assert me["user"]["email"] == "aarav@dim.edu"
    assert me["institution"]["configuration"]["sign_in"] == {"sso_only": True}
