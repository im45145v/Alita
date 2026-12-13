"""Viva flags for faculty review: counted from stored signals, tenant and
course scoped, ordered "most flagged first" on request, never a grade."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from test_cheats import _assignment
from test_flow import _submit

from alita import audit, services
from alita.ai.provider import get_engine as get_ai
from alita.demo import samples
from alita.media.signals import longest_absence_start
from alita.models import Institution, Interview, InterviewTurn
from alita.viva_review import interview_flags

FACE = {
    "mode": "video",
    "storage_key": "not-a-real-key.webm",
    "flags": ["face_not_visible", "check_code_not_heard"],
    "signals": {"face_checked": True, "face_missing_from_s": 4.5},
}
SEEDED = {"mode": "seeded", "note": "Demo seed: scripted, no recording"}


def _scripted_viva(
    factory: sessionmaker[Session],
    student: TestClient,
    sub_id: str,
    medias: list[dict[str, Any]],
) -> str:
    """Start the viva as the student, then store answers with the given
    media records as the upload path would (no media libraries needed)."""
    started = student.post(f"/api/v1/submissions/{sub_id}/interview")
    assert started.status_code == 200, started.text
    iid = uuid.UUID(started.json()["id"])
    with factory() as db:
        interview = db.get(Interview, iid)
        assert interview is not None
        actor = services.WorkerActor(interview.institution_id, interview.student_id)
        i = 0
        while interview.state == "in_progress":
            media = medias[i] if i < len(medias) else SEEDED
            answer = samples.STRONG_VIVA_ANSWERS[i % len(samples.STRONG_VIVA_ANSWERS)]
            services.answer_interview(
                db, actor, interview, answer, get_ai(), None, media=dict(media)
            )
            db.commit()
            i += 1
    return str(iid)


def _refuse(
    factory: sessionmaker[Session],
    iid: str,
    reason: str,
    question_sequence: int | None,
    institution: str | None = None,
) -> None:
    with factory() as db:
        interview = db.get(Interview, uuid.UUID(iid))
        assert interview is not None
        inst = interview.institution_id
        if institution:
            inst = db.scalar(
                select(Institution.id).where(Institution.slug == institution)
            )
        details: dict[str, Any] = {"reason": reason}
        if question_sequence is not None:
            details["question_sequence"] = question_sequence
        audit.record(
            db,
            institution_id=inst,
            actor_id=None,
            action="interview.recording_rejected",
            target_type="interview",
            target_id=interview.id,
            details=details,
        )
        db.commit()


def _rows(q: dict[str, Any]) -> list[dict[str, Any]]:
    return [r for g in ("needs_look", "ready", "waiting_on_student") for r in q[g]]


def test_viva_flags_are_counted_jumpable_and_sortable(login, session_factory) -> None:  # type: ignore[no-untyped-def]
    faculty = login("ananya.rao@dim.edu")
    a = _assignment(faculty)
    # Aarav: a strong report and a viva of seeded answers, no clip signals.
    calm = _submit(login("aarav@dim.edu"), a["id"], samples.STRONG_REPORT)
    _scripted_viva(session_factory, login("aarav@dim.edu"), calm["id"], [])
    # Diya: two recorded answers with a face missing and the code not heard,
    # plus one replayed clip refused before the second answer.
    diya = login("diya@dim.edu")
    risky = _submit(diya, a["id"], samples.STRONG_REPORT)
    iid = _scripted_viva(session_factory, diya, risky["id"], [FACE, FACE])

    review = faculty.get(f"/api/v1/submissions/{risky['id']}").json()
    turns = review["interview"]["turns"]
    answers = [t["sequence"] for t in turns if t["speaker"] == "student"]
    questions = [t["sequence"] for t in turns if t["speaker"] == "examiner"]
    _refuse(session_factory, iid, "duplicate_recording", questions[1])
    # Ordinary retries are not flags, and another tenant's audit row that
    # names this interview never counts.
    _refuse(session_factory, iid, "too_short", questions[0])
    _refuse(session_factory, iid, "longer_than_window", questions[0], "northfield")

    flags = faculty.get(f"/api/v1/submissions/{risky['id']}").json()["interview"][
        "review_flags"
    ]
    assert [(f["sequence"], f["code"], f["offset_s"]) for f in flags] == [
        (answers[0], "face_not_visible", 4.5),
        (answers[0], "check_code_not_heard", 0.0),
        (answers[1], "refused_replay", None),
        (answers[1], "face_not_visible", 4.5),
        (answers[1], "check_code_not_heard", 0.0),
    ]
    assert flags[2]["label"] == "Replayed recording refused"
    calm_review = faculty.get(f"/api/v1/submissions/{calm['id']}").json()
    assert calm_review["interview"]["review_flags"] == []

    q = faculty.get(f"/api/v1/review-queue?assignment_id={a['id']}").json()
    by_id = {r["submission_id"]: r for r in _rows(q)}
    assert by_id[risky["id"]]["viva_flags"] == 5
    assert by_id[risky["id"]]["viva_flag_summary"][0] == {
        "code": "refused_replay",
        "label": "Replayed recording refused",
        "count": 1,
    }
    assert by_id[calm["id"]]["viva_flags"] == 0

    sorted_q = faculty.get(
        f"/api/v1/review-queue?assignment_id={a['id']}&sort=viva_flags"
    ).json()
    assert sorted_q["sort"] == "viva_flags"
    assert sorted_q["order"][0] == risky["id"]
    counts = [
        {r["submission_id"]: r for r in _rows(sorted_q)}[s]["viva_flags"]
        for s in sorted_q["order"]
    ]
    assert counts == sorted(counts, reverse=True)
    # Same submissions either way; sorting only changes the order.
    assert set(sorted_q["order"]) == set(q["order"])
    assert faculty.get("/api/v1/review-queue?sort=newest").status_code == 422


def test_most_flagged_first_crosses_the_needs_a_look_group(
    login, session_factory
) -> None:  # type: ignore[no-untyped-def]
    faculty = login("ananya.rao@dim.edu")
    a = _assignment(faculty)
    # A generic report raises report-side signals but its viva is clean.
    report_only = _submit(login("aarav@dim.edu"), a["id"], samples.GENERIC_REPORT)
    _scripted_viva(session_factory, login("aarav@dim.edu"), report_only["id"], [])
    diya = login("diya@dim.edu")
    clips = _submit(diya, a["id"], samples.STRONG_REPORT)
    _scripted_viva(session_factory, diya, clips["id"], [FACE])

    default = faculty.get(f"/api/v1/review-queue?assignment_id={a['id']}").json()
    flagged = faculty.get(
        f"/api/v1/review-queue?assignment_id={a['id']}&sort=viva_flags"
    ).json()
    assert flagged["order"].index(clips["id"]) < flagged["order"].index(
        report_only["id"]
    )
    # The default order still puts the stronger overall signals first.
    rows = {r["submission_id"]: r for r in _rows(default)}
    if rows[report_only["id"]]["priority"] > rows[clips["id"]]["priority"]:
        assert default["order"].index(report_only["id"]) < default["order"].index(
            clips["id"]
        )


def test_viva_flags_are_course_and_tenant_scoped(login, session_factory) -> None:  # type: ignore[no-untyped-def]
    faculty = login("ananya.rao@dim.edu")
    a = _assignment(faculty)
    diya = login("diya@dim.edu")
    sub = _submit(diya, a["id"], samples.STRONG_REPORT)
    _scripted_viva(session_factory, diya, sub["id"], [FACE])

    for email in ("vikram.iyer@dim.edu", "faculty@northfield.edu"):
        other = login(email)
        assert sub["id"] not in {
            r["submission_id"] for r in _rows(other.get("/api/v1/review-queue").json())
        }
        assert (
            sub["id"]
            not in other.get("/api/v1/review-queue?sort=viva_flags").json()["order"]
        )
        assert other.get(f"/api/v1/submissions/{sub['id']}").status_code == 404
    assert (
        login("admin@dim.edu").get("/api/v1/review-queue?sort=viva_flags").status_code
        == 403
    )
    assert diya.get("/api/v1/review-queue?sort=viva_flags").status_code == 403
    # Students never see the review flags on their own submission.
    own = diya.get(f"/api/v1/submissions/{sub['id']}").json()
    assert own["interview"]["review_flags"] is None


def test_seeded_demo_vivas_have_no_clip_flags(login) -> None:  # type: ignore[no-untyped-def]
    faculty = login("ananya.rao@dim.edu")
    q = faculty.get("/api/v1/review-queue").json()
    seeded = [r for r in _rows(q) if r["with_viva"]]
    assert seeded
    for row in seeded:
        detail = faculty.get(f"/api/v1/submissions/{row['submission_id']}").json()
        modes = {
            (t["media"] or {}).get("mode")
            for t in detail["interview"]["turns"]
            if t["speaker"] == "student"
        }
        assert modes == {"seeded"}
        assert row["viva_flags"] == len(detail["interview"]["review_flags"])
        assert all(f["offset_s"] is None for f in detail["interview"]["review_flags"])


# --- Pure logic ---------------------------------------------------------------


def _turn(
    seq: int, speaker: str, at: datetime, media: dict[str, Any] | None = None
) -> InterviewTurn:
    meta: dict[str, Any] = {}
    if media is not None:
        meta["media"] = media
    return InterviewTurn(
        sequence=seq, speaker=speaker, content="x", meta=meta, created_at=at
    )


def test_legacy_refusals_are_tied_to_the_question_open_at_the_time() -> None:
    t0 = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
    turns = [
        _turn(1, "examiner", t0),
        _turn(2, "student", t0 + timedelta(minutes=2), {"mode": "typed"}),
        _turn(3, "examiner", t0 + timedelta(minutes=2)),
        _turn(4, "student", t0 + timedelta(minutes=5), SEEDED),
        _turn(5, "examiner", t0 + timedelta(minutes=5)),
    ]
    refusals = [
        ("refused_prerecorded", t0 + timedelta(minutes=3), None),  # old row
        ("refused_replay", t0 + timedelta(minutes=6), None),  # never answered
    ]
    flags = interview_flags(turns, refusals)
    assert [(f["sequence"], f["code"]) for f in flags] == [
        (2, "typed_fallback"),
        (4, "refused_prerecorded"),
        (None, "refused_replay"),
    ]
    # A typed answer has no clip, so no offset even for clip signals.
    assert all(f["offset_s"] is None for f in flags)


def test_content_notes_are_not_counted_as_viva_flags() -> None:
    t0 = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
    turn = _turn(2, "student", t0, {"mode": "video", "storage_key": "k"})
    turn.meta = {**turn.meta, "analysis": {"flags": ["ungrounded"], "thin": True}}
    assert interview_flags([turn]) == []


def test_longest_absence_start_points_at_the_longest_gap() -> None:
    seen = [(0.0, True), (1.0, False), (2.0, True), (3.0, False), (4.0, False)]
    assert longest_absence_start(seen) == 3.0
    assert longest_absence_start([(0.0, True), (1.0, True)]) is None
    assert longest_absence_start([]) is None
