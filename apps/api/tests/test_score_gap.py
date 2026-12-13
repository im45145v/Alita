"""AI-versus-faculty score gap by group: the math, small-group hiding,
scope, tenancy and the CSV.

``_seed_cohort`` adds twelve students to the seeded term project, one
decision each on "analysis_evidence" (max 25):

students  section    viva                    accommodation  ai  final  gap
s0-s5     Section A  spoken                  s5 active now  20  15     +20%
s6-s10    Section B  one typed fallback      none           10  20     -40%
s11       none       typed by accommodation  recorded       15  15       0

Hand-computed: overall 12 decisions, mean gap (6*20 - 5*40) / 12 = -6.7%,
within one band 7 / 12 = 0.583. Section A: mean +20.0, rest
(-200 + 0) / 6 = -33.3, gap against the rest 53.3 points.
"""

import csv
import io
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from alita import score_gap
from alita.agreement import DecisionRow
from alita.models import (
    Assignment,
    AuditLog,
    EvaluationRun,
    Institution,
    Interview,
    InterviewTurn,
    OrgUnit,
    RubricCriterion,
    ScoreDecision,
    Submission,
    UnitMembership,
    User,
    VivaAccommodation,
)

URL = "/api/v1/analytics/agreement"
GAP_CSV = URL + "/gap.csv"

SPOKEN = {"mode": "video"}
FALLBACK = {"mode": "typed", "fallback_reason": "camera failed"}
BY_ACCOMMODATION = {
    "mode": "typed",
    "accommodation": {"time_multiplier": 1.0, "typed_allowed": True},
}


def _seed_cohort(factory: sessionmaker[Session]) -> dict[str, str]:
    with factory() as db:
        dim = db.scalar(select(Institution).where(Institution.slug == "dim"))
        nbs = db.scalar(select(Institution).where(Institution.slug != "dim"))
        assert dim is not None and nbs is not None
        project = db.scalar(
            select(Assignment).where(
                Assignment.institution_id == dim.id,
                Assignment.title.like("Term Project%"),
            )
        )
        assert project is not None
        rao = db.scalar(select(User).where(User.email == "ananya.rao@dim.edu"))
        assert rao is not None
        base = db.scalars(
            select(EvaluationRun)
            .join(Submission, Submission.id == EvaluationRun.submission_id)
            .where(Submission.assignment_id == project.id)
        ).first()
        assert base is not None
        criterion = db.scalar(
            select(RubricCriterion).where(
                RubricCriterion.rubric_version_id == base.rubric_version_id,
                RubricCriterion.key == "analysis_evidence",
            )
        )
        assert criterion is not None
        section_a = db.scalar(
            select(OrgUnit).where(
                OrgUnit.institution_id == dim.id, OrgUnit.kind == "section"
            )
        )
        assert section_a is not None
        section_b = OrgUnit(
            institution_id=dim.id,
            parent_id=section_a.parent_id,
            kind="section",
            code="PGP-2025-B",
            name="Section B",
        )
        # A section in the other institution: a stray membership there must
        # never put a dim student in a group.
        nbs_section = OrgUnit(
            institution_id=nbs.id, kind="section", code="NBS-X", name="NBS section"
        )
        db.add_all([section_b, nbs_section])
        db.flush()
        t0 = datetime(2026, 12, 1, 10, tzinfo=UTC)
        for i in range(12):
            student = User(
                email=f"gap{i}@dim.edu",
                display_name=f"Gap Student {i}",
                password_hash=None,
            )
            db.add(student)
            db.flush()
            if i < 6:
                section, media, ai, final = section_a, SPOKEN, 20, 15
            elif i < 11:
                section, media, ai, final = section_b, FALLBACK, 10, 20
            else:
                section, media, ai, final = None, BY_ACCOMMODATION, 15, 15
            if section is not None:
                db.add(
                    UnitMembership(
                        institution_id=dim.id,
                        unit_id=section.id,
                        user_id=student.id,
                        role="student",
                    )
                )
            else:
                db.add(
                    UnitMembership(
                        institution_id=nbs.id,
                        unit_id=nbs_section.id,
                        user_id=student.id,
                        role="student",
                    )
                )
            if i == 5:
                db.add(
                    VivaAccommodation(
                        institution_id=dim.id,
                        course_id=project.course_id,
                        student_id=student.id,
                        time_multiplier=1.5,
                    )
                )
            sub = Submission(
                institution_id=dim.id,
                assignment_id=project.id,
                student_id=student.id,
            )
            db.add(sub)
            db.flush()
            interview = Interview(
                institution_id=dim.id,
                submission_id=sub.id,
                student_id=student.id,
                state="completed",
            )
            db.add(interview)
            db.flush()
            answers = [SPOKEN, SPOKEN, media] if i >= 6 else [media, media]
            for seq, m in enumerate(answers, start=1):
                db.add(
                    InterviewTurn(
                        institution_id=dim.id,
                        interview_id=interview.id,
                        sequence=2 * seq,
                        speaker="student",
                        content="An answer.",
                        meta={"media": m},
                    )
                )
            run = EvaluationRun(
                institution_id=dim.id,
                submission_id=sub.id,
                submission_version_id=base.submission_version_id,
                rubric_version_id=base.rubric_version_id,
                interview_id=interview.id,
                provider="heuristic",
                model="test",
            )
            db.add(run)
            db.flush()
            db.add(
                ScoreDecision(
                    institution_id=dim.id,
                    submission_id=sub.id,
                    criterion_id=criterion.id,
                    evaluation_run_id=run.id,
                    reviewer_id=rao.id,
                    ai_marks=ai,
                    final_marks=final,
                    reason="Gap Student note",
                    created_at=t0 + timedelta(minutes=i),
                )
            )
        db.commit()
        return {"project": str(project.id)}


