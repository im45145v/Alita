"""AI-versus-faculty agreement report: numbers, scoping, CSV and privacy.

The expected figures below are worked out by hand from the six decisions in
``_seed_decisions`` (see the comments there), including quadratic weighted
kappa, so a change to any definition shows up here."""

import csv
import io
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from test_flow import _submit

from alita import agreement
from alita.demo import samples
from alita.models import (
    Assignment,
    AuditLog,
    EvaluationRun,
    Institution,
    RubricCriterion,
    ScoreDecision,
    Submission,
    User,
)

URL = "/api/v1/analytics/agreement"
LLM = ("openai_compatible", "qwen2.5-7b-instruct")


def _seed_decisions(factory: sessionmaker[Session]) -> dict[str, str]:
    """Six counted decisions (plus one superseded) on the seeded term project.

    criterion        engine     ai    final  max  bands     fifths
    d1 analysis      heuristic  20    20     25   3 / 3     4 / 4
    d2 communication heuristic  8     6      10   3 / 2     4 / 3
    d3 analysis      heuristic  15    12.5   25   2 / 1     3 / 2
    d4 communication heuristic  3     5      10   0 / 1     1 / 2
    d5 analysis      llm        10    10     25   1 / 1     2 / 2
    d6 peer (custom) llm        18    9      20   (none)    4 / 2

    An earlier decision on kabir/communication (8 -> 8) is replaced by d2.
    """
    with factory() as db:
        dim = db.scalar(select(Institution).where(Institution.slug == "dim"))
        assert dim is not None
        project = db.scalar(
            select(Assignment).where(
                Assignment.institution_id == dim.id,
                Assignment.title.like("Term Project%"),
            )
        )
        assert project is not None
        rao = db.scalar(select(User).where(User.email == "ananya.rao@dim.edu"))
        assert rao is not None
        subs: dict[str, Submission] = {}
        for key in ("kabir", "meera", "rohan"):
            student = db.scalar(select(User).where(User.email == f"{key}@dim.edu"))
            assert student is not None
            sub = db.scalar(
                select(Submission).where(
                    Submission.assignment_id == project.id,
                    Submission.student_id == student.id,
                )
            )
            assert sub is not None
            subs[key] = sub
        runs = {
            key: db.scalars(
                select(EvaluationRun)
                .where(EvaluationRun.submission_id == sub.id)
                .order_by(EvaluationRun.created_at.desc())
            ).first()
            for key, sub in subs.items()
        }
        assert all(runs.values())
        base = runs["rohan"]
        assert base is not None
        llm_run = EvaluationRun(
            institution_id=dim.id,
            submission_id=base.submission_id,
            submission_version_id=base.submission_version_id,
            rubric_version_id=base.rubric_version_id,
            provider=LLM[0],
            model=LLM[1],
        )
        db.add(llm_run)
        criteria = {
            c.key: c
            for c in db.scalars(
                select(RubricCriterion).where(
                    RubricCriterion.rubric_version_id == base.rubric_version_id
                )
            )
        }
        peer = RubricCriterion(
            institution_id=dim.id,
            rubric_version_id=base.rubric_version_id,
            ordinal=99,
            key="peer_contribution",
            name="Peer contribution",
            max_marks=20,
            descriptors={},
        )
        db.add(peer)
        db.flush()
        t0 = datetime(2026, 12, 1, 10, tzinfo=UTC)
        plan: list[tuple[str, RubricCriterion, Any, float, float]] = [
            ("kabir", criteria["communication"], runs["kabir"], 8, 8),  # superseded
            ("kabir", criteria["analysis_evidence"], runs["kabir"], 20, 20),
            ("kabir", criteria["communication"], runs["kabir"], 8, 6),
            ("meera", criteria["analysis_evidence"], runs["meera"], 15, 12.5),
            ("meera", criteria["communication"], runs["meera"], 3, 5),
            ("rohan", criteria["analysis_evidence"], llm_run, 10, 10),
            ("rohan", peer, llm_run, 18, 9),
        ]
        for i, (key, criterion, run, ai, final) in enumerate(plan):
            db.add(
                ScoreDecision(
                    institution_id=dim.id,
                    submission_id=subs[key].id,
                    criterion_id=criterion.id,
                    evaluation_run_id=run.id,
                    reviewer_id=rao.id,
                    ai_marks=ai,
                    final_marks=final,
                    reason="" if ai == final else "Kabir Singh: see =HYPERLINK note",
                    created_at=t0 + timedelta(minutes=i),
                )
            )
        db.commit()
        return {"project": str(project.id)}


