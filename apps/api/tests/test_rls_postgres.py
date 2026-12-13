"""PostgreSQL row-level security (migration 0010) with the API and the
background worker acting as the non-owner role alita_app.

Skipped unless ALITA_TEST_PG_URL points at an EMPTY PostgreSQL database with
pgvector available (the test creates and drops every table in it). The
connecting role must be a superuser or have CREATEROLE, e.g.

    ALITA_TEST_PG_URL=postgresql+psycopg://alita@localhost:5432/alita_test \\
        pytest apps/api/tests/test_rls_postgres.py
"""

from __future__ import annotations

import dataclasses
import logging
import os
import uuid
from collections.abc import Iterator
from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, select, text
from sqlalchemy.exc import DBAPIError, ProgrammingError
from sqlalchemy.orm import Session, sessionmaker

from alita import config, mfa, oidc, rls
from alita.database import get_db
from alita.demo import samples
from alita.main import app
from alita.models import (
    AccountSetupToken,
    AuditLog,
    ExternalIdentity,
    Institution,
    Membership,
    MfaChallenge,
    OrgUnit,
    User,
    UserMfaFactor,
    UserMfaRecoveryCode,
)
from alita.security import hash_token
from alita.seed import DEMO_PASSWORD, seed
from alita.sso import add_provider

PG_URL = os.getenv("ALITA_TEST_PG_URL")
pytestmark = pytest.mark.skipif(not PG_URL, reason="ALITA_TEST_PG_URL not set")

CSRF = {"x-alita-csrf": "1"}
APPEND_ONLY = {
    "audit_logs",
    "blind_marks",
    "calibration_items",
    "criterion_recommendations",
    "interview_turns",
    "recording_deletions",
    "score_decisions",
}


@pytest.fixture(scope="module")
def schema() -> Iterator[str]:
    from rls_support import alembic, migrate_fresh

    url = PG_URL or ""
    migrate_fresh(url)
    try:
        yield url
    finally:
        alembic(url, "downgrade", "base")