def _dim(gap: dict[str, Any], key: str) -> dict[str, dict[str, Any]]:
    d = next(d for d in gap["dimensions"] if d["key"] == key)
    return {g["label"]: g for g in d["groups"]}


def test_gap_by_group_numbers_and_hiding(login, session_factory) -> None:  # type: ignore[no-untyped-def]
    _seed_cohort(session_factory)
    report = login("ananya.rao@dim.edu").get(URL).json()
    gap = report["gap_by_group"]
    assert gap["min_students"] == 5
    assert gap["overall"] == {
        "students": 12,
        "decisions": 12,
        "mean_gap_percent": -6.7,
        "within_one_band_rate": 0.583,
    }

    sections = _dim(gap, "section")
    assert list(sections) == [
        "Section A (PGP-2025-A)",
        "Section B (PGP-2025-B)",
        "No section on record",
    ]
    assert sections["Section A (PGP-2025-A)"] == {
        "key": sections["Section A (PGP-2025-A)"]["key"],
        "label": "Section A (PGP-2025-A)",
        "hidden": None,
        "note": None,
        "students": 6,
        "decisions": 6,
        "mean_gap_percent": 20.0,
        "within_one_band_rate": 1.0,
        "rest_mean_gap_percent": -33.3,
        "gap_vs_rest_points": 53.3,
    }
    # One student with no section: hidden. Section B (5 students) is hidden
    # too, or its figures plus Section A's would give that student's away.
    none = sections["No section on record"]
    assert none["hidden"] == score_gap.HIDDEN_SMALL
    assert none["note"] == "fewer than 5 students"
    assert sections["Section B (PGP-2025-B)"]["hidden"] == score_gap.HIDDEN_COMPLEMENT
    for g in (none, sections["Section B (PGP-2025-B)"]):
        assert g["students"] is None and g["mean_gap_percent"] is None
        assert g["decisions"] is None and g["gap_vs_rest_points"] is None
    # The other institution's section never shows up.
    assert "NBS section (NBS-X)" not in sections

    modes = _dim(gap, "viva_mode")
    assert list(modes) == [
        "Spoken (recorded answers)",
        "Some answers typed instead of recorded",
        "Typed under an accommodation",
    ]
    assert modes["Spoken (recorded answers)"]["students"] == 6
    assert modes["Spoken (recorded answers)"]["mean_gap_percent"] == 20.0
    assert modes["Typed under an accommodation"]["hidden"] == score_gap.HIDDEN_SMALL
    assert (
        modes["Some answers typed instead of recorded"]["hidden"]
        == score_gap.HIDDEN_COMPLEMENT
    )

    # Two students had an accommodation (one recorded on the viva, one active
    # now): hidden, and so the other group is hidden as well.
    acc = _dim(gap, "accommodation")
    assert acc["Had a viva accommodation"]["hidden"] == score_gap.HIDDEN_SMALL
    assert acc["No viva accommodation"]["hidden"] == score_gap.HIDDEN_COMPLEMENT
    assert "not proof of bias" in report["method"]["gap_by_group"]


