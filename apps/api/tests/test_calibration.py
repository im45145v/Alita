"""Blind calibration: building the set, marking blind, and the blind view of
the AI agreement report.

The point of the feature is that blind marks are given without the AI's
marks in view, so the most important checks here are what the blind
endpoint leaves out, that faculty who already decided with the AI's marks
in view cannot mark blind, and that blind marks never reach decisions,
results or students."""

import csv
import io
import json
import uuid
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from alita import agreement
from alita.models import (
    Assignment,
    AuditLog,
    BlindMark,
    CalibrationItem,
    CriterionRecommendation,
    EvaluationRun,
    OrgUnit,
    ScoreDecision,
    Submission,
    UnitMembership,
    User,
)

AGREEMENT = "/api/v1/analytics/agreement"
RAO = "ananya.rao@dim.edu"
IYER = "vikram.iyer@dim.edu"  # teaches another course unless added below

# Keys that carry the AI's view or other people's marks. None may appear
# anywhere in the blind marking payload.
FORBIDDEN_KEYS = {
    "recommended_marks",
    "recommendations",
    "evaluation",
    "evidence",
    "rationale",
    "confidence",
    "level",
    "integrity",
    "risk",
    "decisions",
    "ai_marks",
    "final_marks",
    "total_recommended",
    "summary",
    "plan",
    "meta",
    "analysis",
    "student",
    "history",
}


def _keys(value: Any) -> set[str]:
    if isinstance(value, dict):
        out = set(value)
        for v in value.values():
            out |= _keys(v)
        return out
    if isinstance(value, list):
        out = set()
        for v in value:
            out |= _keys(v)
        return out
    return set()


def _project(factory: sessionmaker[Session]) -> Assignment:
    with factory() as db:
        project = db.scalar(select(Assignment).where(Assignment.title.like("Term%")))
        assert project is not None
        return project


def _teach_strategy(factory: sessionmaker[Session], email: str) -> None:
    """Make another faculty member a teacher of the term project's course."""
    project = _project(factory)
    with factory() as db:
        user = db.scalar(select(User).where(User.email == email))
        assert user is not None
        db.add(
            UnitMembership(
                institution_id=project.institution_id,
                unit_id=project.course_id,
                user_id=user.id,
                role="faculty",
            )
        )
        db.commit()


def _sample(client: TestClient, assignment_id: Any, size: int) -> dict[str, Any]:
    res = client.post(
        f"/api/v1/assignments/{assignment_id}/calibration",
        json={"sample_size": size},
    )
    assert res.status_code == 200, res.text
    return res.json()


def _ai_marks(
    factory: sessionmaker[Session], item_id: str
) -> tuple[str, dict[str, float], dict[str, float]]:
    """(submission id, AI marks by criterion id, max marks by criterion id)
    for the latest run of the item's submission."""
    with factory() as db:
        item = db.get(CalibrationItem, uuid.UUID(item_id))
        assert item is not None
        run = db.scalars(
            select(EvaluationRun)
            .where(EvaluationRun.submission_id == item.submission_id)
            .order_by(EvaluationRun.created_at.desc())
        ).first()
        assert run is not None
        recs = list(
            db.scalars(
                select(CriterionRecommendation).where(
                    CriterionRecommendation.evaluation_run_id == run.id
                )
            )
        )
        return (
            str(item.submission_id),
            {str(r.criterion_id): r.recommended_marks for r in recs},
            {str(r.criterion_id): r.max_marks for r in recs},
        )


