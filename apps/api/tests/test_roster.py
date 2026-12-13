"""Bulk roster import and account setup links."""

import secrets

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from alita.main import app
from alita.models import AccountSetupToken, AuditLog, Membership, UnitMembership, User

ADMIN = "admin@dim.edu"
# Made per run so no password-like literal sits in the repository.
NEW_PASSWORD = secrets.token_urlsafe(12)
OTHER_PASSWORD = secrets.token_urlsafe(12)
CSV = (
    "Email,Name,Role,Courses,Roll Number\n"
    "isha@dim.edu,Isha Kapoor,student,SM-401;PGP-2025-A,PGP25A101\n"
    "NEEL@dim.edu,Neel Joshi,Student,sm-401,PGP25A102\n"
    "farah.khan@dim.edu,Prof. Farah Khan,faculty,MR-402,\n"
)


def _token(link: str) -> str:
    return link.rsplit("/", 1)[-1]


def test_preview_plans_rows_without_writing(
    login, session_factory: sessionmaker[Session]
) -> None:  # type: ignore[no-untyped-def]
    admin = login(ADMIN)
    response = admin.post("/api/v1/admin/roster/preview", json={"csv": CSV})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["summary"] == {
        "rows": 3,
        "create": 3,
        "update": 0,
        "unchanged": 0,
        "error": 0,
    }
    neel = body["rows"][1]
    assert neel["email"] == "neel@dim.edu"
    assert neel["role"] == "student"
    assert neel["courses"] == ["SM-401"]
    with session_factory() as db:
        assert db.scalar(select(User).where(User.email == "isha@dim.edu")) is None


def test_import_creates_accounts_enrolments_and_setup_links(
    login, session_factory: sessionmaker[Session]
) -> None:  # type: ignore[no-untyped-def]
    admin = login(ADMIN)
    response = admin.post("/api/v1/admin/roster/import", json={"csv": CSV})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["summary"]["create"] == 3
    links = {link["email"]: link for link in body["setup_links"]}
    assert set(links) == {"isha@dim.edu", "neel@dim.edu", "farah.khan@dim.edu"}
    assert "/#/setup-password/" in links["isha@dim.edu"]["link"]

    with session_factory() as db:
        isha = db.scalar(select(User).where(User.email == "isha@dim.edu"))
        assert isha is not None and isha.password_hash is None
        m = db.scalar(select(Membership).where(Membership.user_id == isha.id))
        assert m is not None
        assert (m.role_code, m.external_ref) == ("student", "PGP25A101")
        units = db.scalars(
            select(UnitMembership.role).where(UnitMembership.user_id == isha.id)
        ).all()
        assert sorted(units) == ["student", "student"]
        # Only hashes are stored, and the audit trail holds no token.
        token = _token(links["isha@dim.edu"]["link"])
        stored = db.scalars(select(AccountSetupToken.token_hash)).all()
        assert token not in stored and len(stored) == 3
        actions = db.scalars(select(AuditLog.action)).all()
        assert "roster.import" in actions
        assert actions.count("account.setup_link_issued") == 3
        for details in db.scalars(select(AuditLog.details)):
            assert token not in str(details)

    # The new account can't sign in before setup.
    anon = TestClient(app)
    assert (
        anon.post(
            "/api/v1/auth/login", json={"email": "isha@dim.edu", "password": "x"}
        ).status_code
        == 401
    )

    # The new student sees the course's published assessment after setup.
    check = anon.post("/api/v1/auth/setup-password/check", json={"token": token})
    assert check.status_code == 200
    assert check.json()["display_name"] == "Isha Kapoor"
    done = anon.post(
        "/api/v1/auth/setup-password",
        json={"token": token, "password": NEW_PASSWORD},
    )
    assert done.status_code == 200, done.text
    student = TestClient(app)
    assert (
        student.post(
            "/api/v1/auth/login",
            json={"email": "isha@dim.edu", "password": NEW_PASSWORD},
        ).status_code
        == 200
    )
    titles = [a["title"] for a in student.get("/api/v1/assignments").json()]
    assert "Term Project: Market-entry strategy" in titles

    # The link is single use.
    again = anon.post(
        "/api/v1/auth/setup-password",
        json={"token": token, "password": OTHER_PASSWORD},
    )
    assert again.status_code == 410


def test_reimport_is_idempotent_and_adds_only_new_enrolments(
    login,
) -> None:  # type: ignore[no-untyped-def]
    admin = login(ADMIN)
    assert admin.post("/api/v1/admin/roster/import", json={"csv": CSV}).status_code
    second = (
        "email,role,courses\n"
        "isha@dim.edu,student,SM-401;MR-402\n"
        "neel@dim.edu,student,SM-401\n"
    )
    body = admin.post("/api/v1/admin/roster/preview", json={"csv": second}).json()
    assert [r["action"] for r in body["rows"]] == ["update", "unchanged"]
    assert "Account not set up yet." in body["rows"][0]["notes"]
    result = admin.post("/api/v1/admin/roster/import", json={"csv": second}).json()
    # Existing people never get a new link from an import.
    assert result["setup_links"] == []


def test_existing_member_can_be_enrolled_by_email(
    login, session_factory: sessionmaker[Session]
) -> None:  # type: ignore[no-untyped-def]
    admin = login(ADMIN)
    csv = "email,name,role,courses\nananya.rao@dim.edu,Someone Else,faculty,MR-402\n"
    body = admin.post("/api/v1/admin/roster/preview", json={"csv": csv}).json()
    row = body["rows"][0]
    assert row["action"] == "update"
    assert any("stays as is" in n for n in row["notes"])
    assert admin.post("/api/v1/admin/roster/import", json={"csv": csv}).status_code
    with session_factory() as db:
        rao = db.scalar(select(User).where(User.email == "ananya.rao@dim.edu"))
        assert rao is not None and rao.display_name == "Prof. Ananya Rao"