def test_gap_csv_is_private_and_audited(login, session_factory) -> None:  # type: ignore[no-untyped-def]
    _seed_cohort(session_factory)
    response = login("ananya.rao@dim.edu").get(GAP_CSV)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert "attachment" in response.headers["content-disposition"]
    rows = list(csv.DictReader(io.StringIO(response.text)))
    assert set(rows[0]) == set(score_gap.CSV_COLUMNS)
    a = next(r for r in rows if r["group"] == "Section A (PGP-2025-A)")
    assert a["students"] == "6" and a["mean_gap_percent_of_max"] == "20"
    assert a["gap_vs_rest_points"] == "53.3"
    hidden = next(r for r in rows if r["group"] == "No section on record")
    assert hidden["note"] == "fewer than 5 students"
    assert hidden["students"] == "" and hidden["mean_gap_percent_of_max"] == ""
    # No student names, emails or faculty reasons.
    assert "Gap Student" not in response.text and "@dim.edu" not in response.text
    with session_factory() as db:
        logged = db.scalar(
            select(AuditLog).where(AuditLog.action == "analytics.gap_by_group_exported")
        )
        assert logged is not None and logged.details["decisions"] == 12


def test_gap_scope_follows_the_agreement_report(login, session_factory) -> None:  # type: ignore[no-untyped-def]
    ids = _seed_cohort(session_factory)
    assert (
        login("admin@dim.edu").get(URL).json()["gap_by_group"]["overall"]["decisions"]
        == 12
    )
    iyer = login("vikram.iyer@dim.edu")  # teaches another course
    gap = iyer.get(URL).json()["gap_by_group"]
    assert gap["overall"]["decisions"] == 0
    assert all(d["groups"] == [] for d in gap["dimensions"])
    scoped = {"assignment_id": ids["project"]}
    assert iyer.get(GAP_CSV, params=scoped).status_code == 404
    assert login("aarav@dim.edu").get(GAP_CSV).status_code == 403
    # The other institution sees none of it.
    nbs = login("faculty@northfield.edu")
    assert nbs.get(URL).json()["gap_by_group"]["overall"]["decisions"] == 0
    assert nbs.get(GAP_CSV, params=scoped).status_code == 404
    assert len(list(csv.DictReader(io.StringIO(nbs.get(GAP_CSV).text)))) == 0


def _row(student: int, ai: float, final: float, bands: bool = True) -> DecisionRow:
    return DecisionRow(
        submission_id=uuid.uuid4(),
        assignment_id=uuid.UUID(int=1),
        assignment_title="A",
        criterion_key="c",
        criterion_name="C",
        max_marks=10,
        has_bands=bands,
        provider="heuristic",
        model="m",
        reviewer_role="Faculty",
        ai_marks=ai,
        final_marks=final,
        created_at=datetime(2026, 12, 1, tzinfo=UTC),
        student_id=uuid.UUID(int=100 + student),
    )


def test_gap_metrics_math() -> None:
    rows = [_row(0, 9, 5), _row(0, 3, 5), _row(1, 6, 6), _row(2, 2, 9)]
    # gaps +40, -20, 0, -70 -> mean -12.5; bands 3/1 no, 0/1 yes, 2/2 yes,
    # 0/3 no -> 0.5
    assert score_gap.gap_metrics(rows) == {
        "students": 3,
        "decisions": 4,
        "mean_gap_percent": -12.5,
        "within_one_band_rate": 0.5,
    }
    # Without band descriptors, five equal ranges: 4/2 no, 1/2 yes.
    assert score_gap.within_one_band(_row(0, 9, 5, bands=False)) is False
    assert score_gap.within_one_band(_row(0, 3, 5, bands=False)) is True
    assert score_gap.gap_metrics([])["mean_gap_percent"] is None