def test_build_set_mark_blind_and_report(login, session_factory) -> None:  # type: ignore[no-untyped-def]
    project = _project(session_factory)
    rao = login(RAO)
    view = rao.get(f"/api/v1/assignments/{project.id}/calibration").json()
    assert view["items"] == [] and view["candidates"] == 3

    view = _sample(rao, project.id, 2)
    assert [i["label"] for i in view["items"]] == ["Item 1", "Item 2"]
    assert {i["how"] for i in view["items"]} == {"random"}
    assert view["candidates"] == 1
    # Asking for more than are left adds what is left, then refuses.
    assert len(_sample(rao, project.id, 5)["items"]) == 3
    res = rao.post(
        f"/api/v1/assignments/{project.id}/calibration", json={"sample_size": 1}
    )
    assert res.status_code == 409
    with session_factory() as db:
        logged = list(
            db.scalars(
                select(AuditLog).where(AuditLog.action == "calibration.items_added")
            )
        )
        assert [entry.details["added"] for entry in logged] == [2, 1]

    items = rao.get("/api/v1/calibration").json()["items"]
    assert len(items) == 3 and all(i["can_mark"] and not i["marked"] for i in items)
    item_id = items[0]["id"]
    sub_id, ai, maxes = _ai_marks(session_factory, item_id)
    a, b = sorted(ai)[:2]

    # First a wrong mark on criterion a, then the corrected one: latest wins.
    res = rao.post(
        f"/api/v1/calibration/{item_id}/marks",
        json={"marks": [{"criterion_id": a, "marks": 0}]},
    )
    assert res.status_code == 200, res.text
    # Half the maximum away from the AI, whichever way stays in range.
    half = 0.5 * maxes[b]
    blind_b = ai[b] - half if ai[b] >= half else ai[b] + half
    res = rao.post(
        f"/api/v1/calibration/{item_id}/marks",
        json={
            "marks": [
                {"criterion_id": a, "marks": ai[a]},
                {"criterion_id": b, "marks": blind_b},
            ]
        },
    )
    assert res.status_code == 200, res.text
    assert res.json()["my_marks"] == {a: ai[a], b: blind_b}
    assert rao.get("/api/v1/calibration").json()["items"][0]["marked"]

    # Two items Rao could still mark blind are unmarked: no blind figures.
    blind = rao.get(AGREEMENT).json()["blind"]
    assert blind == {
        "withheld": True,
        "reason": blind["reason"],
        "calibration_items": 3,
        "to_mark": 2,
    }
    assert rao.get(AGREEMENT + "/blind.csv").status_code == 403

    # A normal decision on a calibration submission ends blindness there.
    other_item = items[1]["id"]
    other_sub, other_ai, _ = _ai_marks(session_factory, other_item)
    res = rao.post(
        f"/api/v1/submissions/{other_sub}/decisions",
        json={
            "decisions": [
                {"criterion_id": cid, "final_marks": marks}
                for cid, marks in other_ai.items()
            ]
        },
    )
    assert res.status_code == 200, res.text
    assert rao.get(AGREEMENT).json()["blind"]["to_mark"] == 1
    # So does opening the last one's review page.
    third_sub, _, _ = _ai_marks(session_factory, items[2]["id"])
    assert rao.get(f"/api/v1/submissions/{third_sub}").status_code == 200

    report = rao.get(AGREEMENT).json()
    blind = report["blind"]
    assert blind["withheld"] is False
    assert blind["calibration_items"] == 3 and blind["marked_items"] == 1
    assert blind["overall"]["decisions"] == 2
    assert blind["overall"]["exact_rate"] == 0.5
    assert blind["overall"]["mean_signed_diff"] == round((ai[b] - blind_b) / 2, 2)
    assert blind["overall"]["override_rate"] == 0.5
    assert len(blind["per_criterion"]) == 2 and len(blind["per_engine"]) == 1
    # The decisions are on a submission with no blind marks, so the paired
    # unblind figures have nothing to compare.
    assert blind["unblind_same_submissions"]["decisions"] == 0
    assert report["overall"]["decisions"] == len(other_ai)
    # Seeing the blind figures made Rao's blind marks final.
    res = rao.post(
        f"/api/v1/calibration/{item_id}/marks",
        json={"marks": [{"criterion_id": a, "marks": 0}]},
    )
    assert res.status_code == 409

    # Paired unblind figures use only the criteria that were marked blind.
    assert len(ai) > 2
    res = rao.post(
        f"/api/v1/submissions/{sub_id}/decisions",
        json={
            "decisions": [
                {"criterion_id": cid, "final_marks": marks} for cid, marks in ai.items()
            ]
        },
    )
    assert res.status_code == 200, res.text
    blind = rao.get(AGREEMENT).json()["blind"]
    assert blind["unblind_same_submissions"]["decisions"] == 2
    assert blind["unblind_same_submissions"]["exact_rate"] == 1.0

    # The blind CSV: one row per counted blind mark, no names, audited.
    res = rao.get(AGREEMENT + "/blind.csv")
    assert res.status_code == 200
    assert "attachment" in res.headers["content-disposition"]
    rows = list(csv.DictReader(io.StringIO(res.text)))
    assert len(rows) == 2
    assert tuple(rows[0]) == agreement.BLIND_CSV_COLUMNS
    assert sorted(float(r["blind_marks"]) for r in rows) == sorted([ai[a], blind_b])
    for name in ("Kabir", "Meera", "Rohan", sub_id):
        assert name not in res.text
    with session_factory() as db:
        logged = db.scalar(
            select(AuditLog).where(
                AuditLog.action == "analytics.blind_agreement_exported"
            )
        )
        assert logged is not None and logged.details["rows"] == 2
        assert (
            db.scalar(
                select(func.count())
                .select_from(AuditLog)
                .where(AuditLog.action == "calibration.blind_marked")
            )
            == 2
        )