def _by(items: list[dict[str, Any]], field: str, value: str) -> dict[str, Any]:
    return next(i for i in items if i[field] == value)


def test_numbers_match_hand_computed_expectations(login, session_factory) -> None:  # type: ignore[no-untyped-def]
    ids = _seed_decisions(session_factory)
    report = login("ananya.rao@dim.edu").get(URL).json()
    assert report["scope"] == "my_courses"

    overall = report["overall"]
    assert overall["decisions"] == 6  # superseded decision not counted
    assert overall["exact_rate"] == pytest.approx(2 / 6, abs=1e-3)  # d1, d5
    assert overall["within_10_rate"] == pytest.approx(0.5)  # d1, d3 (2.5<=2.5), d5
    assert overall["mean_abs_diff"] == pytest.approx(15.5 / 6, abs=0.01)
    assert overall["mean_abs_diff_percent"] == pytest.approx(95 / 6, abs=0.1)
    assert overall["mean_signed_diff"] == pytest.approx(11.5 / 6, abs=0.01)
    assert overall["mean_signed_diff_percent"] == pytest.approx(55 / 6, abs=0.1)
    assert overall["override_rate"] == pytest.approx(4 / 6, abs=1e-3)
    # The custom criterion has no bands, so the pooled figure uses fifths:
    # observed weight 7/16, expected 78/96, kappa = 1 - 42/78 = 36/78.
    assert overall["kappa_buckets"] == "equal_fifths"
    assert overall["kappa"] == pytest.approx(36 / 78, abs=1e-3)

    per = report["per_criterion"]
    analysis = _by(per, "key", "analysis_evidence")
    assert analysis["decisions"] == 3
    assert analysis["exact_rate"] == pytest.approx(2 / 3, abs=1e-3)
    assert analysis["within_10_rate"] == 1.0
    assert analysis["override_rate"] == pytest.approx(1 / 3, abs=1e-3)
    # Bands: pairs (3,3) (2,1) (1,1); 1 - (3/27)/(15/27) = 0.8.
    assert analysis["kappa_buckets"] == "rubric_bands"
    assert analysis["kappa"] == pytest.approx(0.8)
    comm = _by(per, "key", "communication")
    assert comm["decisions"] == 2
    assert comm["exact_rate"] == 0.0  # 8 -> 8 was superseded by 8 -> 6
    assert comm["mean_abs_diff"] == 2.0
    assert comm["mean_signed_diff"] == 0.0  # +2 and -2
    assert comm["mean_abs_diff_percent"] == 20.0
    assert comm["kappa"] == pytest.approx(0.6)  # 1 - (4/18)/(10/18)
    peer = _by(per, "key", "peer_contribution")
    assert peer["kappa_buckets"] == "equal_fifths"
    assert peer["kappa"] == pytest.approx(0.0)
    assert peer["mean_signed_diff"] == 9.0  # AI too generous

    engines = report["per_engine"]
    heur = _by(engines, "provider", "heuristic")
    assert heur["decisions"] == 4
    assert heur["kappa_buckets"] == "rubric_bands"
    assert heur["kappa"] == pytest.approx(2 / 3, abs=1e-3)  # 1 - (1/3)/1
    assert heur["within_10_rate"] == 0.5
    llm = _by(engines, "provider", LLM[0])
    assert llm["decisions"] == 2
    assert llm["model"] == LLM[1]
    assert llm["kappa"] == pytest.approx(0.0)
    assert {(e["provider"], e["decisions"]) for e in report["engines"]} == {
        ("heuristic", 4),
        (LLM[0], 2),
    }
    assert report["filters"]["assignment_id"] is None
    assert any(a["id"] == ids["project"] for a in report["assignments"])


