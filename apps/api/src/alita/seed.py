"""Seed a demo MBA tenant. Local/demo only — refuses to run in production.

Usage: python -m alita.seed
"""

from __future__ import annotations

import logging
import os
import uuid
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from alita import services
from alita.ai.provider import get_engine as get_ai
from alita.config import settings
from alita.database import SessionLocal
from alita.demo import samples
from alita.deps import Principal
from alita.models import (
    Assignment,
    Institution,
    Interview,
    Membership,
    OrgUnit,
    UnitMembership,
    User,
)
from alita.permissions import permissions_for
from alita.security import hash_password
from alita.storage import get_store

logger = logging.getLogger(__name__)

# Public, documented demo credential for seeded local accounts. Not a secret.
DEMO_PASSWORD = os.getenv("DEMO_PASSWORD", "alita-demo")


def _user(db: Session, email: str, name: str, pw: str) -> User:
    user = User(email=email, display_name=name, password_hash=pw)
    db.add(user)
    db.flush()
    return user


def _principal(db: Session, user: User, inst: Institution, role: str) -> Principal:
    return Principal(
        user=user,
        institution=inst,
        roles=(role,),
        permissions=permissions_for([role]),
        session_id=uuid.uuid4(),
    )


def seed(db: Session) -> bool:
    if db.scalar(select(Institution).where(Institution.slug == "dim")):
        return False
    pw = hash_password(DEMO_PASSWORD)
    inst = Institution(
        name="Demo Institute of Management",
        slug="dim",
        configuration={
            "programme_label": "PGP",
            "grading": "absolute bands (configurable)",
            "data_region": "in",
        },
    )
    db.add(inst)
    db.flush()

    def unit(
        kind: str, code: str, name: str, parent: OrgUnit | None = None, **attrs: str
    ) -> OrgUnit:
        u = OrgUnit(
            institution_id=inst.id,
            kind=kind,
            code=code,
            name=name,
            parent_id=parent.id if parent else None,
            attributes=attrs,
        )
        db.add(u)
        db.flush()
        return u

    pgp = unit(
        "programme", "PGP-2025", "Post Graduate Programme in Management (2025–27)"
    )
    term = unit(
        "term", "PGP-2025-T4", "Term IV", pgp, starts="2026-10-05", ends="2026-12-20"
    )
    strategy = unit("course", "SM-401", "Strategic Management", term, credits="3")
    research = unit("course", "MR-402", "Marketing Research", term, credits="3")
    section = unit("section", "PGP-2025-A", "Section A", pgp)

    admin = _user(db, "admin@dim.edu", "Dr. Kavita Nair", pw)
    rao = _user(db, "ananya.rao@dim.edu", "Prof. Ananya Rao", pw)
    iyer = _user(db, "vikram.iyer@dim.edu", "Prof. Vikram Iyer", pw)
    students = {
        key: _user(db, f"{key}@dim.edu", name, pw)
        for key, name in [
            ("aarav", "Aarav Sharma"),
            ("diya", "Diya Menon"),
            ("kabir", "Kabir Singh"),
            ("meera", "Meera Pillai"),
            ("rohan", "Rohan Das"),
        ]
    }
    db.add(
        Membership(
            institution_id=inst.id, user_id=admin.id, role_code="institution_admin"
        )
    )
    for f in (rao, iyer):
        db.add(Membership(institution_id=inst.id, user_id=f.id, role_code="faculty"))
    for i, s in enumerate(students.values(), start=1):
        db.add(
            Membership(
                institution_id=inst.id,
                user_id=s.id,
                role_code="student",
                external_ref=f"PGP25A{i:03d}",
            )
        )
        for course in (strategy, research, section):
            db.add(
                UnitMembership(
                    institution_id=inst.id,
                    unit_id=course.id,
                    user_id=s.id,
                    role="student",
                )
            )
    db.add(
        UnitMembership(
            institution_id=inst.id, unit_id=strategy.id, user_id=rao.id, role="faculty"
        )
    )
    db.add(
        UnitMembership(
            institution_id=inst.id, unit_id=research.id, user_id=iyer.id, role="faculty"
        )
    )
    db.flush()

    # A second tenant proves isolation in demos and tests.
    other = Institution(name="Northfield Business School", slug="nbs", configuration={})
    db.add(other)
    db.flush()
    nbs_course = OrgUnit(
        institution_id=other.id, kind="course", code="ST-501", name="Corporate Strategy"
    )
    db.add(nbs_course)
    nbs_fac = _user(db, "faculty@northfield.edu", "Prof. Sam Carter", pw)
    nbs_stu = _user(db, "student@northfield.edu", "Alex Kim", pw)
    db.add(Membership(institution_id=other.id, user_id=nbs_fac.id, role_code="faculty"))
    db.add(Membership(institution_id=other.id, user_id=nbs_stu.id, role_code="student"))
    db.flush()
    db.add(
        UnitMembership(
            institution_id=other.id,
            unit_id=nbs_course.id,
            user_id=nbs_fac.id,
            role="faculty",
        )
    )
    db.add(
        UnitMembership(
            institution_id=other.id,
            unit_id=nbs_course.id,
            user_id=nbs_stu.id,
            role="student",
        )
    )

    # Published term project with three seeded submissions in different states.
    rao_p = _principal(db, rao, inst, "faculty")
    project = Assignment(
        institution_id=inst.id,
        course_id=strategy.id,
        created_by=rao.id,
        title="Term Project: Market-entry strategy",
        kind="term_project",
        brief=(
            "In teams of one, pick a real Indian company facing a growth decision "
            "(new market, new segment or new channel). Submit a report or deck "
            "(max 15 pages) with an executive summary, problem definition, "
            "frameworks, quantified analysis, recommendation and a 12-month "
            "implementation plan. Every submission is followed by a 6-question "
            "AI viva on your own work; faculty make the final decision."
        ),
        due_at=services.now() + timedelta(days=21),
        viva_required=True,
        viva_question_count=6,
        status="published",
        published_at=services.now(),
    )
    db.add(project)
    db.flush()
    rubric = services.write_rubric(
        db,
        rao_p,
        project,
        services.template_criteria("mba_term_project"),
        "mba_term_project",
    )
    services.publish_rubric(db, rubric)

    draft = Assignment(
        institution_id=inst.id,
        course_id=research.id,
        created_by=iyer.id,
        title="Summer Internship Project (SIP) report",
        kind="internship",
        brief="Submit your SIP report and presentation deck.",
        due_at=services.now() + timedelta(days=30),
        status="draft",
    )
    db.add(draft)
    db.flush()
    services.write_rubric(
        db,
        _principal(db, iyer, inst, "faculty"),
        draft,
        services.template_criteria("mba_sip"),
        "mba_sip",
    )
    db.flush()

    engine = get_ai()
    store = get_store()
    plan = [
        ("kabir", samples.STRONG_REPORT, samples.STRONG_VIVA_ANSWERS),
        ("meera", samples.GENERIC_REPORT, samples.THIN_VIVA_ANSWERS),
        ("rohan", samples.STRONG_REPORT.replace("Millet Mornings", "Ragi Rush"), None),
    ]
    for key, text, answers in plan:
        sp = _principal(db, students[key], inst, "student")
        sub = services.ingest_submission(
            db,
            sp,
            project,
            [
                services.UploadedFile(
                    f"{key}-term-project.md", "text/markdown", text.encode()
                )
            ],
            "",
            store,
            engine,
            10 * 1024 * 1024,
            None,
        )
        if answers is None:
            continue
        interview = services.start_or_resume_interview(
            db, sp, sub, project, engine, None
        )
        for answer in answers:
            if interview.state != "in_progress":
                break
            services.answer_interview(
                db,
                sp,
                interview,
                answer,
                engine,
                None,
                media={"mode": "seeded", "note": "Demo seed: scripted, no recording"},
            )
        assert db.get(Interview, interview.id) is not None
    db.commit()
    return True


def main() -> None:
    if settings.is_production and os.getenv("ALITA_SEED_DEMO") != "force":
        raise SystemExit("Refusing to seed demo data in production")
    with SessionLocal() as db:
        created = seed(db)
    print("Seeded demo tenant" if created else "Demo tenant already present")


if __name__ == "__main__":
    main()