def test_blind_view_hides_ai_marks_and_other_faculty_marks(
    login, session_factory
) -> None:  # type: ignore[no-untyped-def]
    project = _project(session_factory)
    _teach_strategy(session_factory, IYER)
    rao, iyer = login(RAO), login(IYER)
    item_id = _sample(rao, project.id, 1)["items"][0]["id"]
    _, ai, maxes = _ai_marks(session_factory, item_id)
    cid = next(c for c in ai if maxes[c] >= 4)
    # Iyer marks first with an unusual value Rao must never see.
    res = iyer.post(
        f"/api/v1/calibration/{item_id}/marks",
        json={"marks": [{"criterion_id": cid, "marks": 3.37}]},
    )
    assert res.status_code == 200, res.text

    res = rao.get(f"/api/v1/calibration/{item_id}")
    assert res.status_code == 200
    body = res.json()
    assert _keys(body) & FORBIDDEN_KEYS == set()
    assert body["my_marks"] == {} and body["can_mark"] is True
    assert body["criteria"] and body["report"]
    text = json.dumps(body)
    assert "3.37" not in text
    with session_factory() as db:
        item = db.get(CalibrationItem, uuid.UUID(item_id))
        assert item is not None
        sub = db.get(Submission, item.submission_id)
        assert sub is not None
        student = db.get(User, sub.student_id)
        assert student is not None
        rationales = list(
            db.scalars(
                select(CriterionRecommendation.rationale)
                .join(
                    EvaluationRun,
                    EvaluationRun.id == CriterionRecommendation.evaluation_run_id,
                )
                .where(EvaluationRun.submission_id == sub.id)
            )
        )
    assert student.display_name not in text
    assert rationales and not any(r and r in text for r in rationales)
    # Iyer sees only Iyer's own mark.
    assert iyer.get(f"/api/v1/calibration/{item_id}").json()["my_marks"] == {cid: 3.37}
    # The set view shows how many have marked, not what they gave.
    view = rao.get(f"/api/v1/assignments/{project.id}/calibration").json()
    assert view["items"][0]["blind_markers"] == 1
    assert "3.37" not in json.dumps(view)


def test_blind_marks_never_change_decisions_results_or_student_views(
    login, session_factory
) -> None:  # type: ignore[no-untyped-def]
    project = _project(session_factory)
    rao = login(RAO)
    with session_factory() as db:
        kabir = db.scalar(select(User).where(User.email == "kabir@dim.edu"))
        assert kabir is not None
        sub = db.scalar(
            select(Submission).where(
                Submission.assignment_id == project.id,
                Submission.student_id == kabir.id,
            )
        )
        assert sub is not None
        status_before = sub.status
    res = rao.post(
        f"/api/v1/assignments/{project.id}/calibration",
        json={"submission_ids": [str(sub.id)]},
    )
    assert res.status_code == 200, res.text
    assert res.json()["items"][0]["how"] == "picked"
    item_id = res.json()["items"][0]["id"]
    _, ai, _ = _ai_marks(session_factory, item_id)
    res = rao.post(
        f"/api/v1/calibration/{item_id}/marks",
        json={"marks": [{"criterion_id": c, "marks": 0} for c in ai]},
    )
    assert res.status_code == 200, res.text

    with session_factory() as db:
        assert db.scalar(select(func.count()).select_from(ScoreDecision)) == 0
        refreshed = db.get(Submission, sub.id)
        assert refreshed is not None and refreshed.status == status_before
    staff = rao.get(f"/api/v1/submissions/{sub.id}").json()
    assert staff["decisions"] == {}
    student_view = login("kabir@dim.edu").get(f"/api/v1/submissions/{sub.id}")
    assert student_view.status_code == 200
    assert "blind" not in student_view.text and "calibration" not in student_view.text

    # Release uses the AI marks (no decisions), not the blind zeros.
    res = rao.post(f"/api/v1/submissions/{sub.id}/release", json={"feedback": ""})
    assert res.status_code == 200, res.text
    result = (
        login("kabir@dim.edu").get(f"/api/v1/submissions/{sub.id}").json()["result"]
    )
    assert abs(result["total_marks"] - sum(ai.values())) < 0.01
    assert result["total_marks"] > 0


