"""Per-student viva accommodations: set by course staff, enforced on the
server, shown to faculty as an accommodation rather than a signal."""

# The `engine` fixture is imported from test_cheats and requested by name.
# ruff: noqa: F811

import uuid
from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from test_cheats import _consent, _upload, _viva, engine  # noqa: F401

from alita import services
from alita.demo import samples
from alita.media.probe import Probe
from alita.models import AuditLog, OrgUnit, UnitMembership, User, VivaAccommodation
from alita.routers import viva_media


def _course_id(faculty: TestClient, code: str = "SM-401") -> str:
    return str(
        next(c for c in faculty.get("/api/v1/courses").json() if c["code"] == code)[
            "id"
        ]
    )


def _user_id(factory: sessionmaker[Session], email: str) -> str:
    with factory() as db:
        user = db.scalar(select(User).where(User.email == email))
        assert user is not None
        return str(user.id)


def _set(
    client: TestClient, course: str, student: str, **body: Any
) -> Any:  # the response
    return client.put(f"/api/v1/courses/{course}/accommodations/{student}", json=body)


@pytest.fixture
def slow_clock(monkeypatch: pytest.MonkeyPatch) -> Any:
    """Probe reports a chosen duration; the question opened long enough ago
    that the question-window check (duration <= time since shown) passes."""
    state: dict[str, float] = {"duration": 5.0, "since_question": 400.0}

    def fake_probe(path: Any) -> Probe:
        return Probe(verified=True, container="matroska", duration_s=state["duration"])

    real_now = services.now
    monkeypatch.setattr(viva_media, "probe", fake_probe)
    monkeypatch.setattr(
        services,
        "now",
        lambda: real_now() + timedelta(seconds=state["since_question"]),
    )
    return state


def test_staff_set_it_and_the_student_sees_only_what_applies(
    login, session_factory
) -> None:  # type: ignore[no-untyped-def]
    ctx = _viva(login)
    faculty, student = ctx["faculty"], ctx["student"]
    course = _course_id(faculty)
    aarav = _user_id(session_factory, "aarav@dim.edu")
    note = "Documented processing need, letter on file"
    res = _set(faculty, course, aarav, time_multiplier=1.5, note=note)
    assert res.status_code == 200, res.text
    assert res.json()["accommodation"]["max_answer_seconds"] == 270

    listed = faculty.get(f"/api/v1/courses/{course}/accommodations").json()
    row = next(r for r in listed["students"] if r["student"]["id"] == aarav)
    assert row["accommodation"]["note"] == note
    assert row["accommodation"]["time_multiplier"] == 1.5

    # The student sees what applies to them, before the viva, never the note.
    mine = student.get(f"/api/v1/submissions/{ctx['sub']['id']}").json()
    assert mine["accommodation"] == {
        "time_multiplier": 1.5,
        "typed_allowed": False,
        "max_answer_seconds": 270,
        "active": True,
    }
    interview = student.post(f"/api/v1/submissions/{ctx['sub']['id']}/interview").json()
    assert interview["accommodation"]["max_answer_seconds"] == 270
    assert note not in str(mine) and note not in str(interview)

    # Audited, without the note's text.
    with session_factory() as db:
        events = list(
            db.scalars(select(AuditLog).where(AuditLog.action == "accommodation.set"))
        )
    assert len(events) == 1
    assert events[0].details["after"]["time_multiplier"] == 1.5
    assert events[0].details["note_changed"] is True
    assert note not in str(events[0].details)

    removed = faculty.delete(f"/api/v1/courses/{course}/accommodations/{aarav}")
    assert removed.status_code == 200
    mine = student.get(f"/api/v1/submissions/{ctx['sub']['id']}").json()
    assert mine["accommodation"]["active"] is False
    with session_factory() as db:
        assert db.scalar(
            select(AuditLog.id).where(AuditLog.action == "accommodation.removed")
        )