def test_filters_by_engine_and_assignment(login, session_factory) -> None:  # type: ignore[no-untyped-def]
    ids = _seed_decisions(session_factory)
    rao = login("ananya.rao@dim.edu")
    only_llm = rao.get(URL, params={"provider": LLM[0], "model": LLM[1]}).json()
    assert only_llm["overall"]["decisions"] == 2
    assert [e["provider"] for e in only_llm["per_engine"]] == [LLM[0]]
    # The engine list still offers every engine in scope.
    assert len(only_llm["engines"]) == 2
    one = rao.get(URL, params={"assignment_id": ids["project"]}).json()
    assert one["overall"]["decisions"] == 6
    other = rao.post(
        "/api/v1/assignments",
        json={
            "course_id": next(
                c["id"]
                for c in rao.get("/api/v1/courses").json()
                if c["code"] == "SM-401"
            ),
            "title": "Another project",
        },
    ).json()
    empty = rao.get(URL, params={"assignment_id": other["id"]}).json()
    assert empty["overall"]["decisions"] == 0
    assert empty["overall"]["kappa"] is None
    assert empty["per_criterion"] == []
    assert rao.get(URL, params={"provider": "nope"}).json()["overall"] == (
        agreement.metrics([])
    )


def test_empty_demo_data_reports_nothing_cleanly(login) -> None:  # type: ignore[no-untyped-def]
    report = login("admin@dim.edu").get(URL).json()
    assert report["scope"] == "institution"
    assert report["overall"]["decisions"] == 0
    assert all(v is None for k, v in report["overall"].items() if k != "decisions")
    assert report["per_criterion"] == [] and report["per_engine"] == []
    assert report["engines"] == []
    text = login("admin@dim.edu").get(URL + ".csv").text
    assert text == ",".join(agreement.CSV_COLUMNS) + "\n"


def test_scoping_faculty_admin_and_students(login, session_factory) -> None:  # type: ignore[no-untyped-def]
    ids = _seed_decisions(session_factory)
    assert login("admin@dim.edu").get(URL).json()["overall"]["decisions"] == 6
    iyer = login("vikram.iyer@dim.edu")  # teaches another course
    assert iyer.get(URL).json()["overall"]["decisions"] == 0
    assert iyer.get(URL, params={"assignment_id": ids["project"]}).status_code == 404
    assert (
        iyer.get(URL + ".csv", params={"assignment_id": ids["project"]}).status_code
        == 404
    )
    assert login("aarav@dim.edu").get(URL).status_code == 403
    assert login("aarav@dim.edu").get(URL + ".csv").status_code == 403


def test_cross_tenant_data_never_mixes(login, session_factory) -> None:  # type: ignore[no-untyped-def]
    ids = _seed_decisions(session_factory)
    # Build real decisions in the second tenant through the API.
    nbs = login("faculty@northfield.edu")
    course = nbs.get("/api/v1/courses").json()[0]
    created = nbs.post(
        "/api/v1/assignments",
        json={
            "course_id": course["id"],
            "title": "NBS capstone",
            "template_code": "mba_term_project",
        },
    ).json()
    nbs.post(f"/api/v1/assignments/{created['id']}/publish")
    sub = _submit(login("student@northfield.edu"), created["id"], samples.STRONG_REPORT)
    recs = nbs.get(f"/api/v1/submissions/{sub['id']}").json()["evaluation"][
        "recommendations"
    ]
    res = nbs.post(
        f"/api/v1/submissions/{sub['id']}/decisions",
        json={
            "decisions": [
                {
                    "criterion_id": r["criterion_id"],
                    "final_marks": 0,
                    "reason": "Too thin",
                }
                for r in recs
            ]
        },
    )
    assert res.status_code == 200, res.text

    nbs_report = nbs.get(URL).json()
    assert nbs_report["overall"]["decisions"] == len(recs)
    assert [a["title"] for a in nbs_report["assignments"]] == ["NBS capstone"]
    assert nbs.get(URL, params={"assignment_id": ids["project"]}).status_code == 404
    nbs_csv = list(csv.DictReader(io.StringIO(nbs.get(URL + ".csv").text)))
    assert {r["assignment"] for r in nbs_csv} == {"NBS capstone"}

    # The first tenant's admin and faculty see only their own six.
    for email in ("admin@dim.edu", "ananya.rao@dim.edu"):
        report = login(email).get(URL).json()
        assert report["overall"]["decisions"] == 6
        assert "NBS capstone" not in {a["title"] for a in report["assignments"]}
        assert (
            login(email).get(URL, params={"assignment_id": created["id"]}).status_code
            == 404
        )