def test_faculty_who_decided_cannot_mark_blind(login, session_factory) -> None:  # type: ignore[no-untyped-def]
    project = _project(session_factory)
    rao = login(RAO)
    item_id = _sample(rao, project.id, 1)["items"][0]["id"]
    sub_id, ai, maxes = _ai_marks(session_factory, item_id)
    cid = next(iter(ai))
    for bad in (
        [{"criterion_id": cid, "marks": maxes[cid] + 1}],
        [{"criterion_id": str(project.id), "marks": 1}],
        [{"criterion_id": cid, "marks": 1}, {"criterion_id": cid, "marks": 1}],
        [{"criterion_id": cid, "marks": -1}],
    ):
        res = rao.post(f"/api/v1/calibration/{item_id}/marks", json={"marks": bad})
        assert res.status_code == 422, (bad, res.text)

    res = rao.post(
        f"/api/v1/submissions/{sub_id}/decisions",
        json={"decisions": [{"criterion_id": cid, "final_marks": ai[cid]}]},
    )
    assert res.status_code == 200, res.text
    body = rao.get(f"/api/v1/calibration/{item_id}").json()
    assert body["can_mark"] is False and "not be blind" in body["blocked_reason"]
    assert rao.get("/api/v1/calibration").json()["items"][0]["can_mark"] is False
    res = rao.post(
        f"/api/v1/calibration/{item_id}/marks",
        json={"marks": [{"criterion_id": cid, "marks": 1}]},
    )
    assert res.status_code == 409
    with session_factory() as db:
        assert db.scalar(select(func.count()).select_from(BlindMark)) == 0


def test_permissions_and_course_scope(login, session_factory) -> None:  # type: ignore[no-untyped-def]
    project = _project(session_factory)
    rao = login(RAO)
    item_id = _sample(rao, project.id, 1)["items"][0]["id"]
    _, ai, _ = _ai_marks(session_factory, item_id)
    mark = {"marks": [{"criterion_id": next(iter(ai)), "marks": 1}]}
    set_url = f"/api/v1/assignments/{project.id}/calibration"
    item_url = f"/api/v1/calibration/{item_id}"

    student = login("kabir@dim.edu")
    admin = login("admin@dim.edu")
    for client in (student, admin):
        assert client.get(set_url).status_code == 403
        assert client.post(set_url, json={"sample_size": 1}).status_code == 403
        assert client.get("/api/v1/calibration").status_code == 403
        assert client.get(item_url).status_code == 403
        assert client.post(item_url + "/marks", json=mark).status_code == 403
    assert student.get(AGREEMENT + "/blind.csv").status_code == 403

    iyer = login(IYER)  # faculty of another course in the same institution
    assert iyer.get(set_url).status_code == 404
    assert iyer.post(set_url, json={"sample_size": 1}).status_code == 404
    assert iyer.get(item_url).status_code == 404
    assert iyer.post(item_url + "/marks", json=mark).status_code == 404
    assert iyer.get("/api/v1/calibration").json()["items"] == []
    assert (
        iyer.get(AGREEMENT, params={"assignment_id": str(project.id)}).status_code
        == 404
    )
    assert iyer.get(AGREEMENT).json()["blind"]["calibration_items"] == 0

    # Body must pick one way to add; another assessment's submission is refused.
    assert rao.post(set_url, json={}).status_code == 422
    assert (
        rao.post(
            set_url, json={"sample_size": 1, "submission_ids": [item_id]}
        ).status_code
        == 422
    )
    assert rao.post(set_url, json={"submission_ids": [item_id]}).status_code == 422
    with session_factory() as db:
        assert db.scalar(select(func.count()).select_from(BlindMark)) == 0


