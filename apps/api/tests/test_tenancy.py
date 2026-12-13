"""Database-level tenant isolation: cross-institution references are refused.

These run on SQLite with foreign keys switched on, so CI checks them without a
database server. ``test_tenancy_postgres.py`` repeats the key checks against
PostgreSQL through the real migrations when ALITA_TEST_PG_URL is set.
"""

import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from sqlalchemy import create_engine, delete, event, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from alita.models import (
    TENANT_REFERENCES,
    Assignment,
    Base,
    Institution,
    OrgUnit,
    RubricCriterion,
    RubricVersion,
    Submission,
    UnitMembership,
    User,
)
from alita.seed import seed


def test_every_tenant_reference_has_a_composite_key() -> None:
    """A new table that points at another tenant-owned table must be listed
    in TENANT_REFERENCES, or this fails."""
    tables = Base.metadata.tables
    tenant_tables = {
        name
        for name, t in tables.items()
        if "institution_id" in t.c and name != "institutions"
    }
    single = {
        (t.name, fk.parent.name, fk.column.table.name)
        for t in Base.metadata.sorted_tables
        if t.name in tenant_tables
        for fk in t.foreign_keys
        if fk.column.table.name in tenant_tables and fk.parent.name != "institution_id"
    }
    assert single == set(TENANT_REFERENCES)
    for child, column, parent in TENANT_REFERENCES:
        composite = [
            fk
            for fk in tables[child].foreign_key_constraints
            if [c.name for c in fk.columns] == ["institution_id", column]
        ]
        assert len(composite) == 1, (child, column)
        assert [e.target_fullname for e in composite[0].elements] == [
            f"{parent}.institution_id",
            f"{parent}.id",
        ]


@pytest.fixture
def db(tmp_path: object) -> Iterator[Session]:
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path}/tenancy.sqlite")

    @event.listens_for(engine, "connect")
    def _fk_on(conn: Any, _: Any) -> None:
        conn.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(engine)
    with Session(engine, expire_on_commit=False) as session:
        seed(session)
        session.commit()
        yield session
    engine.dispose()


def _tenants(db: Session) -> tuple[Institution, Institution]:
    dim = db.scalar(select(Institution).where(Institution.slug == "dim"))
    nbs = db.scalar(select(Institution).where(Institution.slug == "nbs"))
    assert dim is not None and nbs is not None
    return dim, nbs


def test_assignment_cannot_use_another_institutions_course(db: Session) -> None:
    dim, nbs = _tenants(db)
    dim_course = db.scalar(select(OrgUnit).where(OrgUnit.code == "SM-401"))
    teacher = db.scalar(select(User).where(User.email == "faculty@northfield.edu"))
    assert dim_course is not None and teacher is not None
    db.add(
        Assignment(
            institution_id=nbs.id,
            course_id=dim_course.id,
            created_by=teacher.id,
            title="Cross-tenant",
            kind="term_project",
        )
    )
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


def test_enrolment_cannot_use_another_institutions_course(db: Session) -> None:
    dim, nbs = _tenants(db)
    nbs_course = db.scalar(select(OrgUnit).where(OrgUnit.code == "ST-501"))
    aarav = db.scalar(select(User).where(User.email == "aarav@dim.edu"))
    assert nbs_course is not None and aarav is not None
    db.add(
        UnitMembership(
            institution_id=dim.id,
            unit_id=nbs_course.id,
            user_id=aarav.id,
            role="student",
        )
    )
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


def test_submission_cannot_point_at_another_institutions_assignment(
    db: Session,
) -> None:
    dim, nbs = _tenants(db)
    assignment = db.scalar(
        select(Assignment).where(Assignment.institution_id == dim.id)
    )
    student = db.scalar(select(User).where(User.email == "student@northfield.edu"))
    assert assignment is not None and student is not None
    db.add(
        Submission(
            id=uuid.uuid4(),
            institution_id=nbs.id,
            assignment_id=assignment.id,
            student_id=student.id,
        )
    )
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


def test_same_tenant_rows_and_cascades_still_work(db: Session) -> None:
    dim, _ = _tenants(db)
    course = db.scalar(select(OrgUnit).where(OrgUnit.code == "MR-402"))
    teacher = db.scalar(select(User).where(User.email == "vikram.iyer@dim.edu"))
    assert course is not None and teacher is not None
    draft = Assignment(
        institution_id=dim.id,
        course_id=course.id,
        created_by=teacher.id,
        title="Same tenant",
        kind="term_project",
    )
    db.add(draft)
    db.flush()
    rubric = RubricVersion(
        institution_id=dim.id,
        assignment_id=draft.id,
        version=1,
        created_by=teacher.id,
    )
    db.add(rubric)
    db.flush()
    db.add(
        RubricCriterion(
            institution_id=dim.id,
            rubric_version_id=rubric.id,
            ordinal=1,
            key="analysis",
            name="Analysis",
            max_marks=10.0,
        )
    )
    db.commit()
    db.execute(delete(Assignment).where(Assignment.id == draft.id))
    db.commit()
    db.expunge_all()
    assert db.scalar(select(RubricVersion).where(RubricVersion.id == rubric.id)) is None
    assert (
        db.scalar(
            select(RubricCriterion).where(
                RubricCriterion.rubric_version_id == rubric.id
            )
        )
        is None
    )
