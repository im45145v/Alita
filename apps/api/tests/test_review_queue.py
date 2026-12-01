"""Faculty review queue: orders work by measured signals; never grades."""

from typing import Any

from fastapi.testclient import TestClient
from media_fixtures import HAS_AV
from test_cheats import _assignment, _consent, _upload, engine  # noqa: F401
from test_flow import _submit

from alita.demo import samples


def _finish_viva(student: TestClient, sub_id: str, video_first: bool) -> dict[str, Any]:
    interview = student.post(f"/api/v1/submissions/{sub_id}/interview").json()
    _consent(student, interview["id"])
    first = True
    while interview["state"] == "in_progress":
        if first and video_first:
            res = _upload(student, interview)  # transcript lacks the check code
        else:
            res = student.post(
                f"/api/v1/interviews/{interview['id']}/answers",
                json={
                    "content": samples.STRONG_VIVA_ANSWERS[1],
                    "fallback_reason": "camera broke",
                    "question_sequence": interview["open_question"]["sequence"],
                },
            )
        assert res.status_code == 200, res.text
        interview = res.json()
        first = False
    return interview


def test_queue_surfaces_flags_with_the_turn_to_jump_to(login, engine) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    faculty = login("ananya.rao@dim.edu")
    a = _assignment(faculty)
    flagged = login("aarav@dim.edu")
    sub = _submit(flagged, a["id"], samples.STRONG_REPORT)
    interview = _finish_viva(flagged, sub["id"], video_first=HAS_AV)
    waiting = login("diya@dim.edu")
    _submit(waiting, a["id"], samples.GENERIC_REPORT)  # no viva yet

    q = faculty.get(f"/api/v1/review-queue?assignment_id={a['id']}").json()
    row = next(r for r in q["needs_look"] if r["submission_id"] == sub["id"])
    codes = {r["code"]: r for r in row["reasons"]}
    student_seqs = {
        t["sequence"] for t in interview["turns"] if t["speaker"] == "student"
    }
    assert "typed_fallback" in codes
    assert codes["typed_fallback"]["target"] == "viva"
    assert set(codes["typed_fallback"]["turns"]) <= student_seqs
    assert codes["typed_fallback"]["turns"]
    if HAS_AV:
        assert codes["check_code_not_heard"]["turns"] == [min(student_seqs)]
    # Highest severity first; the waiting student isn't in faculty's to-do list.
    ranks = [{"high": 3, "medium": 2, "low": 1}[r["severity"]] for r in row["reasons"]]
    assert ranks == sorted(ranks, reverse=True)
    assert [r["student"] for r in q["waiting_on_student"]] == ["Diya Menon"]
    assert sub["id"] in q["order"]
    # Queue never changes marks: AI total is the same as on the review page.
    review = faculty.get(f"/api/v1/submissions/{sub['id']}").json()
    assert row["ai_total"] == review["evaluation"]["total_recommended"]


def test_queue_is_faculty_and_course_scoped(login, engine) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    faculty = login("ananya.rao@dim.edu")
    a = _assignment(faculty)
    sub = _submit(login("aarav@dim.edu"), a["id"], samples.STRONG_REPORT)

    def ids(client: TestClient) -> set[str]:
        q = client.get("/api/v1/review-queue").json()
        return {
            r["submission_id"]
            for group in ("needs_look", "ready", "waiting_on_student")
            for r in q[group]
        }

    assert sub["id"] in ids(faculty)
    assert sub["id"] not in ids(login("vikram.iyer@dim.edu"))  # other course
    assert sub["id"] not in ids(login("faculty@northfield.edu"))  # other tenant
    assert login("admin@dim.edu").get("/api/v1/review-queue").status_code == 403
    assert login("aarav@dim.edu").get("/api/v1/review-queue").status_code == 403


def test_released_submissions_leave_the_queue(login, engine) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    faculty = login("ananya.rao@dim.edu")
    a = _assignment(faculty, viva_required=False)
    sub = _submit(login("aarav@dim.edu"), a["id"], samples.STRONG_REPORT)
    assert sub["id"] in faculty.get("/api/v1/review-queue").json()["order"]
    res = faculty.post(f"/api/v1/submissions/{sub['id']}/release", json={})
    assert res.status_code == 200, res.text
    assert sub["id"] not in faculty.get("/api/v1/review-queue").json()["order"]