def test_cross_tenant_calibration_never_mixes(login, session_factory) -> None:  # type: ignore[no-untyped-def]
    project = _project(session_factory)
    rao = login(RAO)
    item_id = _sample(rao, project.id, 1)["items"][0]["id"]
    _, ai, _ = _ai_marks(session_factory, item_id)
    cid = next(iter(ai))
    assert (
        rao.post(
            f"/api/v1/calibration/{item_id}/marks",
            json={"marks": [{"criterion_id": cid, "marks": 1}]},
        ).status_code
        == 200
    )
    nbs = login("faculty@northfield.edu")
    assert nbs.get(f"/api/v1/assignments/{project.id}/calibration").status_code == 404
    assert (
        nbs.post(
            f"/api/v1/assignments/{project.id}/calibration", json={"sample_size": 1}
        ).status_code
        == 404
    )
    assert nbs.get(f"/api/v1/calibration/{item_id}").status_code == 404
    assert (
        nbs.post(
            f"/api/v1/calibration/{item_id}/marks",
            json={"marks": [{"criterion_id": cid, "marks": 1}]},
        ).status_code
        == 404
    )
    assert nbs.get("/api/v1/calibration").json()["items"] == []
    blind = nbs.get(AGREEMENT).json()["blind"]
    assert blind["calibration_items"] == 0 and blind["overall"]["decisions"] == 0
    assert nbs.get(AGREEMENT + "/blind.csv").text.count("\n") == 1

    # NBS's own course cannot borrow a DIM submission by id either.
    with session_factory() as db:
        nbs_course = db.scalar(select(OrgUnit).where(OrgUnit.code == "ST-501"))
        assert nbs_course is not None
    created = nbs.post(
        "/api/v1/assignments",
        json={
            "course_id": str(nbs_course.id),
            "title": "NBS capstone",
            "template_code": "mba_term_project",
        },
    ).json()
    with session_factory() as db:
        dim_sub = db.scalar(
            select(Submission).where(Submission.assignment_id == project.id)
        )
        assert dim_sub is not None
    res = nbs.post(
        f"/api/v1/assignments/{created['id']}/calibration",
        json={"submission_ids": [str(dim_sub.id)]},
    )
    assert res.status_code == 422


def test_opening_the_review_page_ends_blindness(login, session_factory) -> None:  # type: ignore[no-untyped-def]
    """Course faculty who open a calibration submission's review page see the
    AI's marks; that view is recorded once and blocks blind marking."""
    project = _project(session_factory)
    _teach_strategy(session_factory, IYER)
    rao, iyer = login(RAO), login(IYER)
    item_id = _sample(rao, project.id, 1)["items"][0]["id"]
    sub_id, ai, _ = _ai_marks(session_factory, item_id)
    with session_factory() as db:
        outside = db.scalar(
            select(Submission.id).where(
                Submission.assignment_id == project.id,
                Submission.id != uuid.UUID(sub_id),
            )
        )
    # A submission outside the set records nothing.
    assert rao.get(f"/api/v1/submissions/{outside}").status_code == 200
    for _ in range(2):
        assert rao.get(f"/api/v1/submissions/{sub_id}").status_code == 200
    with session_factory() as db:
        seen = list(
            db.scalars(
                select(AuditLog).where(AuditLog.action == "calibration.ai_marks_seen")
            )
        )
    assert [(entry.target_id, entry.target_type) for entry in seen] == [
        (sub_id, "submission")
    ]
    body = rao.get(f"/api/v1/calibration/{item_id}").json()
    assert body["can_mark"] is False
    mark = {"marks": [{"criterion_id": next(iter(ai)), "marks": 1}]}
    assert (
        rao.post(f"/api/v1/calibration/{item_id}/marks", json=mark).status_code == 409
    )
    # Another course teacher who has not opened it can still mark blind.
    assert iyer.get(f"/api/v1/calibration/{item_id}").json()["can_mark"] is True
    assert (
        iyer.post(f"/api/v1/calibration/{item_id}/marks", json=mark).status_code == 200
    )


