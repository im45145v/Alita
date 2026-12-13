"""The tenant keys through the real Alembic migrations on PostgreSQL.

Skipped unless ALITA_TEST_PG_URL points at an EMPTY PostgreSQL database with
pgvector available (the test creates and drops every table in it), e.g.

    ALITA_TEST_PG_URL=postgresql+psycopg://alita@localhost:5432/alita_test \\
        pytest apps/api/tests/test_tenancy_postgres.py
"""

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import IntegrityError

PG_URL = os.getenv("ALITA_TEST_PG_URL")
pytestmark = pytest.mark.skipif(not PG_URL, reason="ALITA_TEST_PG_URL not set")

ALEMBIC_INI = Path(__file__).resolve().parents[1] / "alembic.ini"
CROSS_TENANT_ASSIGNMENT = """
    INSERT INTO assignments (id, institution_id, course_id, created_by, title,
        kind, brief, status, viva_required, viva_question_count, settings,
        created_at)
    SELECT gen_random_uuid(), nbs.id, c.id, u.id, 'Cross-tenant', 'term_project',
        '', 'draft', true, 6, '{}', now()
    FROM institutions nbs, organization_units c, users u
    WHERE nbs.slug = 'nbs' AND c.code = 'SM-401'
      AND u.email = 'faculty@northfield.edu'
"""


def _alembic(direction: str, revision: str, monkeypatch: pytest.MonkeyPatch) -> None:
    from alembic.config import Config

    from alembic import command

    monkeypatch.setenv("DATABASE_URL", PG_URL or "")
    cfg = Config(str(ALEMBIC_INI))
    getattr(command, direction)(cfg, revision)


@pytest.fixture
def pg(monkeypatch: pytest.MonkeyPatch) -> Iterator[Engine]:
    engine = create_engine(PG_URL or "")
    _alembic("downgrade", "base", monkeypatch)
    _alembic("upgrade", "0005_account_setup_tokens", monkeypatch)
    from sqlalchemy.orm import Session

    from alita.seed import seed

    with Session(engine) as db:
        seed(db)
        db.commit()
    try:
        yield engine
    finally:
        _alembic("downgrade", "base", monkeypatch)
        engine.dispose()


def test_migration_refuses_existing_cross_tenant_rows_then_enforces_keys(
    pg: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pg.begin() as conn:
        conn.execute(text(CROSS_TENANT_ASSIGNMENT))
    with pytest.raises(RuntimeError, match=r"assignments\.course_id"):
        _alembic("upgrade", "head", monkeypatch)
    with pg.begin() as conn:
        conn.execute(text("DELETE FROM assignments WHERE title = 'Cross-tenant'"))
    _alembic("upgrade", "head", monkeypatch)

    with pytest.raises(IntegrityError, match="fk_assignments_course_id_tenant"):
        with pg.begin() as conn:
            conn.execute(text(CROSS_TENANT_ASSIGNMENT))

    # Same-tenant deletes still cascade or set null as before.
    with pg.connect() as conn:
        trans = conn.begin()
        conn.execute(text("DELETE FROM organization_units WHERE code = 'PGP-2025-T4'"))
        orphaned = conn.execute(
            text(
                "SELECT count(*) FROM organization_units "
                "WHERE code IN ('SM-401', 'MR-402') AND parent_id IS NULL"
            )
        ).scalar_one()
        trans.rollback()
    assert orphaned == 2


def test_redrafting_a_rubric_with_learning_goal_mappings(
    pg: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Saving a draft rubric again deletes its old criteria. On PostgreSQL the
    composite tenant key on criterion_learning_goals has no ON DELETE action
    and refuses that delete, so the service removes the mappings first."""
    _alembic("upgrade", "head", monkeypatch)
    import uuid

    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from alita import services
    from alita.deps import Principal
    from alita.models import (
        Assignment,
        CriterionLearningGoal,
        Institution,
        LearningGoal,
        User,
    )
    from alita.permissions import permissions_for

    with Session(pg) as db:
        user = db.scalars(select(User).where(User.email == "ananya.rao@dim.edu")).one()
        assignment = db.scalars(
            select(Assignment).where(Assignment.title.startswith("Term Project"))
        ).one()
        institution = db.get(Institution, assignment.institution_id)
        assert institution is not None
        principal = Principal(
            user=user,
            institution=institution,
            roles=("faculty",),
            permissions=permissions_for(["faculty"]),
            session_id=uuid.uuid4(),
        )
        published = services.latest_rubric(db, assignment.id)
        assert published is not None
        criteria = services.rubric_criteria(db, published.id)
        goal = LearningGoal(
            institution_id=institution.id, code="LG2", title="Analytical thinking"
        )
        db.add(goal)
        db.flush()
        db.add(
            CriterionLearningGoal(
                institution_id=institution.id,
                criterion_id=criteria[0].id,
                goal_id=goal.id,
            )
        )
        db.flush()
        payload = [
            {"key": c.key, "name": c.name, "max_marks": c.max_marks} for c in criteria
        ]
        draft = services.write_rubric(db, principal, assignment, payload, None)
        # The draft's carried mapping is deleted with its criteria on re-save,
        # then carried again.
        again = services.write_rubric(db, principal, assignment, payload, None)
        assert again.id == draft.id
        carried = db.scalars(
            select(CriterionLearningGoal.criterion_id).where(
                CriterionLearningGoal.goal_id == goal.id
            )
        ).all()
        assert len(carried) == 2
        db.rollback()