def test_extended_answer_cap_is_enforced_on_the_server(
    login,
    session_factory,
    engine,
    slow_clock,
) -> None:  # type: ignore[no-untyped-def]
    ctx = _viva(login)
    faculty, student = ctx["faculty"], ctx["student"]
    _consent(student, ctx["i"]["id"])
    engine.code = ctx["i"]["open_question"]["check_code"]
    slow_clock["duration"] = 200.0  # over the 180 s default cap

    refused = _upload(student, ctx["i"])
    assert refused.status_code == 422
    assert "limited to 180 seconds" in refused.json()["detail"]

    course = _course_id(faculty)
    aarav = _user_id(session_factory, "aarav@dim.edu")
    assert _set(faculty, course, aarav, time_multiplier=1.5).status_code == 200
    accepted = _upload(student, ctx["i"])
    assert accepted.status_code == 200, accepted.text

    review = faculty.get(f"/api/v1/submissions/{ctx['sub']['id']}").json()
    answer = [t for t in review["interview"]["turns"] if t["speaker"] == "student"][-1]
    assert answer["meta"]["media"]["accommodation"]["time_multiplier"] == 1.5
    assert answer["meta"]["media"]["accommodation"]["max_answer_seconds"] == 270

    # Still a cap: 2x of 180 s is the most staff can give.
    slow_clock["duration"] = 300.0
    over = _upload(student, accepted.json())
    assert over.status_code == 422
    assert "limited to 270 seconds" in over.json()["detail"]
    assert _set(faculty, course, aarav, time_multiplier=3).status_code == 422


def test_extra_time_does_not_stretch_the_long_gap_signal(
    login,
    session_factory,
    engine,
    slow_clock,
) -> None:  # type: ignore[no-untyped-def]
    ctx = _viva(login)
    faculty, student = ctx["faculty"], ctx["student"]
    _consent(student, ctx["i"]["id"])
    engine.code = ctx["i"]["open_question"]["check_code"]
    slow_clock["since_question"] = 12 * 60.0  # over the 10 minute threshold

    first = _upload(student, ctx["i"])
    assert first.status_code == 200, first.text
    course = _course_id(faculty)
    aarav = _user_id(session_factory, "aarav@dim.edu")
    assert _set(faculty, course, aarav, time_multiplier=2).status_code == 200
    second = _upload(student, first.json())
    assert second.status_code == 200, second.text

    # Extra time lengthens the answer, not the gap before it: a 12 minute
    # gap is a long gap with or without an accommodation.
    review = faculty.get(f"/api/v1/submissions/{ctx['sub']['id']}").json()
    answers = [t for t in review["interview"]["turns"] if t["speaker"] == "student"]
    assert "long_delay_before_answer" in answers[0]["meta"]["media"]["flags"]
    assert answers[1]["meta"]["media"]["accommodation"]["time_multiplier"] == 2
    assert "long_delay_before_answer" in answers[1]["meta"]["media"]["flags"]


def test_typed_answers_by_accommodation_keep_the_long_gap_signal(
    login,
    session_factory,
    slow_clock,
) -> None:  # type: ignore[no-untyped-def]
    ctx = _viva(login, viva_mode="video_only")
    faculty, student = ctx["faculty"], ctx["student"]
    course = _course_id(faculty)
    aarav = _user_id(session_factory, "aarav@dim.edu")
    assert (
        _set(faculty, course, aarav, typed_allowed=True, time_multiplier=2).status_code
        == 200
    )
    interview = ctx["i"]

    def typed(seconds_since_question: float) -> Any:
        slow_clock["since_question"] = seconds_since_question
        res = student.post(
            f"/api/v1/interviews/{interview['id']}/answers",
            json={
                "content": samples.STRONG_VIVA_ANSWERS[1],
                "question_sequence": interview["open_question"]["sequence"],
            },
        )
        assert res.status_code == 200, res.text
        return res.json()

    # 2x of 180 s is 6 minutes of answer time; the gap before answering is
    # what is left, against the usual 10 minutes.
    interview = typed(15 * 60.0)  # a 9 minute gap
    interview = typed(17 * 60.0)  # an 11 minute gap

    review = faculty.get(f"/api/v1/submissions/{ctx['sub']['id']}").json()
    answers = [t for t in review["interview"]["turns"] if t["speaker"] == "student"]
    first, second = (a["meta"] for a in answers[:2])
    assert first["media"]["mode"] == "typed"
    assert first["media"]["answer_delay_s"] == pytest.approx(9 * 60.0, abs=5)
    assert "long_delay_before_answer" not in first["analysis"]["flags"]
    assert second["media"]["answer_delay_s"] == pytest.approx(11 * 60.0, abs=5)
    assert "long_delay_before_answer" in second["analysis"]["flags"]
    assert "typed_fallback" not in second["analysis"]["flags"]
    codes = {f["code"] for f in review["interview"]["review_flags"]}
    assert "long_delay_before_answer" in codes
    assert "typed_fallback" not in codes