def test_blind_figures_wait_for_your_own_blind_marks(login, session_factory) -> None:  # type: ignore[no-untyped-def]
    """A course teacher who can still mark an item blind sees neither the
    blind figures nor the blind CSV (both put the AI's marks beside
    colleagues' blind marks). Institution analytics sees them."""
    project = _project(session_factory)
    _teach_strategy(session_factory, IYER)
    rao, iyer = login(RAO), login(IYER)
    item_id = _sample(rao, project.id, 1)["items"][0]["id"]
    _, ai, _ = _ai_marks(session_factory, item_id)
    cid = next(iter(ai))
    url = f"/api/v1/calibration/{item_id}/marks"
    assert (
        rao.post(url, json={"marks": [{"criterion_id": cid, "marks": 1}]}).status_code
        == 200
    )

    blind = iyer.get(AGREEMENT).json()["blind"]
    assert blind["withheld"] is True and blind["to_mark"] == 1
    assert "overall" not in blind and "per_criterion" not in blind
    res = iyer.get(AGREEMENT + "/blind.csv")
    assert res.status_code == 403
    assert str(ai[cid]) not in res.text
    with session_factory() as db:
        assert (
            db.scalar(
                select(func.count())
                .select_from(AuditLog)
                .where(AuditLog.action == "analytics.blind_agreement_exported")
            )
            == 0
        )
    # Iyer can still mark blind: nothing was recorded as seen.
    assert iyer.get(f"/api/v1/calibration/{item_id}").json()["can_mark"] is True

    admin = login("admin@dim.edu")
    blind = admin.get(AGREEMENT).json()["blind"]
    assert blind["withheld"] is False and blind["overall"]["decisions"] == 1
    assert admin.get(AGREEMENT + "/blind.csv").status_code == 200

    assert (
        iyer.post(url, json={"marks": [{"criterion_id": cid, "marks": 2}]}).status_code
        == 200
    )
    blind = iyer.get(AGREEMENT).json()["blind"]
    assert blind["withheld"] is False and blind["overall"]["decisions"] == 2
    assert iyer.get(f"/api/v1/calibration/{item_id}").json()["can_mark"] is False


def test_ai_totals_hidden_while_you_can_mark_blind(login, session_factory) -> None:  # type: ignore[no-untyped-def]
    project = _project(session_factory)
    _teach_strategy(session_factory, IYER)
    rao, iyer = login(RAO), login(IYER)
    item_id = _sample(rao, project.id, 1)["items"][0]["id"]
    sub_id, _, _ = _ai_marks(session_factory, item_id)

    def totals(client: TestClient) -> tuple[dict[str, Any], dict[str, Any]]:
        queue = client.get(
            "/api/v1/review-queue", params={"assignment_id": str(project.id)}
        ).json()
        in_queue = {
            r["submission_id"]: r["ai_total"]
            for group in ("needs_look", "ready", "waiting_on_student")
            for r in queue[group]
        }
        listed = {
            r["submission"]["id"]: r["ai_total"]
            for r in client.get(f"/api/v1/assignments/{project.id}/submissions").json()
            if r["submission"]
        }
        return in_queue, listed

    for got in totals(iyer):
        assert sub_id in got and got[sub_id] is None
        assert any(v is not None for k, v in got.items() if k != sub_id)
    # Opening the review page records the view; then the total shows.
    assert iyer.get(f"/api/v1/submissions/{sub_id}").status_code == 200
    for got in totals(iyer):
        assert got[sub_id] is not None
    # Admins cannot mark blind, so nothing is hidden from them.
    admin_list = login("admin@dim.edu").get(
        f"/api/v1/assignments/{project.id}/submissions"
    )
    assert admin_list.status_code == 200
    assert {
        r["submission"]["id"]: r["ai_total"]
        for r in admin_list.json()
        if r["submission"]
    }[sub_id] is not None
    # Rao sampled the item but has not seen its AI marks either.
    for got in totals(rao):
        assert got[sub_id] is None


def test_concurrent_add_is_a_conflict_not_a_crash(
    login, session_factory, monkeypatch
) -> None:  # type: ignore[no-untyped-def]
    """Two people adding the same submission at once: the loser of the race
    gets 409 and nothing of theirs is saved."""
    from alita.routers import calibration as router

    project = _project(session_factory)
    rao = login(RAO)
    item_id = _sample(rao, project.id, 1)["items"][0]["id"]
    sub_id, _, _ = _ai_marks(session_factory, item_id)
    # Make the request blind to the item already added, as a racing request
    # that read the set before the other one committed would be.
    monkeypatch.setattr(router, "_items", lambda *args, **kwargs: [])
    res = rao.post(
        f"/api/v1/assignments/{project.id}/calibration",
        json={"submission_ids": [sub_id]},
    )
    assert res.status_code == 409, res.text
    monkeypatch.undo()
    with session_factory() as db:
        assert db.scalar(select(func.count()).select_from(CalibrationItem)) == 1
        logged = db.scalar(
            select(func.count())
            .select_from(AuditLog)
            .where(AuditLog.action == "calibration.items_added")
        )
        assert logged == 1
    assert rao.get(f"/api/v1/assignments/{project.id}/calibration").status_code == 200