def _ids(*students: int) -> set[uuid.UUID | None]:
    return {uuid.UUID(int=100 + i) for i in students}


def test_hiding_rules() -> None:
    hide = score_gap._hidden_keys
    assert hide({"a": _ids(*range(5)), "b": _ids(*range(5, 14))}) == {}
    # A lone small group takes the smallest other group with it.
    assert hide(
        {"a": _ids(*range(4)), "b": _ids(*range(10, 40)), "c": _ids(*range(4, 10))}
    ) == {"a": score_gap.HIDDEN_SMALL, "c": score_gap.HIDDEN_COMPLEMENT}
    # Two small groups that together hold five or more students are enough.
    assert hide({"a": _ids(0, 1), "b": _ids(2, 3, 4), "c": _ids(*range(5, 45))}) == {
        "a": score_gap.HIDDEN_SMALL,
        "b": score_gap.HIDDEN_SMALL,
    }
    # With two groups, one small group hides both.
    assert hide({"yes": _ids(0), "no": _ids(*range(1, 51))}) == {
        "yes": score_gap.HIDDEN_SMALL,
        "no": score_gap.HIDDEN_COMPLEMENT,
    }
    # The same three students in two small groups are three students, not
    # six, so the next smallest group is hidden too.
    assert hide({"a": _ids(0, 1, 2), "b": _ids(0, 1, 2), "c": _ids(*range(3, 23))}) == {
        "a": score_gap.HIDDEN_SMALL,
        "b": score_gap.HIDDEN_SMALL,
        "c": score_gap.HIDDEN_COMPLEMENT,
    }
    # Any shown group holds five or more students, so one complement group is
    # always enough, even when it overlaps the small group.
    assert hide({"a": _ids(0, 1, 2), "c": _ids(0, 1, 2, 3, 4)}) == {
        "a": score_gap.HIDDEN_SMALL,
        "c": score_gap.HIDDEN_COMPLEMENT,
    }


def test_overlapping_sections_cannot_reveal_a_small_group() -> None:
    """Three students enrolled in both Section A and Section B, twenty in
    Section C only. A and B are hidden; C must be hidden too, or C's "rest"
    figure would be exactly those three students' gap."""
    a, b, c = ("a", "Section A"), ("b", "Section B"), ("c", "Section C")
    rows = [_row(i, 9, 1) for i in range(3)] + [_row(i, 5, 5) for i in range(3, 23)]
    facts = score_gap.GroupFacts(
        sections={uuid.UUID(int=100 + i): ([a, b] if i < 3 else [c]) for i in range(23)}
    )
    gap = score_gap.report(rows, facts)
    sections = _dim(gap, "section")
    assert sections["Section A"]["hidden"] == score_gap.HIDDEN_SMALL
    assert sections["Section B"]["hidden"] == score_gap.HIDDEN_SMALL
    assert sections["Section C"]["hidden"] == score_gap.HIDDEN_COMPLEMENT
    for g in sections.values():
        assert g["mean_gap_percent"] is None and g["rest_mean_gap_percent"] is None
    # Nor does the CSV carry the three students' gap (+80%).
    text = score_gap.to_csv(gap)
    assert "80" not in text
    section_rows = [
        r
        for r in csv.DictReader(io.StringIO(text))
        if r["dimension"] == "Course section"
    ]
    assert all(r["rest_mean_gap_percent_of_max"] == "" for r in section_rows)


def test_viva_mode_precedence() -> None:
    def mode(*media: dict[str, Any] | None) -> str:
        return score_gap.viva_facts({"media": m} if m else {} for m in media).mode

    assert mode(SPOKEN, SPOKEN) == score_gap.MODE_SPOKEN
    assert mode(SPOKEN, BY_ACCOMMODATION) == score_gap.MODE_TYPED_ACCOMMODATION
    assert mode(BY_ACCOMMODATION, FALLBACK) == score_gap.MODE_TYPED_FALLBACK
    assert mode(None) == score_gap.MODE_TYPED_FALLBACK  # no media: typed
    assert mode() == score_gap.MODE_NO_VIVA
    assert score_gap.viva_facts([{"media": BY_ACCOMMODATION}]).accommodated