def test_typed_answers_by_accommodation_are_not_an_integrity_signal(
    login,
    session_factory,
    engine,
) -> None:  # type: ignore[no-untyped-def]
    ctx = _viva(login, viva_mode="video_only")
    faculty, student = ctx["faculty"], ctx["student"]
    iid = ctx["i"]["id"]
    refused = student.post(
        f"/api/v1/interviews/{iid}/answers", json={"content": "typed answer"}
    )
    assert refused.status_code == 409

    course = _course_id(faculty)
    aarav = _user_id(session_factory, "aarav@dim.edu")
    assert _set(faculty, course, aarav, typed_allowed=True).status_code == 200
    interview = student.post(f"/api/v1/submissions/{ctx['sub']['id']}/interview").json()
    assert interview["accommodation"]["typed_allowed"] is True
    while interview["state"] == "in_progress":
        # No reason given: the accommodation is the reason.
        res = student.post(
            f"/api/v1/interviews/{iid}/answers",
            json={
                "content": samples.STRONG_VIVA_ANSWERS[1],
                "question_sequence": interview["open_question"]["sequence"],
            },
        )
        assert res.status_code == 200, res.text
        interview = res.json()

    review = faculty.get(f"/api/v1/submissions/{ctx['sub']['id']}").json()
    answers = [t for t in review["interview"]["turns"] if t["speaker"] == "student"]
    for answer in answers:
        assert answer["meta"]["media"]["mode"] == "typed"
        assert answer["meta"]["media"]["accommodation"]["typed_allowed"] is True
        assert "typed_fallback" not in answer["meta"]["analysis"]["flags"]
    codes = {f["code"] for f in review["interview"]["review_flags"]}
    assert "typed_fallback" not in codes
    integrity = review["evaluation"]["integrity"]
    assert "typed_fallback" not in {f["code"] for f in integrity["flags"]}
    assert [n["code"] for n in integrity["notes"]] == ["accommodation_applied"]
    assert "typed answers allowed" in integrity["notes"][0]["message"]
    queue = faculty.get("/api/v1/review-queue").json()
    items = [*queue["needs_look"], *queue["ready"]]
    mine = [r for r in items if r["submission_id"] == ctx["sub"]["id"]]
    assert mine
    assert "typed_fallback" not in {r["code"] for r in mine[0]["reasons"]}


