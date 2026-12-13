"""Row-level security wiring that can be checked without PostgreSQL. The
policies themselves are tested in test_rls_postgres.py."""

import dataclasses
import importlib.util
import logging
import uuid
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from alita import config, main, rls
from alita.models import Base

VERSIONS = Path(__file__).resolve().parents[1] / "alembic" / "versions"
MIGRATION = VERSIONS / "0010_row_level_security.py"
# Later migrations that add tables declare their own TENANT_TABLES and/or
# GRANTS, frozen at their revision (found by name, so renumbering is safe).
LATER_MIGRATIONS = sorted(p for p in VERSIONS.glob("*.py") if p.name > MIGRATION.name)
MFA_MIGRATION = VERSIONS / "0014_admin_mfa.py"


def _load(path: Path) -> Any:
    spec = importlib.util.spec_from_file_location(path.stem, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_every_tenant_table_is_listed_for_row_level_security() -> None:
    # A new table with institution_id must be added to rls.TENANT_TABLES and
    # get RLS, a tenant_isolation policy and grants in its own migration.
    tenant_tables = {
        t.name for t in Base.metadata.tables.values() if "institution_id" in t.c
    }
    assert tenant_tables == set(rls.TENANT_TABLES)


def test_migration_covers_the_tables_and_keeps_evidence_append_only() -> None:
    migration = _load(MIGRATION)
    tenant_tables = set(migration.TENANT_TABLES)
    grants = dict(migration.GRANTS)
    global_added: set[str] = set()
    # A later migration may add tenant tables, global tables (GRANTS only,
    # like two-step sign-in) or neither; each table is declared once.
    for module in (_load(path) for path in LATER_MIGRATIONS):
        added_tenant = set(getattr(module, "TENANT_TABLES", ()))
        added_grants = dict(getattr(module, "GRANTS", {}))
        assert not tenant_tables & added_tenant
        assert not set(grants) & set(added_grants)
        # Every tenant table it adds gets a grant decision there too.
        assert added_tenant <= set(added_grants)
        tenant_tables |= added_tenant
        global_added |= set(added_grants) - added_tenant
        grants.update(added_grants)
    assert tenant_tables == set(rls.TENANT_TABLES)
    # Every table gets an explicit grant decision except alembic_version.
    assert set(grants) == set(Base.metadata.tables)
    # Global tables added later are the person-keyed two-step tables, with
    # no institution_id (an owner policy instead, see below).
    assert global_added == set(rls.USER_RLS_TABLES)
    for table in global_added:
        assert "institution_id" not in Base.metadata.tables[table].c
    # Recording deletions are evidence: append-only, like the turns.
    assert grants["recording_deletions"] == "SELECT, INSERT"
    # The blind calibration set and blind marks are evidence too.
    assert grants["calibration_items"] == "SELECT, INSERT"
    assert grants["blind_marks"] == "SELECT, INSERT"
    for table in (
        "audit_logs",
        "criterion_recommendations",
        "interview_turns",
        "score_decisions",
    ):
        assert migration.GRANTS[table] == "SELECT, INSERT"
    assert migration.GRANTS["identity_providers"] == "SELECT"
    # Newer tables: least privilege for what the API and worker do.
    assert migration.GRANTS["learning_goals"] == "SELECT, INSERT, UPDATE"
    assert migration.GRANTS["criterion_learning_goals"] == "SELECT, INSERT, DELETE"
    assert migration.GRANTS["background_jobs"] == "SELECT, INSERT, UPDATE"
    assert migration.GRANTS["institutions"] == "SELECT, UPDATE (configuration)"
    assert migration.down_revision == "0009_background_jobs"


def test_two_step_tables_are_keyed_to_the_person() -> None:
    # Global tables (no institution_id) holding a person's second factor:
    # each has row level security with an owner policy, in the migration
    # and in the startup check's list.
    migration = _load(MFA_MIGRATION)
    assert set(migration.USER_RLS_TABLES) == set(rls.USER_RLS_TABLES)
    assert set(migration.GRANTS) == set(rls.USER_RLS_TABLES)
    owned = {
        t for t, _, cmd, using, _ in migration.POLICIES if using == migration.OWNER
    }
    assert owned == set(rls.USER_RLS_TABLES)
    for table in rls.USER_RLS_TABLES:
        assert "institution_id" not in Base.metadata.tables[table].c
    assert migration.down_revision == "0013_viva_accommodations"


def test_worker_scope_applies_whether_or_not_rls_is_enabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _set_rls(monkeypatch, False)
    tenant = uuid.uuid4()
    with Session(create_engine("sqlite://")) as db:
        rls.bind(db, user_id=uuid.uuid4())  # no-op while disabled
        rls.scope_to_institution(db, tenant)
        context = rls.context(db)
        assert context["institution_id"] == str(tenant)
        # Nothing else carries over: one institution, no person.
        assert {k: v for k, v in context.items() if k != "institution_id"} == {
            key: "" for key in rls.SETTINGS if key != "institution_id"
        }


def _set_rls(monkeypatch: pytest.MonkeyPatch, on: bool) -> None:
    monkeypatch.setattr(
        config, "settings", dataclasses.replace(config.settings, db_rls=on)
    )


def test_bind_does_nothing_unless_enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_rls(monkeypatch, False)
    with Session(create_engine("sqlite://")) as db:
        rls.bind(db, institution_id=uuid.uuid4())
        assert rls.context(db) == {}
        with pytest.raises(ValueError, match="Unknown RLS setting"):
            rls.bind(db, institution=uuid.uuid4())

    _set_rls(monkeypatch, True)
    tenant = uuid.uuid4()
    with Session(create_engine("sqlite://")) as db:
        rls.bind(db, institution_id=tenant, user_id=None)
        assert rls.context(db) == {"institution_id": str(tenant), "user_id": ""}
        # Not PostgreSQL: nothing is sent, queries still work.
        db.connection()
        rls.bind(db, session_token_hash="abc")
        assert rls.context(db)["session_token_hash"] == "abc"


def test_startup_check_is_silent_unless_enabled(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def no_database() -> None:
        raise AssertionError("must not connect")

    _set_rls(monkeypatch, False)
    monkeypatch.setattr(main, "get_engine", no_database)
    # Alembic's logging setup (in the PostgreSQL tests) disables loggers that
    # existed before it ran.
    monkeypatch.setattr(main.logger, "disabled", False)
    with caplog.at_level(logging.INFO):
        main.check_row_level_security()
    assert not [r for r in caplog.records if r.getMessage().startswith("rls_")]

    _set_rls(monkeypatch, True)
    monkeypatch.setattr(main, "get_engine", lambda: create_engine("sqlite://"))
    with caplog.at_level(logging.INFO):
        main.check_row_level_security()
    errors = [r for r in caplog.records if r.getMessage() == "rls_not_enforced"]
    assert errors and errors[0].problems == ["the database is not PostgreSQL"]