def test_csv_rows_are_private_and_defused(login, session_factory) -> None:  # type: ignore[no-untyped-def]
    _seed_decisions(session_factory)
    with session_factory() as db:
        project = db.scalar(select(Assignment).where(Assignment.title.like("Term%")))
        assert project is not None
        project.title = "=SUM(A1:A9) project"
        db.commit()
    response = login("ananya.rao@dim.edu").get(URL + ".csv")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert "attachment" in response.headers["content-disposition"]
    text = response.text
    rows = list(csv.DictReader(io.StringIO(text)))
    assert len(rows) == 6
    assert set(rows[0]) == set(agreement.CSV_COLUMNS)
    assert {r["assignment"] for r in rows} == {"'=SUM(A1:A9) project"}
    peer = next(r for r in rows if r["criterion"] == "Peer contribution")
    assert peer == {
        "assignment": "'=SUM(A1:A9) project",
        "criterion": "Peer contribution",
        "engine_provider": LLM[0],
        "engine_model": LLM[1],
        "ai_marks": "18",
        "final_marks": "9",
        "max_marks": "20",
        "reviewer_role": "Faculty",
        "overridden": "yes",
    }
    assert sum(r["overridden"] == "yes" for r in rows) == 4
    # No student names, ids or free-text reasons leave in the file.
    for leak in ("Kabir", "Meera", "Rohan", "HYPERLINK", "@dim.edu"):
        assert leak not in text
    with session_factory() as db:
        logged = db.scalar(
            select(AuditLog).where(AuditLog.action == "analytics.agreement_exported")
        )
        assert logged is not None and logged.details["rows"] == 6


def test_real_decisions_flow_into_the_report(login) -> None:  # type: ignore[no-untyped-def]
    """Faculty accept one mark and override another through the normal
    review endpoint; the report reflects exactly that."""
    rao = login("ananya.rao@dim.edu")
    project = next(
        a
        for a in rao.get("/api/v1/assignments").json()
        if a["title"].startswith("Term")
    )
    rows = rao.get(f"/api/v1/assignments/{project['id']}/submissions").json()
    kabir = next(r for r in rows if r["student"]["name"] == "Kabir Singh")
    sub_id = kabir["submission"]["id"]
    recs = rao.get(f"/api/v1/submissions/{sub_id}").json()["evaluation"][
        "recommendations"
    ]
    first, second = recs[0], recs[1]
    lower = max(0.0, second["recommended_marks"] - second["max_marks"] * 0.5)
    res = rao.post(
        f"/api/v1/submissions/{sub_id}/decisions",
        json={
            "decisions": [
                {
                    "criterion_id": first["criterion_id"],
                    "final_marks": first["recommended_marks"],
                },
                {
                    "criterion_id": second["criterion_id"],
                    "final_marks": lower,
                    "reason": "Analysis is thinner than it looks",
                },
            ]
        },
    )
    assert res.status_code == 200, res.text
    report = rao.get(URL).json()
    overall = report["overall"]
    assert overall["decisions"] == 2
    assert overall["exact_rate"] == 0.5
    changed = second["recommended_marks"] != lower
    assert overall["override_rate"] == (0.5 if changed else 0.0)
    assert overall["mean_signed_diff"] == pytest.approx(
        (second["recommended_marks"] - lower) / 2, abs=0.01
    )
    assert [e["provider"] for e in report["engines"]] == ["heuristic"]


def test_kappa_helper_edge_cases() -> None:
    assert agreement.quadratic_weighted_kappa([], 5) is None
    # Everything in one bucket on both sides: undefined, not 1.0.
    assert agreement.quadratic_weighted_kappa([(2, 2), (2, 2)], 5) is None
    assert agreement.quadratic_weighted_kappa([(0, 0), (4, 4)], 5) == 1.0
    assert agreement.quadratic_weighted_kappa([(0, 4), (4, 0)], 5) == pytest.approx(
        -1.0
    )
    assert agreement.bucket(20, 25, agreement.BUCKETS_BANDS) == 3
    assert agreement.bucket(14.99, 25, agreement.BUCKETS_BANDS) == 1
    assert agreement.bucket(10, 10, agreement.BUCKETS_FIFTHS) == 4
    assert agreement.bucket(2, 10, agreement.BUCKETS_FIFTHS) == 1
    assert agreement.bucket(1.99, 10, agreement.BUCKETS_FIFTHS) == 0