@pytest.fixture
def owner(schema: str) -> Iterator[sessionmaker[Session]]:
    """The migration/owner role: bypasses RLS, used to seed and to check."""
    from rls_support import reset_data

    engine = create_engine(schema)
    reset_data(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as db:
        seed(db)
    try:
        yield factory
    finally:
        engine.dispose()


@pytest.fixture
def app_db(
    schema: str, owner: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> Iterator[sessionmaker[Session]]:
    """Sessions as alita_app with DB_RLS on; the API uses them too."""
    from rls_support import app_engine, app_sessions

    monkeypatch.setattr(
        config, "settings", dataclasses.replace(config.settings, db_rls=True)
    )
    engine = app_engine(schema)
    factory = app_sessions(engine)

    def override() -> Iterator[Session]:
        db = factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override
    try:
        yield factory
    finally:
        app.dependency_overrides.pop(get_db, None)
        engine.dispose()


def _institution(owner: sessionmaker[Session], slug: str) -> uuid.UUID:
    with owner() as db:
        found = db.scalar(select(Institution.id).where(Institution.slug == slug))
    assert found is not None
    return found


def _count(db: Session, table: str, where: str = "true", **params: Any) -> int:
    return int(
        db.execute(
            text(f"SELECT count(*) FROM {table} WHERE {where}"), params
        ).scalar_one()
    )


def _login(email: str, password: str = DEMO_PASSWORD) -> TestClient:
    client = TestClient(app)
    response = client.post(
        "/api/v1/auth/login", json={"email": email, "password": password}
    )
    assert response.status_code == 200, response.text
    if response.json().get("next"):
        from mfa_support import complete_login

        owner = create_engine(PG_URL or "")
        try:
            complete_login(
                client,
                response.json(),
                email,
                sessionmaker(bind=owner, expire_on_commit=False),
            )
        finally:
            owner.dispose()
    client.headers.update(CSRF)
    return client


# ---------------------------------------------------------------------------
# The database objects


def test_every_tenant_table_is_protected_and_the_role_is_least_privilege(
    owner: sessionmaker[Session], app_db: sessionmaker[Session]
) -> None:
    with owner() as db:
        tenant_tables = set(
            db.scalars(
                text(
                    "SELECT table_name FROM information_schema.columns "
                    "WHERE table_schema = current_schema() "
                    "AND column_name = 'institution_id'"
                )
            )
        )
        assert tenant_tables == set(rls.TENANT_TABLES)
        flags = {
            r.relname: (r.relrowsecurity, r.relforcerowsecurity)
            for r in db.execute(
                text(
                    "SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class "
                    "WHERE relname = ANY(:t) AND relkind = 'r'"
                ),
                {"t": list(tenant_tables)},
            )
        }
        assert flags == {t: (True, False) for t in tenant_tables}
        isolated = set(
            db.scalars(
                text(
                    "SELECT tablename FROM pg_policies "
                    "WHERE policyname = 'tenant_isolation'"
                )
            )
        )
        assert isolated == tenant_tables

        def can(table: str, privilege: str) -> bool:
            return bool(
                db.execute(
                    text("SELECT has_table_privilege(:r, :t, :p)"),
                    {"r": rls.APP_ROLE, "t": table, "p": privilege},
                ).scalar_one()
            )

        for table in APPEND_ONLY:
            assert can(table, "INSERT") and can(table, "SELECT")
            assert not can(table, "UPDATE") and not can(table, "DELETE")
        assert can("identity_providers", "SELECT")
        assert not can("identity_providers", "INSERT")
        # Only the settings column, and only the current institution's row
        # (policy own_institution_settings, tested below).
        assert not can("institutions", "UPDATE")
        assert not can("institutions", "INSERT") and not can("institutions", "DELETE")

        def can_column(table: str, column: str, privilege: str) -> bool:
            return bool(
                db.execute(
                    text("SELECT has_column_privilege(:r, :t, :c, :p)"),
                    {"r": rls.APP_ROLE, "t": table, "c": column, "p": privilege},
                ).scalar_one()
            )

        assert can_column("institutions", "configuration", "UPDATE")
        assert not can_column("institutions", "name", "UPDATE")
        assert not can_column("institutions", "slug", "UPDATE")
        # Newer tenant tables: goals are retired, never deleted; mappings
        # are added and removed; jobs are never deleted by the application.
        assert can("learning_goals", "UPDATE")
        assert not can("learning_goals", "DELETE")
        assert can("criterion_learning_goals", "DELETE")
        assert can("criterion_learning_goals", "INSERT")
        assert not can("criterion_learning_goals", "UPDATE")
        for privilege in ("SELECT", "INSERT", "UPDATE"):
            assert can("background_jobs", privilege)
        assert not can("background_jobs", "DELETE")
        # The worker's two ways past tenant_isolation: SECURITY DEFINER,
        # pinned search_path, executable by alita_app and not by PUBLIC.
        functions = db.execute(
            text(
                "SELECT p.proname, p.prosecdef, p.proconfig, p.proacl::text AS acl "
                "FROM pg_proc p WHERE p.proname IN "
                "('alita_claim_job', 'alita_stale_jobs')"
            )
        ).all()
        assert {f.proname for f in functions} == {
            "alita_claim_job",
            "alita_stale_jobs",
        }
        for f in functions:
            assert f.prosecdef
            assert f.proconfig == ["search_path=pg_catalog, pg_temp"]
            assert "alita_app=X/" in f.acl
            assert not any(
                entry.startswith("=") for entry in f.acl.strip("{}").split(",")
            )
        assert not can("users", "DELETE")
        assert not can("alembic_version", "SELECT")
        for table in tenant_tables | {"users", "institutions", "login_attempts"}:
            assert not can(table, "TRUNCATE") and not can(table, "REFERENCES")
        role = db.execute(
            text(
                "SELECT rolsuper, rolbypassrls, rolcanlogin FROM pg_roles "
                "WHERE rolname = :r"
            ),
            {"r": rls.APP_ROLE},
        ).one()
        # Created without a password or login; the operator decides.
        assert tuple(role) == (False, False, False)
        assert not db.execute(
            text("SELECT has_schema_privilege(:r, current_schema(), 'CREATE')"),
            {"r": rls.APP_ROLE},
        ).scalar_one()
        # The owner (superuser here) is not subject to RLS, and the check
        # says so.
        assert rls.enforcement_problems(db.connection())

    with app_db() as db:
        assert rls.enforcement_problems(db.connection()) == []
        with pytest.raises(ProgrammingError, match="permission denied"):
            db.execute(text("CREATE TABLE sneaky (id int)"))


# ---------------------------------------------------------------------------
# Reads and writes as alita_app


def test_unfiltered_queries_see_only_the_current_institution(
    owner: sessionmaker[Session], app_db: sessionmaker[Session]
) -> None:
    dim = _institution(owner, "dim")
    nbs = _institution(owner, "nbs")
    with owner() as db:
        dim_units = _count(db, "organization_units", "institution_id = :i", i=dim)
        assert _count(db, "organization_units", "institution_id = :i", i=nbs) > 0

    with app_db() as db:
        rls.bind(db, institution_id=dim)
        # No WHERE institution_id: the database filters anyway.
        units = db.scalars(select(OrgUnit)).all()
        assert len(units) == dim_units
        assert {u.institution_id for u in units} == {dim}
        for table in rls.TENANT_TABLES:
            assert _count(db, table, "institution_id IS DISTINCT FROM :i", i=dim) == 0
        # Handlers commit and keep going: the context is applied again to
        # the next transaction.
        db.commit()
        assert _count(db, "organization_units") == dim_units
        # Rolling back does not lose it either.
        db.rollback()
        assert _count(db, "organization_units") == dim_units
        # An unfiltered UPDATE touches only this institution's rows.
        changed = db.execute(text("UPDATE organization_units SET name = name"))
        assert changed.rowcount == dim_units  # type: ignore[attr-defined]
        db.rollback()

        rls.bind(db, institution_id=nbs)
        assert {u.institution_id for u in db.scalars(select(OrgUnit))} == {nbs}


def test_only_the_current_institution_settings_can_change(
    owner: sessionmaker[Session], app_db: sessionmaker[Session]
) -> None:
    dim = _institution(owner, "dim")
    nbs = _institution(owner, "nbs")
    with app_db() as db:
        rls.bind(db, institution_id=dim)
        # An unfiltered UPDATE (an application bug) reaches only this
        # institution's row; every institution stays readable.
        changed = db.execute(
            text("UPDATE institutions SET configuration = '{\"x\": 1}'::jsonb")
        )
        assert changed.rowcount == 1  # type: ignore[attr-defined]
        assert _count(db, "institutions") == 2
        db.commit()
        with pytest.raises(ProgrammingError, match="permission denied"):
            db.execute(text("UPDATE institutions SET name = 'Renamed'"))
        db.rollback()
    with owner() as db:
        configs = dict(
            db.execute(text("SELECT id, configuration FROM institutions")).all()
        )
    assert configs[dim] == {"x": 1}
    assert configs[nbs] != {"x": 1}


def test_nothing_is_visible_without_a_tenant_context(
    owner: sessionmaker[Session], app_db: sessionmaker[Session]
) -> None:
    with owner() as db:
        assert _count(db, "organization_units") > 0
        assert _count(db, "audit_logs") > 0
    with app_db() as db:
        for table in rls.TENANT_TABLES:
            assert _count(db, table) == 0, table
        # Global tables are not tenant data and stay readable.
        assert _count(db, "institutions") == 2
        assert _count(db, "users") > 0


def test_writes_for_another_institution_are_refused(
    owner: sessionmaker[Session], app_db: sessionmaker[Session]
) -> None:
    dim = _institution(owner, "dim")
    nbs = _institution(owner, "nbs")
    with app_db() as db:
        rls.bind(db, institution_id=dim)
        db.add(OrgUnit(institution_id=nbs, kind="course", code="X-1", name="Planted"))
        with pytest.raises(ProgrammingError, match="row-level security"):
            db.flush()
        db.rollback()

        unit = db.scalars(select(OrgUnit)).first()
        assert unit is not None
        unit.institution_id = nbs
        with pytest.raises(ProgrammingError, match="row-level security"):
            db.flush()
        db.rollback()

        # Another institution's rows can't be changed or deleted, even by id.
        with owner() as odb:
            nbs_unit = odb.scalar(
                select(OrgUnit.id).where(OrgUnit.institution_id == nbs)
            )
        gone = db.execute(
            text("DELETE FROM unit_memberships WHERE unit_id = :u"), {"u": nbs_unit}
        )
        assert gone.rowcount == 0  # type: ignore[attr-defined]
        db.rollback()

        # Evidence tables are append-only for the role, not just by trigger.
        with pytest.raises(ProgrammingError, match="permission denied"):
            db.execute(text("UPDATE audit_logs SET action = 'x'"))
        db.rollback()
        with pytest.raises(ProgrammingError, match="permission denied"):
            db.execute(text("DELETE FROM score_decisions"))
        db.rollback()

        # Pre-authentication audit rows (no institution) can be written but
        # are visible to no institution.
        db.add(AuditLog(institution_id=None, action="test.platform", details={}))
        db.commit()
        assert _count(db, "audit_logs", "action = 'test.platform'") == 0
        db.add(AuditLog(institution_id=nbs, action="test.cross", details={}))
        with pytest.raises(ProgrammingError, match="row-level security"):
            db.commit()
        db.rollback()
    with owner() as db:
        assert _count(db, "audit_logs", "action = 'test.platform'") == 1
        assert _count(db, "audit_logs", "action = 'test.cross'") == 0


def test_context_never_leaks_through_a_pooled_connection(
    schema: str, owner: sessionmaker[Session], app_db: sessionmaker[Session]
) -> None:
    from rls_support import app_engine, app_sessions

    dim = _institution(owner, "dim")
    engine = app_engine(schema, pool_size=1)
    factory = app_sessions(engine)
    try:
        with factory() as db:
            rls.bind(db, institution_id=dim, user_id=uuid.uuid4())
            assert _count(db, "organization_units") > 0
            db.commit()
            assert _count(db, "organization_units") > 0
        # Same (only) pooled connection, next "request".
        with factory() as db:
            setting = db.execute(
                text("SELECT current_setting('app.institution_id', true)")
            ).scalar_one()
            assert setting in (None, "")
            assert _count(db, "organization_units") == 0
    finally:
        engine.dispose()


def test_hash_policies_show_only_the_presented_row(
    owner: sessionmaker[Session], app_db: sessionmaker[Session]
) -> None:
    dim = _institution(owner, "dim")
    with owner() as db:
        users = db.scalars(select(User).limit(2)).all()
        for n, user in enumerate(users):
            db.add(
                AccountSetupToken(
                    institution_id=dim,
                    user_id=user.id,
                    token_hash=hash_token(f"token-{n}"),
                    expires_at=oidc.now() + timedelta(days=1),
                )
            )
        db.commit()
    with app_db() as db:
        assert _count(db, "account_setup_tokens") == 0
        rls.bind(db, setup_token_hash=hash_token("token-0"))
        # Unfiltered, yet only the row whose hash was presented.
        rows = db.scalars(select(AccountSetupToken)).all()
        assert [r.token_hash for r in rows] == [hash_token("token-0")]
        rls.bind(db, setup_token_hash=hash_token("wrong"))
        assert _count(db, "account_setup_tokens") == 0
        # A proven person sees their own links, nobody else's.
        rls.bind(db, user_id=users[1].id)
        assert [r.user_id for r in db.scalars(select(AccountSetupToken))] == [
            users[1].id
        ]


def test_links_in_other_institutions_can_only_be_revoked(
    owner: sessionmaker[Session], app_db: sessionmaker[Session]
) -> None:
    """The person's own setup links elsewhere may be revoked (using a link,
    linking a provider identity), never re-opened, extended or re-keyed."""
    dim = _institution(owner, "dim")
    nbs = _institution(owner, "nbs")
    with owner() as db:
        user = db.scalars(select(User).limit(1)).one()
        revoked = AccountSetupToken(
            institution_id=nbs,
            user_id=user.id,
            token_hash=hash_token("revoked-elsewhere"),
            expires_at=oidc.now() - timedelta(days=1),
            revoked_at=oidc.now(),
        )
        open_link = AccountSetupToken(
            institution_id=nbs,
            user_id=user.id,
            token_hash=hash_token("open-elsewhere"),
            expires_at=oidc.now() + timedelta(days=1),
        )
        db.add_all([revoked, open_link])
        db.commit()
        revoked_id, open_id = revoked.id, open_link.id

    def change(sql: str, **params: Any) -> int:
        with app_db() as db:
            rls.bind(db, institution_id=dim, user_id=user.id)
            try:
                result = db.execute(text(sql), params)
                db.commit()
            except ProgrammingError:
                db.rollback()
                return -1
            return int(result.rowcount)  # type: ignore[attr-defined]

    reopen = (
        "UPDATE account_setup_tokens SET revoked_at = NULL, "
        "expires_at = now() + interval '1 year' WHERE id = :i"
    )
    assert change(reopen, i=revoked_id) == 0
    rekey = "UPDATE account_setup_tokens SET token_hash = 'planted' WHERE id = :i"
    assert change(rekey, i=open_id) == -1
    revoke = "UPDATE account_setup_tokens SET revoked_at = now() WHERE id = :i"
    assert change(revoke, i=open_id) == 1
    with owner() as db:
        rows = {
            r.id: r
            for r in db.scalars(
                select(AccountSetupToken).where(
                    AccountSetupToken.id.in_([revoked_id, open_id])
                )
            )
        }
    assert rows[revoked_id].revoked_at is not None
    assert rows[open_id].revoked_at is not None
    assert rows[open_id].institution_id == nbs
    assert rows[open_id].token_hash == hash_token("open-elsewhere")


def test_bind_is_a_no_op_unless_enabled(owner: sessionmaker[Session]) -> None:
    with owner() as db:
        rls.bind(db, institution_id=uuid.uuid4())
        assert rls.context(db) == {}
        with pytest.raises(ValueError, match="Unknown RLS setting"):
            rls.bind(db, tenant=uuid.uuid4())


# ---------------------------------------------------------------------------
# Real API flows through FastAPI as alita_app


def test_password_login_me_assignments_submission_and_review(
    owner: sessionmaker[Session], app_db: sessionmaker[Session]
) -> None:
    dim = _institution(owner, "dim")
    # A failed login is audited before any institution is known.
    client = TestClient(app)
    bad = client.post(
        "/api/v1/auth/login", json={"email": "aarav@dim.edu", "password": "nope"}
    )
    assert bad.status_code == 401

    faculty = _login("ananya.rao@dim.edu")
    courses = faculty.get("/api/v1/courses").json()
    course = next(c for c in courses if c["code"] == "SM-401")
    created = faculty.post(
        "/api/v1/assignments",
        json={
            "course_id": course["id"],
            "title": "RLS check",
            "kind": "capstone",
            "brief": "Recommend a pricing strategy.",
            "template_code": "mba_term_project",
            "viva_question_count": 5,
        },
    )
    assert created.status_code == 201, created.text
    assignment = faculty.post(
        f"/api/v1/assignments/{created.json()['id']}/publish"
    ).json()
    assert assignment["status"] == "published"

    student = _login("aarav@dim.edu")
    listed = student.get("/api/v1/assignments")
    assert listed.status_code == 200
    assert any(a["id"] == assignment["id"] for a in listed.json())
    sub = student.post(
        f"/api/v1/assignments/{assignment['id']}/submissions",
        files={"files": ("report.md", samples.STRONG_REPORT.encode(), "text/markdown")},
        data={"note": "Final version"},
    )
    assert sub.status_code == 201, sub.text
    interview = student.post(f"/api/v1/submissions/{sub.json()['id']}/interview")
    assert interview.status_code in (200, 201), interview.text
    review = faculty.get(f"/api/v1/submissions/{sub.json()['id']}")
    assert review.status_code == 200, review.text
    assert review.json()["evaluation"]["recommendations"]

    # Another institution's people see none of it.
    outsider = _login("faculty@northfield.edu")
    assert outsider.get(f"/api/v1/submissions/{sub.json()['id']}").status_code == 404
    assert all(
        a["id"] != assignment["id"] for a in outsider.get("/api/v1/assignments").json()
    )
    assert faculty.post("/api/v1/auth/logout").status_code == 200
    assert faculty.get("/api/v1/auth/me").status_code == 401

    admin = _login("admin@dim.edu")
    audit = admin.get("/api/v1/admin/audit")
    assert audit.status_code == 200, audit.text
    with owner() as db:
        failures = db.scalars(
            select(AuditLog).where(
                AuditLog.action == "auth.login", AuditLog.outcome == "failure"
            )
        ).all()
        assert failures and all(a.institution_id is None for a in failures)
        uploaded = db.scalars(
            select(AuditLog.institution_id).where(
                AuditLog.action == "submission.uploaded"
            )
        ).all()
        assert uploaded and set(uploaded) == {dim}


def test_two_step_rows_are_visible_only_to_their_person(
    owner: sessionmaker[Session], app_db: sessionmaker[Session]
) -> None:
    """user_mfa_factors, user_mfa_recovery_codes and mfa_challenges are
    global (no institution_id): migration 0011 keys them to app.user_id, and
    a challenge is found only by presenting its token hash."""
    dim = _institution(owner, "dim")
    challenge_hash = hash_token("a-challenge-token")
    with owner() as db:
        ids = dict(
            db.execute(
                select(User.email, User.id).where(
                    User.email.in_(["admin@dim.edu", "aarav@dim.edu"])
                )
            ).all()
        )
        admin, student = ids["admin@dim.edu"], ids["aarav@dim.edu"]
        for uid in (admin, student):
            db.add(UserMfaFactor(user_id=uid, secret="plain$" + uid.hex[:16]))
            db.add(UserMfaRecoveryCode(user_id=uid, code_hash=uid.hex))
        db.add(
            MfaChallenge(
                user_id=admin,
                token_hash=challenge_hash,
                purpose="code",
                expires_at=mfa.now() + timedelta(minutes=5),
            )
        )
        db.commit()
    tables = ("user_mfa_factors", "user_mfa_recovery_codes", "mfa_challenges")
    with app_db() as db:
        # Nobody proven, or only an institution: nothing.
        assert [_count(db, t) for t in tables] == [0, 0, 0]
        rls.bind(db, institution_id=dim)
        assert [_count(db, t) for t in tables] == [0, 0, 0]
    with app_db() as db:
        rls.bind(db, user_id=admin)
        assert db.scalars(select(UserMfaFactor.user_id)).all() == [admin]
        assert db.scalars(select(UserMfaRecoveryCode.user_id)).all() == [admin]
        # Changing or deleting someone else's factor touches nothing.
        changed = db.execute(
            text("UPDATE user_mfa_factors SET last_used_step = 1 WHERE user_id = :u"),
            {"u": student},
        )
        assert changed.rowcount == 0  # type: ignore[attr-defined]
        gone = db.execute(text("DELETE FROM user_mfa_recovery_codes"))
        assert gone.rowcount == 1  # type: ignore[attr-defined]
        db.rollback()
    with app_db() as db:
        rls.bind(db, user_id=admin)
        db.add(UserMfaFactor(user_id=student, secret="plain$planted"))
        with pytest.raises(ProgrammingError, match="row-level security"):
            db.flush()
    with app_db() as db:
        rls.bind(db, mfa_challenge_hash=challenge_hash)
        assert _count(db, "mfa_challenges") == 1
        assert _count(db, "user_mfa_factors") == 0
        # Finding the challenge is not enough to spend it.
        spent = db.execute(text("UPDATE mfa_challenges SET used_at = now()"))
        assert spent.rowcount == 0  # type: ignore[attr-defined]
        rls.bind(db, mfa_challenge_hash=hash_token("another-token"))
        assert _count(db, "mfa_challenges") == 0
    with owner() as db:
        for table in tables:
            for privilege in ("SELECT", "INSERT", "UPDATE", "DELETE"):
                assert db.execute(
                    text("SELECT has_table_privilege(:r, :t, :p)"),
                    {"r": rls.APP_ROLE, "t": table, "p": privilege},
                ).scalar_one()
        assert not db.execute(
            text("SELECT has_table_privilege(:r, 'user_mfa_factors', 'TRUNCATE')"),
            {"r": rls.APP_ROLE},
        ).scalar_one()


def test_person_in_two_institutions_sees_both_memberships(
    owner: sessionmaker[Session], app_db: sessionmaker[Session]
) -> None:
    dim = _institution(owner, "dim")
    with owner() as db:
        sam = db.scalar(select(User).where(User.email == "faculty@northfield.edu"))
        assert sam is not None
        db.add(Membership(institution_id=dim, user_id=sam.id, role_code="faculty"))
        db.commit()
    me = _login("faculty@northfield.edu").get("/api/v1/auth/me").json()
    assert me["institution"]["slug"] == "nbs"
    assert {m["institution"] for m in me["memberships"]} == {
        "Northfield Business School",
        "Demo Institute of Management",
    }


def test_roster_import_and_setup_password(
    owner: sessionmaker[Session], app_db: sessionmaker[Session]
) -> None:
    admin = _login("admin@dim.edu")
    csv = "email,name,role,courses\nrls.newcomer@dim.edu,Riya Sen,student,SM-401\n"
    imported = admin.post("/api/v1/admin/roster/import", json={"csv": csv})
    assert imported.status_code == 200, imported.text
    link = next(
        r["link"]
        for r in imported.json()["setup_links"]
        if r["email"] == "rls.newcomer@dim.edu"
    )
    token = link.rsplit("/", 1)[-1]
    anon = TestClient(app)
    check = anon.post("/api/v1/auth/setup-password/check", json={"token": token})
    assert check.status_code == 200, check.text
    assert check.json()["email"] == "rls.newcomer@dim.edu"
    done = anon.post(
        "/api/v1/auth/setup-password",
        json={"token": token, "password": "a-long-new-password"},
    )
    assert done.status_code == 200, done.text
    again = anon.post("/api/v1/auth/setup-password/check", json={"token": token})
    assert again.status_code == 410
    me = _login("rls.newcomer@dim.edu", "a-long-new-password").get("/api/v1/auth/me")
    assert me.json()["institution"]["slug"] == "dim"
    # The admin's member list still works under RLS.
    assert admin.get("/api/v1/admin/members").status_code == 200


def test_oidc_sign_in(
    owner: sessionmaker[Session],
    app_db: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import test_sso as sso_fakes

    fake = sso_fakes.FakeProvider()
    monkeypatch.setattr(oidc, "http_get_json", fake.get_json)
    monkeypatch.setattr(oidc, "http_post_form", fake.post_form)
    monkeypatch.setattr(oidc, "_discovery_cache", {})
    monkeypatch.setattr(oidc, "_jwks_cache", {})
    monkeypatch.setenv(sso_fakes.SECRET_ENV, sso_fakes.SECRET)
    # The operator command runs with owner credentials; alita_app can't.
    with owner() as db:
        add_provider(
            db,
            institution_slug="dim",
            slug="dim-sso",
            name="DIM single sign-on",
            issuer=sso_fakes.ISSUER,
            client_id=sso_fakes.CLIENT_ID,
            secret_env=sso_fakes.SECRET_ENV,
            domains=["dim.edu"],
        )
        db.commit()
    with app_db() as db, pytest.raises(DBAPIError, match="permission denied"):
        db.execute(text("UPDATE identity_providers SET enabled = false"))

    admin = _login("admin@dim.edu")
    csv = "email,name,role,courses\nisha@dim.edu,Isha Kapoor,student,SM-401\n"
    assert (
        admin.post("/api/v1/admin/roster/import", json={"csv": csv}).status_code == 200
    )

    client = TestClient(app)
    found = client.post("/api/v1/auth/oidc/discover", json={"email": "x@dim.edu"})
    assert found.json()["available"] is True
    start = client.get(
        "/api/v1/auth/oidc/dim-sso/start",
        params={"login_hint": "isha@dim.edu"},
        follow_redirects=False,
    )
    assert start.status_code == 303, start.text
    assert start.headers["location"].startswith(sso_fakes.ISSUER)
    response = client.get(
        fake.authorize(start.headers["location"]), follow_redirects=False
    )
    assert response.status_code == 303
    assert "sso=" not in response.headers["location"], response.headers["location"]
    me = client.get("/api/v1/auth/me")
    assert me.status_code == 200, me.text
    assert me.json()["user"]["email"] == "isha@dim.edu"

    # A replayed callback is refused (the state was used).
    again = client.get(
        fake.authorize(start.headers["location"], code="code-2"),
        follow_redirects=False,
    )
    assert again.headers["location"].endswith("sso=expired")

    with owner() as db:
        isha = db.scalar(select(User).where(User.email == "isha@dim.edu"))
        assert isha is not None
        assert db.scalar(
            select(ExternalIdentity).where(ExternalIdentity.user_id == isha.id)
        )
        tokens = db.scalars(
            select(AccountSetupToken).where(AccountSetupToken.user_id == isha.id)
        ).all()
        assert tokens and all(t.revoked_at is not None for t in tokens)


def test_startup_check_tells_whether_rls_is_enforced(
    schema: str,
    owner: sessionmaker[Session],
    app_db: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    from rls_support import app_engine

    from alita import main

    engines: list[Engine] = [app_engine(schema), create_engine(schema)]
    # Alembic's logging setup disables loggers that existed before it ran.
    monkeypatch.setattr(main.logger, "disabled", False)
    try:
        monkeypatch.setattr(main, "get_engine", lambda: engines[0])
        with caplog.at_level(logging.INFO):
            main.check_row_level_security()
        assert "rls_enforced" in caplog.messages
        caplog.clear()
        # Connected as the owner (a superuser here): nothing is enforced.
        monkeypatch.setattr(main, "get_engine", lambda: engines[1])
        with caplog.at_level(logging.INFO):
            main.check_row_level_security()
        [record] = [r for r in caplog.records if r.getMessage() == "rls_not_enforced"]
        assert any("superuser" in p for p in record.problems)  # type: ignore[attr-defined]
    finally:
        for engine in engines:
            engine.dispose()


# ---------------------------------------------------------------------------
# The background worker as alita_app


def test_worker_runs_a_queued_viva_answer_scoped_to_its_institution(
    owner: sessionmaker[Session],
    app_db: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from test_video_viva import FakeSTT, FakeTTS, _answer, _check, _start

    from alita import jobs, viva_answers, worker
    from alita.media import stt, tts
    from alita.models import BackgroundJob, Interview, InterviewTurn
    from alita.routers import viva_media

    dim = _institution(owner, "dim")
    nbs = _institution(owner, "nbs")
    with owner() as db:
        nbs_units = _count(db, "organization_units", "institution_id = :i", i=nbs)
        assert nbs_units > 0

    # Every job the worker runs reports what its session can see.
    seen: dict[str, dict[str, Any]] = {}

    def probe(db: Session, job: BackgroundJob) -> dict[str, Any]:
        return {
            "role": db.execute(text("SELECT current_user")).scalar_one(),
            "setting": db.execute(
                text("SELECT current_setting('app.institution_id', true)")
            ).scalar_one(),
            "foreign_rows": {
                table: _count(
                    db,
                    table,
                    "institution_id IS DISTINCT FROM :i",
                    i=job.institution_id,
                )
                for table in rls.TENANT_TABLES
            },
            "units": _count(db, "organization_units"),
            "jobs": _count(db, "background_jobs"),
        }

    real = jobs.HANDLERS[viva_answers.KIND]

    def viva_probe(db: Session, job: BackgroundJob) -> None:
        seen["viva"] = probe(db, job)
        real.run(db, job)

    def other_probe(db: Session, job: BackgroundJob) -> None:
        seen["other"] = probe(db, job)

    monkeypatch.setitem(
        jobs.HANDLERS,
        viva_answers.KIND,
        jobs.Handler(run=viva_probe, on_failure=real.on_failure),
    )
    monkeypatch.setitem(jobs.HANDLERS, "test.rls_probe", jobs.Handler(run=other_probe))
    monkeypatch.setattr(
        viva_media,
        "settings",
        dataclasses.replace(viva_media.settings, job_mode="queue"),
    )
    stt.set_stt(FakeSTT())
    tts.set_tts(FakeTTS())
    try:
        # The student's upload request queues the job under RLS (dim).
        _faculty, student, ctx = _start(_login)
        interview = ctx["interview"]
        assert _check(student, interview["id"]).status_code == 200
        queued = _answer(student, interview)
        assert queued.status_code == 202, queued.text
        job_id = uuid.UUID(queued.json()["media"]["processing"]["job_id"])
        with owner() as db:
            turns_before = _count(
                db, "interview_turns", "interview_id = :i", i=interview["id"]
            )
            # Another institution's job in the same queue, due later.
            other = jobs.enqueue(db, nbs, "test.rls_probe", {"n": 1})
            other.run_after = other.run_after + timedelta(seconds=1)
            db.commit()
            other_id = other.id

        # Without a job's institution alita_app sees no job at all.
        with app_db() as db:
            assert _count(db, "background_jobs") == 0

        # python -m alita.worker --once, as alita_app.
        later = jobs.utcnow() + timedelta(seconds=5)
        assert worker.run_once(app_db, worker_id="rls-worker", now=later) == 2
    finally:
        stt.set_stt(None)
        tts.set_tts(None)

    for name, institution, units in (
        ("viva", dim, None),
        ("other", nbs, nbs_units),
    ):
        report = seen[name]
        assert report["role"] == rls.APP_ROLE
        assert report["setting"] == str(institution)
        assert set(report["foreign_rows"].values()) == {0}, report["foreign_rows"]
        assert report["jobs"] == 1  # its own job only
        if units is not None:
            assert report["units"] == units

    with owner() as db:
        job = db.get(BackgroundJob, job_id)
        assert job is not None and job.status == "done" and job.locked_by is None
        assert job.institution_id == dim
        other_job = db.get(BackgroundJob, other_id)
        assert other_job is not None and other_job.status == "done"
        stored = db.get(Interview, uuid.UUID(interview["id"]))
        assert stored is not None
        outcome = stored.media["answer_outcome"]
        assert outcome["status"] == "accepted" and outcome["job_id"] == str(job_id)
        turns = db.scalars(
            select(InterviewTurn).where(InterviewTurn.interview_id == stored.id)
        ).all()
        assert len(turns) > turns_before
        answer = next(t for t in turns if t.speaker == "student")
        assert answer.institution_id == dim
        assert answer.meta["media"]["processed_by"] == "worker"


def test_worker_recovers_stale_jobs_of_any_institution_as_alita_app(
    owner: sessionmaker[Session], app_db: sessionmaker[Session]
) -> None:
    from alita import jobs, worker
    from alita.models import BackgroundJob

    dim = _institution(owner, "dim")
    nbs = _institution(owner, "nbs")
    moment = jobs.utcnow()
    with owner() as db:
        ids = {}
        for institution in (dim, nbs):
            job = jobs.enqueue(db, institution, "test.unhandled", {}, max_attempts=3)
            job.status = jobs.RUNNING
            job.attempts = 1
            job.locked_at = moment - timedelta(hours=1)
            job.locked_by = "dead-worker"
            ids[institution] = job.id
        fresh = jobs.enqueue(db, nbs, "test.unhandled", {})
        fresh.status = jobs.RUNNING
        fresh.locked_at = moment
        db.commit()
        fresh_id = fresh.id

    assert worker.recover_stale(app_db, timedelta(minutes=10), now=moment) == 2
    with owner() as db:
        for job_id in ids.values():
            job = db.get(BackgroundJob, job_id)
            assert job is not None and job.status == jobs.QUEUED
            assert "dead-worker" in (job.last_error or "")
        still = db.get(BackgroundJob, fresh_id)
        assert still is not None and still.status == jobs.RUNNING
