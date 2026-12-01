from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from alita.demo import samples
from alita.models import AuditLog


def _create_assignment(faculty: TestClient) -> dict[str, Any]:
    course = next(
        c for c in faculty.get("/api/v1/courses").json() if c["code"] == "SM-401"
    )
    created = faculty.post(
        "/api/v1/assignments",
        json={
            "course_id": course["id"],
            "title": "Capstone: Pricing strategy",
            "kind": "capstone",
            "brief": "Recommend a pricing strategy.",
            "template_code": "mba_term_project",
            "viva_question_count": 5,
        },
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["status"] == "draft"
    assert body["draft_rubric"]["total_marks"] == 100
    published = faculty.post(f"/api/v1/assignments/{body['id']}/publish").json()
    assert published["status"] == "published"
    assert published["rubric"]["content_hash"]
    return published


def _submit(student: TestClient, assignment_id: str, text: str) -> dict[str, Any]:
    response = student.post(
        f"/api/v1/assignments/{assignment_id}/submissions",
        files={"files": ("report.md", text.encode(), "text/markdown")},
        data={"note": "Final version"},
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_full_happy_path(
    login,
    session_factory: sessionmaker[Session],  # type: ignore[no-untyped-def]
) -> None:
    faculty = login("ananya.rao@dim.edu")
    student = login("aarav@dim.edu")
    assignment = _create_assignment(faculty)

    # Student sees the published assignment and submits.
    listed = student.get("/api/v1/assignments").json()
    assert any(a["id"] == assignment["id"] for a in listed)
    sub = _submit(student, assignment["id"], samples.STRONG_REPORT)
    assert sub["status"] == "viva_pending"
    # The AI recommendation is staff-only.
    assert "evaluation" not in sub and "profile" not in sub

    # Faculty sees a document-only evaluation with cited evidence.
    review = faculty.get(f"/api/v1/submissions/{sub['id']}").json()
    run = review["evaluation"]
    assert run["with_viva"] is False
    chunk_ids = {c["id"] for c in review["chunks"]}
    doc_evidence = [
        e
        for r in run["recommendations"]
        for e in r["evidence"]
        if e["source"] == "document"
    ]
    assert doc_evidence and all(e["chunk_id"] in chunk_ids for e in doc_evidence)

    # Student completes the adaptive viva.
    interview = student.post(f"/api/v1/submissions/{sub['id']}/interview").json()
    assert interview["turns"][0]["speaker"] == "examiner"
    assert "meta" not in interview["turns"][0]  # analysis hidden from students
    answers = iter(samples.STRONG_VIVA_ANSWERS * 2)
    while interview["state"] == "in_progress":
        interview = student.post(
            f"/api/v1/interviews/{interview['id']}/answers",
            json={"content": next(answers)},
        ).json()
    assert interview["state"] == "completed"

    review = faculty.get(f"/api/v1/submissions/{sub['id']}").json()
    assert review["status"] == "under_review"
    run = review["evaluation"]
    assert run["with_viva"] is True
    assert any(
        e["source"] == "viva" for r in run["recommendations"] for e in r["evidence"]
    )
    assert len(review["history"]) == 2

    # Override needs a reason.
    rec = run["recommendations"][0]
    lower = max(0, rec["recommended_marks"] - 2)
    bad = faculty.post(
        f"/api/v1/submissions/{sub['id']}/decisions",
        json={
            "decisions": [{"criterion_id": rec["criterion_id"], "final_marks": lower}]
        },
    )
    assert bad.status_code == 422
    too_high = faculty.post(
        f"/api/v1/submissions/{sub['id']}/decisions",
        json={
            "decisions": [
                {
                    "criterion_id": rec["criterion_id"],
                    "final_marks": 999,
                    "reason": "x" * 6,
                }
            ]
        },
    )
    assert too_high.status_code == 422
    ok = faculty.post(
        f"/api/v1/submissions/{sub['id']}/decisions",
        json={
            "decisions": [
                {
                    "criterion_id": rec["criterion_id"],
                    "final_marks": lower,
                    "reason": "Objective not quantified",
                }
            ]
        },
    )
    assert ok.status_code == 200

    # Student cannot see a result before release.
    assert student.get(f"/api/v1/submissions/{sub['id']}").json()["result"] is None

    released = faculty.post(
        f"/api/v1/submissions/{sub['id']}/release", json={"feedback": "Well argued."}
    ).json()
    expected = run["total_recommended"] - (rec["recommended_marks"] - lower)
    assert released["result"]["total_marks"] == expected
    assert released["status"] == "released"

    mine = student.get(f"/api/v1/submissions/{sub['id']}").json()
    assert mine["result"]["grade"]
    assert mine["result"]["feedback"] == "Well argued."
    assert "evaluation" not in mine

    # Released results are final; resubmission is refused.
    again = student.post(
        f"/api/v1/assignments/{assignment['id']}/submissions",
        files={"files": ("v2.md", b"# New\n\nText", "text/markdown")},
    )
    assert again.status_code == 409

    with session_factory() as db:
        actions = set(db.scalars(select(AuditLog.action)))
    assert {
        "assignment.created",
        "rubric.published",
        "submission.uploaded",
        "interview.started",
        "interview.completed",
        "evaluation.recommended",
        "evaluation.overridden",
        "result.released",
    } <= actions

    admin = login("admin@dim.edu")
    overview = admin.get("/api/v1/admin/overview").json()
    assert overview["cohort"]["evaluated"] >= 1
    audit = admin.get("/api/v1/admin/audit").json()
    assert audit[0]["action"]


def test_release_requires_viva_unless_confirmed(login) -> None:  # type: ignore[no-untyped-def]
    faculty = login("ananya.rao@dim.edu")
    roster = faculty.get("/api/v1/assignments").json()
    seeded = next(a for a in roster if a["title"].startswith("Term Project"))
    rows = faculty.get(f"/api/v1/assignments/{seeded['id']}/submissions").json()
    rohan = next(r for r in rows if r["student"]["name"] == "Rohan Das")
    sid = rohan["submission"]["id"]
    assert (
        faculty.post(f"/api/v1/submissions/{sid}/release", json={}).status_code == 409
    )
    forced = faculty.post(
        f"/api/v1/submissions/{sid}/release", json={"allow_without_viva": True}
    )
    assert forced.status_code == 200


def test_resubmission_creates_new_version_and_resets_viva(login) -> None:  # type: ignore[no-untyped-def]
    faculty = login("ananya.rao@dim.edu")
    student = login("diya@dim.edu")
    assignment = _create_assignment(faculty)
    first = _submit(student, assignment["id"], samples.GENERIC_REPORT)
    student.post(f"/api/v1/submissions/{first['id']}/interview")
    second = _submit(student, assignment["id"], samples.STRONG_REPORT)
    assert second["current_version"] == 2
    assert second["status"] == "viva_pending"
    assert second["interview"] is None


def test_published_rubric_is_immutable(login) -> None:  # type: ignore[no-untyped-def]
    faculty = login("ananya.rao@dim.edu")
    assignment = _create_assignment(faculty)
    v1 = assignment["rubric"]
    updated = faculty.put(
        f"/api/v1/assignments/{assignment['id']}/rubric",
        json={"criteria": [{"name": "Overall quality", "max_marks": 50}]},
    ).json()
    assert updated["rubric"]["version"] == v1["version"]
    assert updated["rubric"]["content_hash"] == v1["content_hash"]
    assert updated["draft_rubric"]["version"] == v1["version"] + 1


def test_rejects_unsupported_and_spoofed_files(login) -> None:  # type: ignore[no-untyped-def]
    faculty = login("ananya.rao@dim.edu")
    student = login("kabir@dim.edu")
    assignment = _create_assignment(faculty)
    exe = student.post(
        f"/api/v1/assignments/{assignment['id']}/submissions",
        files={"files": ("malware.exe", b"MZ...", "application/octet-stream")},
    )
    assert exe.status_code == 422
    fake_pdf = student.post(
        f"/api/v1/assignments/{assignment['id']}/submissions",
        files={"files": ("report.pdf", b"not a pdf", "application/pdf")},
    )
    assert fake_pdf.status_code == 422