def test_only_staff_of_that_course_and_institution_can_read_or_set(
    login, session_factory
) -> None:  # type: ignore[no-untyped-def]
    rao = login("ananya.rao@dim.edu")
    course = _course_id(rao)
    aarav = _user_id(session_factory, "aarav@dim.edu")
    assert (
        _set(rao, course, aarav, time_multiplier=2, note="private").status_code == 200
    )
    url = f"/api/v1/courses/{course}/accommodations"

    # Another institution's faculty: not found, cannot set, cannot remove.
    outsider = login("faculty@northfield.edu")
    assert outsider.get(url).status_code == 404
    assert _set(outsider, course, aarav, typed_allowed=True).status_code == 404
    assert outsider.delete(f"{url}/{aarav}").status_code == 404
    # ... nor attach a DIM student to their own course.
    nbs_course = _course_id(outsider, "ST-501")
    assert _set(outsider, nbs_course, aarav, typed_allowed=True).status_code == 404

    # Faculty of the same institution who do not teach the course.
    iyer = login("vikram.iyer@dim.edu")
    assert iyer.get(url).status_code == 404
    assert _set(iyer, course, aarav, typed_allowed=True).status_code == 404

    # Students never read or set them, their own included.
    student = login("aarav@dim.edu")
    assert student.get(url).status_code == 403
    assert _set(student, course, aarav, time_multiplier=2).status_code == 403

    # A person who is not a student in the course.
    rao_id = _user_id(session_factory, "ananya.rao@dim.edu")
    nbs_student = _user_id(session_factory, "student@northfield.edu")
    assert _set(rao, course, rao_id, time_multiplier=2).status_code == 404
    assert _set(rao, course, nbs_student, time_multiplier=2).status_code == 404

    # The institution admin can read and set them for any course.
    admin = login("admin@dim.edu")
    listed = admin.get(url).json()
    row = next(r for r in listed["students"] if r["student"]["id"] == aarav)
    assert row["accommodation"]["note"] == "private"
    assert _set(admin, course, aarav, typed_allowed=True).status_code == 200

    # Nothing the outsider tried changed anything.
    row = next(
        r for r in rao.get(url).json()["students"] if r["student"]["id"] == aarav
    )
    assert row["accommodation"]["time_multiplier"] == 1.0  # admin's save
    assert row["accommodation"]["typed_allowed"] is True
    with session_factory() as db:
        actions = list(
            db.scalars(
                select(AuditLog.actor_id).where(AuditLog.action == "accommodation.set")
            )
        )
    assert len(actions) == 2


def test_staff_enrolled_as_a_student_cannot_set_their_own(
    login, session_factory
) -> None:  # type: ignore[no-untyped-def]
    rao = login("ananya.rao@dim.edu")
    course = _course_id(rao)
    rao_id = _user_id(session_factory, "ananya.rao@dim.edu")
    with session_factory() as db:
        unit = db.get(OrgUnit, uuid.UUID(course))
        assert unit is not None
        db.add(
            UnitMembership(
                institution_id=unit.institution_id,
                unit_id=unit.id,
                user_id=uuid.UUID(rao_id),
                role="student",
            )
        )
        db.commit()
    url = f"/api/v1/courses/{course}/accommodations"

    refused = _set(rao, course, rao_id, time_multiplier=2, typed_allowed=True)
    assert refused.status_code == 403
    assert "your own accommodations" in refused.json()["detail"]
    row = next(
        r for r in rao.get(url).json()["students"] if r["student"]["id"] == rao_id
    )
    assert row["is_self"] is True
    assert row["accommodation"] is None
    aarav = _user_id(session_factory, "aarav@dim.edu")
    other = next(
        r for r in rao.get(url).json()["students"] if r["student"]["id"] == aarav
    )
    assert other["is_self"] is False

    # Another member of staff can set it; the person still cannot remove it.
    admin = login("admin@dim.edu")
    assert _set(admin, course, rao_id, time_multiplier=1.5).status_code == 200
    assert rao.delete(f"{url}/{rao_id}").status_code == 403
    with session_factory() as db:
        acc = db.scalar(
            select(VivaAccommodation).where(
                VivaAccommodation.student_id == uuid.UUID(rao_id)
            )
        )
        assert acc is not None and acc.time_multiplier == 1.5
        actors = list(
            db.scalars(
                select(AuditLog.actor_id).where(AuditLog.action == "accommodation.set")
            )
        )
    assert actors == [uuid.UUID(_user_id(session_factory, "admin@dim.edu"))]