def test_row_errors_block_the_whole_file(
    login, session_factory: sessionmaker[Session]
) -> None:  # type: ignore[no-untyped-def]
    admin = login(ADMIN)
    csv = (
        "email,name,role,courses,roll_number\n"
        "ok@dim.edu,Fine Person,student,SM-401,\n"
        "not-an-email,Bad Email,student,,\n"
        "ok@dim.edu,Duplicate,student,,\n"
        "boss@dim.edu,Would Be Admin,institution_admin,,\n"
        "ghost@dim.edu,Ghost,student,XX-999,\n"
        "noname@dim.edu,,student,,\n"
        "aarav@dim.edu,Aarav,faculty,,\n"
        "student@northfield.edu,Alex Kim,student,,\n"
        "taken@dim.edu,Taken Roll,student,,PGP25A001\n"
    )
    response = admin.post("/api/v1/admin/roster/import", json={"csv": csv})
    assert response.status_code == 422
    detail = response.json()["detail"]
    errors = {r["name"] or r["email"]: " ".join(r["errors"]) for r in detail["rows"]}
    assert errors["Fine Person"] == ""
    assert "valid" in errors["Bad Email"]
    assert "Role must be" in errors["Would Be Admin"]
    assert "XX-999" in errors["Ghost"]
    assert "Name is needed" in errors["noname@dim.edu"]
    assert "another role" in errors["Aarav"]
    assert "another institution" in errors["Alex Kim"]
    assert "Roll number already belongs" in errors["Taken Roll"]
    assert "Same email as line 2" in errors["Duplicate"]
    with session_factory() as db:
        assert db.scalar(select(User).where(User.email == "ok@dim.edu")) is None
        rejected = db.scalar(
            select(AuditLog).where(
                AuditLog.action == "roster.import", AuditLog.outcome == "rejected"
            )
        )
        assert rejected is not None


def test_unreadable_files_are_refused(login) -> None:  # type: ignore[no-untyped-def]
    admin = login(ADMIN)
    for csv, expected in [
        ("name,courses\nA,SM-401\n", "email, role"),
        ("email,role\n", "no people"),
        ("   \n", "empty"),
    ]:
        response = admin.post("/api/v1/admin/roster/preview", json={"csv": csv})
        assert response.status_code == 422
        assert expected in response.json()["detail"]


def test_only_institution_admins_can_import(login) -> None:  # type: ignore[no-untyped-def]
    for email in ("ananya.rao@dim.edu", "aarav@dim.edu"):
        client = login(email)
        assert (
            client.post("/api/v1/admin/roster/preview", json={"csv": CSV}).status_code
            == 403
        )


def test_import_is_scoped_to_the_admins_institution(
    login,
) -> None:  # type: ignore[no-untyped-def]
    # A dim.edu admin can't enrol people in another tenant's course.
    admin = login(ADMIN)
    csv = "email,name,role,courses\nx@dim.edu,X Person,student,ST-501\n"
    body = admin.post("/api/v1/admin/roster/preview", json={"csv": csv}).json()
    assert "ST-501" in " ".join(body["rows"][0]["errors"])


def test_setup_link_reissue_revokes_old_link_and_never_targets_active_accounts(
    login, session_factory: sessionmaker[Session]
) -> None:  # type: ignore[no-untyped-def]
    admin = login(ADMIN)
    links = admin.post("/api/v1/admin/roster/import", json={"csv": CSV}).json()[
        "setup_links"
    ]
    isha = next(link for link in links if link["email"] == "isha@dim.edu")
    fresh = admin.post(f"/api/v1/admin/members/{isha['user_id']}/setup-link")
    assert fresh.status_code == 200, fresh.text
    anon = TestClient(app)
    old = anon.post(
        "/api/v1/auth/setup-password/check", json={"token": _token(isha["link"])}
    )
    assert old.status_code == 410
    new = anon.post(
        "/api/v1/auth/setup-password/check",
        json={"token": _token(fresh.json()["link"])},
    )
    assert new.status_code == 200

    members = admin.get("/api/v1/admin/members").json()
    status = {m["email"]: m["account"] for m in members}
    assert status["isha@dim.edu"] == "setup_pending"
    assert status["aarav@dim.edu"] == "active"

    with session_factory() as db:
        aarav = db.scalar(select(User).where(User.email == "aarav@dim.edu"))
        other = db.scalar(select(User).where(User.email == "student@northfield.edu"))
        assert aarav is not None and other is not None
    # An account already in use: refused, so an admin can't take it over.
    assert admin.post(f"/api/v1/admin/members/{aarav.id}/setup-link").status_code == (
        409
    )
    # Another tenant's member: not found.
    assert admin.post(f"/api/v1/admin/members/{other.id}/setup-link").status_code == (
        404
    )


def test_setup_password_rules(login) -> None:  # type: ignore[no-untyped-def]
    admin = login(ADMIN)
    link = admin.post("/api/v1/admin/roster/import", json={"csv": CSV}).json()[
        "setup_links"
    ][0]
    token = _token(link["link"])
    anon = TestClient(app)
    short = anon.post(
        "/api/v1/auth/setup-password", json={"token": token, "password": "short"}
    )
    assert short.status_code == 422
    same = anon.post(
        "/api/v1/auth/setup-password",
        json={"token": token, "password": link["email"].upper()},
    )
    assert same.status_code == 422
    bogus = anon.post(
        "/api/v1/auth/setup-password/check", json={"token": "not-a-real-token"}
    )
    assert bogus.status_code == 410
