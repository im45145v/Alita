"""Learning goals, criterion mappings and the assurance-of-learning report.

The report numbers are checked against values worked out by hand below.
"""

import csv
import io
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from alita import aol
from alita.demo import samples
from alita.models import (
    AuditLog,
    CriterionLearningGoal,
    Institution,
    Membership,
    User,
)
from alita.security import hash_password
from alita.seed import DEMO_PASSWORD

ADMIN = "admin@dim.edu"
RAO = "ananya.rao@dim.edu"
IYER = "vikram.iyer@dim.edu"


def _goal(admin: TestClient, code: str, title: str) -> dict[str, Any]:
    response = admin.post(
        "/api/v1/admin/learning-goals", json={"code": code, "title": title}
    )
    assert response.status_code == 201, response.text
    return response.json()


def _seeded_assignment(client: TestClient) -> dict[str, Any]:
    return next(
        a
        for a in client.get("/api/v1/assignments").json()
        if a["title"].startswith("Term Project")
    )


def _criteria(client: TestClient, assignment_id: str) -> dict[str, dict[str, Any]]:
    detail = client.get(f"/api/v1/assignments/{assignment_id}").json()
    return {c["key"]: c for c in detail["rubric"]["criteria"]}


def _map(admin: TestClient, criterion_id: str, goal_ids: list[str]) -> dict[str, Any]:
    response = admin.put(
        f"/api/v1/admin/criteria/{criterion_id}/learning-goals",
        json={"goal_ids": goal_ids},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _submission_of(faculty: TestClient, assignment_id: str, name: str) -> str:
    rows = faculty.get(f"/api/v1/assignments/{assignment_id}/submissions").json()
    return next(r for r in rows if r["student"]["name"] == name)["submission"]["id"]


def _decide(
    faculty: TestClient,
    sid: str,
    criteria: dict[str, dict[str, Any]],
    marks: dict[str, float],
) -> None:
    """Set the final marks of the given criteria (by key), with a reason."""
    decisions = [
        {"criterion_id": criteria[k]["id"], "final_marks": v, "reason": "Moderated"}
        for k, v in marks.items()
    ]
    response = faculty.post(
        f"/api/v1/submissions/{sid}/decisions", json={"decisions": decisions}
    )
    assert response.status_code == 200, response.text


def _release(faculty: TestClient, sid: str) -> None:
    response = faculty.post(
        f"/api/v1/submissions/{sid}/release", json={"allow_without_viva": True}
    )
    assert response.status_code == 200, response.text


def _row(report: dict[str, Any], code: str, course: str | None) -> dict[str, Any]:
    goal = next(g for g in report["goals"] if g["code"] == code)
    if course is None:
        return goal["overall"]
    return next(c for c in goal["courses"] if c["course_code"] == course)


def test_admin_creates_goals_and_faculty_cannot(login) -> None:  # type: ignore[no-untyped-def]
    admin = login(ADMIN)
    goal = _goal(admin, "LG2", "Analytical thinking")
    assert goal["active"] is True and goal["mapped_criteria"] == 0
    duplicate = admin.post(
        "/api/v1/admin/learning-goals", json={"code": "LG2", "title": "Again"}
    )
    assert duplicate.status_code == 409
    bad_code = admin.post(
        "/api/v1/admin/learning-goals", json={"code": "=cmd", "title": "Formula"}
    )
    assert bad_code.status_code == 422

    faculty = login(RAO)
    assert (
        faculty.post(
            "/api/v1/admin/learning-goals", json={"code": "LG9", "title": "Nope"}
        ).status_code
        == 403
    )
    assert faculty.get("/api/v1/admin/aol/report").status_code == 403
    assert faculty.get("/api/v1/admin/learning-goals/mapping").status_code == 403

    # Retired goals are hidden from people who don't manage goals.
    retired = _goal(admin, "LG9", "Old goal")
    patched = admin.patch(
        f"/api/v1/admin/learning-goals/{retired['id']}", json={"active": False}
    )
    assert patched.json()["active"] is False
    seen = faculty.get("/api/v1/learning-goals").json()
    assert [g["code"] for g in seen] == ["LG2"]
    assert "mapped_criteria" not in seen[0]
    assert {g["code"] for g in admin.get("/api/v1/learning-goals").json()} == {
        "LG2",
        "LG9",
    }
    # A retired goal can't be newly mapped.
    criterion = _criteria(admin, _seeded_assignment(admin)["id"])["communication"]
    refused = admin.put(
        f"/api/v1/admin/criteria/{criterion['id']}/learning-goals",
        json={"goal_ids": [retired["id"]]},
    )
    assert refused.status_code == 422


def test_mapping_leaves_published_rubric_unchanged_and_carries_forward(
    login,  # type: ignore[no-untyped-def]
    session_factory: sessionmaker[Session],
) -> None:
    admin = login(ADMIN)
    faculty = login(RAO)
    lg = _goal(admin, "LG2", "Analytical thinking")
    assignment = _seeded_assignment(faculty)
    before = faculty.get(f"/api/v1/assignments/{assignment['id']}").json()["rubric"]
    analysis = next(c for c in before["criteria"] if c["key"] == "analysis_evidence")

    assert _map(admin, analysis["id"], [lg["id"]])["goal_ids"] == [lg["id"]]
    after = faculty.get(f"/api/v1/assignments/{assignment['id']}").json()["rubric"]
    # Same version, same content hash: mapping is reporting metadata.
    assert after["id"] == before["id"]
    assert after["content_hash"] == before["content_hash"]
    shown = next(c for c in after["criteria"] if c["key"] == "analysis_evidence")
    assert [g["code"] for g in shown["learning_goals"]] == ["LG2"]

    listing = admin.get("/api/v1/admin/learning-goals/mapping").json()
    mapped = next(a for a in listing if a["id"] == assignment["id"])
    crit = next(
        c for c in mapped["rubrics"][0]["criteria"] if c["id"] == analysis["id"]
    )
    assert crit["goal_ids"] == [lg["id"]]
    assert admin.get("/api/v1/learning-goals").json()[0]["mapped_criteria"] == 1

    # A new rubric version keeps the mapping where key and name are unchanged
    # and drops it where the criterion was renamed.
    criteria = [
        {
            "key": c["key"],
            "name": c["name"],
            "max_marks": c["max_marks"],
            "description": c["description"],
        }
        for c in before["criteria"]
    ]
    draft = faculty.put(
        f"/api/v1/assignments/{assignment['id']}/rubric", json={"criteria": criteria}
    ).json()["draft_rubric"]
    carried = next(c for c in draft["criteria"] if c["key"] == "analysis_evidence")
    assert carried["id"] != analysis["id"]
    assert [g["code"] for g in carried["learning_goals"]] == ["LG2"]
    for c in criteria:
        if c["key"] == "analysis_evidence":
            c["name"] = "Quantitative analysis"
    redraft = faculty.put(
        f"/api/v1/assignments/{assignment['id']}/rubric", json={"criteria": criteria}
    ).json()["draft_rubric"]
    renamed = next(c for c in redraft["criteria"] if c["key"] == "analysis_evidence")
    assert renamed["learning_goals"] == []
    # The published version's own mapping is untouched.
    with session_factory() as db:
        rows = db.scalars(
            select(CriterionLearningGoal.criterion_id).where(
                CriterionLearningGoal.goal_id == uuid.UUID(lg["id"])
            )
        ).all()
        assert [str(r) for r in rows] == [analysis["id"]]
        actions = db.scalars(
            select(AuditLog.action).where(
                AuditLog.action == "learning_goal.mapping_changed"
            )
        ).all()
        assert len(actions) == 1

    # Removing a mapping.
    assert _map(admin, analysis["id"], [])["goal_ids"] == []


def _nbs_admin(session_factory: sessionmaker[Session]) -> None:
    with session_factory() as db:
        nbs = db.scalar(select(Institution).where(Institution.slug == "nbs"))
        assert nbs is not None
        user = User(
            email="admin@northfield.edu",
            display_name="Northfield Admin",
            password_hash=hash_password(DEMO_PASSWORD),
        )
        db.add(user)
        db.flush()
        db.add(
            Membership(
                institution_id=nbs.id, user_id=user.id, role_code="institution_admin"
            )
        )
        db.commit()


def test_another_institution_cannot_see_or_map(
    login,  # type: ignore[no-untyped-def]
    session_factory: sessionmaker[Session],
) -> None:
    admin = login(ADMIN)
    lg = _goal(admin, "LG2", "Analytical thinking")
    criterion = _criteria(admin, _seeded_assignment(admin)["id"])["communication"]
    _map(admin, criterion["id"], [lg["id"]])

    _nbs_admin(session_factory)
    other = login("admin@northfield.edu")
    assert other.get("/api/v1/learning-goals").json() == []
    assert other.get("/api/v1/admin/learning-goals/mapping").json() == []
    assert other.get("/api/v1/admin/aol/report").json()["goals"] == []
    assert (
        other.patch(
            f"/api/v1/admin/learning-goals/{lg['id']}", json={"title": "Taken over"}
        ).status_code
        == 404
    )
    # Their own goal can't be put on our criterion, nor our goal on theirs.
    mine = _goal(other, "NB1", "Northfield goal")
    assert (
        other.put(
            f"/api/v1/admin/criteria/{criterion['id']}/learning-goals",
            json={"goal_ids": [mine["id"]]},
        ).status_code
        == 404
    )
    assert (
        admin.put(
            f"/api/v1/admin/criteria/{criterion['id']}/learning-goals",
            json={"goal_ids": [mine["id"]]},
        ).status_code
        == 422
    )
    with session_factory() as db:
        # The database refuses a mapping row across tenants.
        nbs = db.scalar(select(Institution).where(Institution.slug == "nbs"))
        assert nbs is not None
        db.add(
            CriterionLearningGoal(
                institution_id=nbs.id,
                criterion_id=uuid.UUID(criterion["id"]),
                goal_id=uuid.UUID(lg["id"]),
            )
        )
        with pytest.raises(IntegrityError):
            db.flush()
        db.rollback()
    still = admin.get(f"/api/v1/assignments/{_seeded_assignment(admin)['id']}").json()
    comm = next(c for c in still["rubric"]["criteria"] if c["key"] == "communication")
    assert [g["code"] for g in comm["learning_goals"]] == ["LG2"]


def _second_course_assignment(iyer: TestClient) -> dict[str, Any]:
    course = next(
        c for c in iyer.get("/api/v1/courses").json() if c["code"] == "MR-402"
    )
    created = iyer.post(
        "/api/v1/assignments",
        json={
            "course_id": course["id"],
            "title": "Research design project",
            "kind": "term_project",
            "template_code": "mba_term_project",
        },
    )
    assert created.status_code == 201, created.text
    return iyer.post(f"/api/v1/assignments/{created.json()['id']}/publish").json()


def test_report_numbers_from_released_results_only(
    login,  # type: ignore[no-untyped-def]
    session_factory: sessionmaker[Session],
) -> None:
    admin = login(ADMIN)
    rao = login(RAO)
    iyer = login(IYER)
    lg1 = _goal(admin, "LG1", "Analytical thinking")
    lg2 = _goal(admin, "LG2", "=HYPERLINK(evil)")
    _goal(admin, "LG3", "Ethics")  # mapped to nothing

    seeded = _seeded_assignment(rao)
    sm = _criteria(admin, seeded["id"])
    _map(admin, sm["structuring_frameworks"]["id"], [lg1["id"]])  # max 15
    _map(admin, sm["analysis_evidence"]["id"], [lg1["id"]])  # max 25
    _map(admin, sm["communication"]["id"], [lg2["id"]])  # max 10

    kabir = _submission_of(rao, seeded["id"], "Kabir Singh")
    meera = _submission_of(rao, seeded["id"], "Meera Pillai")
    rohan = _submission_of(rao, seeded["id"], "Rohan Das")
    _decide(
        rao,
        kabir,
        sm,
        {"structuring_frameworks": 12, "analysis_evidence": 22, "communication": 6},
    )
    _decide(
        rao,
        meera,
        sm,
        {"structuring_frameworks": 6, "analysis_evidence": 14, "communication": 8},
    )
    # Rohan's marks are decided but never released: excluded.
    _decide(
        rao,
        rohan,
        sm,
        {"structuring_frameworks": 15, "analysis_evidence": 25, "communication": 10},
    )
    _release(rao, kabir)
    _release(rao, meera)

    # A second course: Kabir again, so the overall row adds courses up.
    research = _second_course_assignment(iyer)
    mr = {c["key"]: c for c in research["rubric"]["criteria"]}
    _map(admin, mr["structuring_frameworks"]["id"], [lg1["id"]])
    _map(admin, mr["analysis_evidence"]["id"], [lg1["id"]])
    student = login("kabir@dim.edu")
    sub = student.post(
        f"/api/v1/assignments/{research['id']}/submissions",
        files={"files": ("r.md", samples.STRONG_REPORT.encode(), "text/markdown")},
    ).json()
    _decide(
        iyer, sub["id"], mr, {"structuring_frameworks": 15, "analysis_evidence": 23}
    )
    _release(iyer, sub["id"])

    report = admin.get("/api/v1/admin/aol/report").json()
    assert report["thresholds"] == {"meets_at": 60.0, "exceeds_at": 80.0}
    assert report["results_counted"] == 3
    assert [g["code"] for g in report["goals"]] == ["LG1", "LG2", "LG3"]

    # LG1 in SM-401: Kabir (12+22)/40 = 85% exceeds, Meera (6+14)/40 = 50%
    # below. Mean 67.5.
    sm_lg1 = _row(report, "LG1", "SM-401")
    assert sm_lg1["term"] == "Term IV"
    assert sm_lg1["students_assessed"] == 2
    assert sm_lg1["mean_percent"] == 67.5
    assert (sm_lg1["below_count"], sm_lg1["meets_count"], sm_lg1["exceeds_count"]) == (
        1,
        0,
        1,
    )
    assert sm_lg1["below_share"] == 50.0 and sm_lg1["meets_or_exceeds_share"] == 50.0
    # LG1 in MR-402: Kabir (15+23)/40 = 95%.
    mr_lg1 = _row(report, "LG1", "MR-402")
    assert mr_lg1["students_assessed"] == 1 and mr_lg1["mean_percent"] == 95.0
    assert mr_lg1["exceeds_count"] == 1
    # LG1 overall: Kabir (34+38)/80 = 90%, Meera 50%. Mean 70.0.
    overall = _row(report, "LG1", None)
    assert overall["students_assessed"] == 2 and overall["mean_percent"] == 70.0
    assert (overall["below_count"], overall["exceeds_count"]) == (1, 1)
    # LG2: Kabir 6/10 = 60% (meets, on the boundary), Meera 8/10 = 80%
    # (exceeds, on the boundary). Mean 70.0.
    lg2_row = _row(report, "LG2", "SM-401")
    assert lg2_row["students_assessed"] == 2 and lg2_row["mean_percent"] == 70.0
    assert (lg2_row["below_count"], lg2_row["meets_count"]) == (0, 1)
    assert lg2_row["exceeds_count"] == 1 and lg2_row["meets_or_exceeds_share"] == 100.0
    # A goal with no evidence is listed with nothing assessed.
    lg3 = next(g for g in report["goals"] if g["code"] == "LG3")
    assert lg3["overall"] is None and lg3["courses"] == []

    # Thresholds are per institution and change the bands, not the marks.
    assert (
        admin.put(
            "/api/v1/admin/aol/settings", json={"meets_at": 90, "exceeds_at": 80}
        ).status_code
        == 422
    )
    assert (
        rao.put(
            "/api/v1/admin/aol/settings", json={"meets_at": 50, "exceeds_at": 90}
        ).status_code
        == 403
    )
    saved = admin.put(
        "/api/v1/admin/aol/settings", json={"meets_at": 50, "exceeds_at": 90}
    )
    assert saved.json() == {"meets_at": 50.0, "exceeds_at": 90.0}
    again = admin.get("/api/v1/admin/aol/report").json()
    sm_lg1 = _row(again, "LG1", "SM-401")
    assert (sm_lg1["below_count"], sm_lg1["meets_count"], sm_lg1["exceeds_count"]) == (
        0,
        2,
        0,
    )
    assert sm_lg1["mean_percent"] == 67.5

    # CSV: anonymised counts, formulas defused, export audited.
    response = admin.get("/api/v1/admin/aol/report.csv")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert "attachment" in response.headers["content-disposition"]
    text = response.text
    for name in ("Kabir", "Meera", "Rohan", "@dim.edu"):
        assert name not in text
    rows = list(csv.DictReader(io.StringIO(text)))
    assert rows[0].keys() == set(aol.CSV_COLUMNS)
    lg2_csv = [r for r in rows if r["goal_code"] == "LG2"]
    assert lg2_csv and all(r["goal_title"] == "'=HYPERLINK(evil)" for r in lg2_csv)
    all_lg1 = next(
        r for r in rows if r["goal_code"] == "LG1" and r["course_name"] == "All courses"
    )
    assert all_lg1["students_assessed"] == "2" and all_lg1["mean_percent"] == "70.0"
    assert all_lg1["meets_threshold"] == "50.0"
    with session_factory() as db:
        assert db.scalar(
            select(AuditLog).where(AuditLog.action == "aol.report_exported")
        )
        assert db.scalar(
            select(AuditLog).where(AuditLog.action == "aol.thresholds_changed")
        )


def test_results_released_before_criterion_ids_match_by_name(
    login,  # type: ignore[no-untyped-def]
    session_factory: sessionmaker[Session],
) -> None:
    """Older results recorded only the criterion name in their breakdown."""
    admin = login(ADMIN)
    rao = login(RAO)
    lg = _goal(admin, "LG1", "Analytical thinking")
    seeded = _seeded_assignment(rao)
    analysis = _criteria(admin, seeded["id"])["analysis_evidence"]
    _map(admin, analysis["id"], [lg["id"]])
    kabir = _submission_of(rao, seeded["id"], "Kabir Singh")
    _decide(rao, kabir, _criteria(admin, seeded["id"]), {"analysis_evidence": 20})
    _release(rao, kabir)
    from alita.models import Result

    with session_factory() as db:
        result = db.scalar(select(Result))
        assert result is not None
        result.breakdown = [
            {k: v for k, v in line.items() if k != "criterion_id"}
            for line in result.breakdown
        ]
        db.commit()
    row = _row(admin.get("/api/v1/admin/aol/report").json(), "LG1", "SM-401")
    assert row["students_assessed"] == 1 and row["mean_percent"] == 80.0


def test_defuse_and_bands() -> None:
    assert aol.defuse("=1+1") == "'=1+1"
    assert aol.defuse("@SUM(A1)") == "'@SUM(A1)"
    assert aol.defuse("-2") == "'-2"
    assert aol.defuse("\tx") == "'\tx"
    assert aol.defuse("LG1") == "LG1"
    assert aol.defuse(5) == 5
    t = aol.Thresholds()
    assert aol.band(59.99, t) == "below"
    assert aol.band(100 * 0.6, t) == "meets"
    assert aol.band(80, t) == "exceeds"
    inst = Institution(name="x", slug="x", configuration={"aol": {"meets_at": "x"}})
    assert aol.thresholds(inst) == aol.Thresholds()
