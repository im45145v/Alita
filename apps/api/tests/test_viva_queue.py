"""Video viva with JOB_MODE=queue: the upload returns at once and the
background worker transcribes, checks and writes the answer."""

import dataclasses
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from media_fixtures import make_webm
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from test_flow import _create_assignment, _submit
from test_video_viva import FakeSTT, FakeTTS, _answer, _check, _start

from alita import services, worker
from alita.demo import samples
from alita.media import stt, tts
from alita.models import AuditLog, BackgroundJob, InterviewTurn
from alita.routers import viva_media
from alita.storage import get_store


@pytest.fixture
def queue_mode(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeSTT]:
    monkeypatch.setattr(
        viva_media,
        "settings",
        dataclasses.replace(viva_media.settings, job_mode="queue"),
    )
    engine = FakeSTT()
    stt.set_stt(engine)
    tts.set_tts(FakeTTS())
    yield engine
    stt.set_stt(None)
    tts.set_tts(None)


def _poll(student: TestClient, interview_id: str) -> dict[str, Any]:
    res = student.get(f"/api/v1/interviews/{interview_id}")
    assert res.status_code == 200, res.text
    data: dict[str, Any] = res.json()
    return data


def _drain(factory: sessionmaker[Session], now: datetime | None = None) -> int:
    return worker.run_once(factory, worker_id="test-worker", now=now)


def test_queue_mode_viva_end_to_end(
    login: Any,
    queue_mode: FakeSTT,
    session_factory: sessionmaker[Session],
    worker_factory: sessionmaker[Session],
) -> None:
    faculty, student, ctx = _start(login)
    interview = ctx["interview"]
    iid = interview["id"]
    _check(student, iid)
    queue_mode.queue = list(samples.STRONG_VIVA_ANSWERS * 2)

    first_question = interview["turns"][-1]
    res = _answer(student, interview)
    assert res.status_code == 202, res.text
    queued = res.json()
    # Nothing is written to the turn log yet; the question is on hold.
    assert queued["turns"] == interview["turns"]
    assert queued["open_question"] is None
    processing = queued["media"]["processing"]
    assert processing["question_sequence"] == first_question["sequence"]

    # No second upload or typed answer while the first is processing.
    again = _answer(student, interview)
    assert again.status_code == 409 and "still being processed" in again.text
    typed = student.post(
        f"/api/v1/interviews/{iid}/answers",
        json={"content": "typed instead", "fallback_reason": "camera"},
    )
    assert typed.status_code == 409
    # Only the owning student can poll.
    assert login("kabir@dim.edu").get(f"/api/v1/interviews/{iid}").status_code == 404
    assert faculty.get(f"/api/v1/interviews/{iid}").status_code == 404
    assert _poll(student, iid)["media"]["processing"] is not None

    assert _drain(worker_factory) == 1
    interview = _poll(student, iid)
    assert interview["media"]["processing"] is None
    outcome = interview["media"]["answer_outcome"]
    assert outcome["status"] == "accepted"
    assert outcome["job_id"] == processing["job_id"]
    answer = interview["turns"][-2]
    assert answer["speaker"] == "student"
    assert answer["content"] == samples.STRONG_VIVA_ANSWERS[0]
    assert answer["media"]["mode"] == "video"
    assert answer["media"]["stt_engine"] == "fake-whisper"
    # The next question adapted to the transcript and is open again.
    assert interview["turns"][-1]["speaker"] == "examiner"
    assert interview["open_question"]["sequence"] == interview["turns"][-1]["sequence"]

    while interview["state"] == "in_progress":
        assert _answer(student, interview).status_code == 202
        assert _drain(worker_factory) == 1
        interview = _poll(student, iid)
    assert interview["state"] == "completed"

    review = faculty.get(f"/api/v1/submissions/{ctx['sub']['id']}").json()
    assert review["evaluation"]["with_viva"] is True
    student_turns = [
        t for t in review["interview"]["turns"] if t["speaker"] == "student"
    ]
    assert all(t["meta"]["media"]["processed_by"] == "worker" for t in student_turns)
    assert faculty.get(student_turns[0]["media"]["recording_url"]).status_code == 200
    with session_factory() as db:
        statuses = set(db.scalars(select(BackgroundJob.status)))
        actions = set(db.scalars(select(AuditLog.action)))
    assert statuses == {"done"}
    assert {"interview.answer_queued", "interview.answer_recorded"} <= actions


def test_queue_mode_no_speech_asks_to_record_again(
    login: Any,
    queue_mode: FakeSTT,
    session_factory: sessionmaker[Session],
    worker_factory: sessionmaker[Session],
) -> None:
    faculty, student, ctx = _start(login)
    interview = ctx["interview"]
    iid = interview["id"]
    _check(student, iid)
    queue_mode.queue = ["", ""]

    assert _answer(student, interview).status_code == 202
    _drain(worker_factory)
    polled = _poll(student, iid)
    outcome = polled["media"]["answer_outcome"]
    assert outcome["status"] == "no_speech" and "could not hear" in outcome["message"]
    # The question is open again, no turn was written, and the silent clip
    # was deleted.
    assert polled["turns"] == interview["turns"]
    assert polled["open_question"]["sequence"] == interview["turns"][-1]["sequence"]
    with session_factory() as db:
        job = db.scalars(select(BackgroundJob)).one()
        assert not get_store().path(job.payload["storage_key"]).exists()

    assert _answer(student, interview).status_code == 202
    _drain(worker_factory)
    polled = _poll(student, iid)
    assert polled["media"]["answer_outcome"]["status"] == "accepted"
    assert polled["turns"][-2]["content"].startswith("[No speech detected")


def test_queue_mode_without_any_transcript_offers_typed_answer(
    login: Any,
    queue_mode: FakeSTT,
    session_factory: sessionmaker[Session],
    worker_factory: sessionmaker[Session],
) -> None:
    stt.set_stt(None)
    _, student, ctx = _start(login)
    interview = ctx["interview"]
    iid = interview["id"]
    _check(student, iid)
    assert _answer(student, interview).status_code == 202
    _drain(worker_factory)
    polled = _poll(student, iid)
    assert polled["media"]["answer_outcome"]["status"] == "no_stt"
    assert "typed" in polled["media"]["answer_outcome"]["message"]
    typed = student.post(
        f"/api/v1/interviews/{iid}/answers",
        json={"content": samples.STRONG_VIVA_ANSWERS[0], "fallback_reason": "x"},
    )
    assert typed.status_code == 200
    assert typed.json()["turns"][-2]["media"]["mode"] == "typed"


class CrashingSTT(FakeSTT):
    def transcribe(self, path: Path) -> stt.Transcript:
        raise RuntimeError("model file corrupt")


def test_queue_mode_failure_retries_then_returns_the_question(
    login: Any,
    queue_mode: FakeSTT,
    session_factory: sessionmaker[Session],
    worker_factory: sessionmaker[Session],
) -> None:
    stt.set_stt(CrashingSTT())
    _, student, ctx = _start(login)
    interview = ctx["interview"]
    iid = interview["id"]
    _check(student, iid)
    assert _answer(student, interview).status_code == 202

    _drain(worker_factory)  # attempt 1 fails, job backs off
    assert _poll(student, iid)["media"]["processing"] is not None
    with session_factory() as db:
        job = db.scalars(select(BackgroundJob)).one()
        assert job.status == "queued" and job.attempts == 1
        key = job.payload["storage_key"]
    assert get_store().path(key).exists()  # kept for the retry

    # Later attempts run once their backoff has passed; then it gives up.
    soon = datetime.now(UTC) + timedelta(hours=1)
    _drain(worker_factory, now=soon)
    polled = _poll(student, iid)
    assert polled["media"]["processing"] is None
    outcome = polled["media"]["answer_outcome"]
    assert (
        outcome["status"] == "failed"
        and "Record your answer again" in (outcome["message"])
    )
    assert polled["open_question"] is not None
    assert not get_store().path(key).exists()
    with session_factory() as db:
        job = db.scalars(select(BackgroundJob)).one()
        assert job.status == "failed" and "model file corrupt" in job.last_error
        assert db.scalars(
            select(AuditLog).where(
                AuditLog.action == "interview.answer_processing_failed"
            )
        ).one()
        assert not db.scalars(
            select(InterviewTurn).where(
                InterviewTurn.interview_id == uuid.UUID(job.payload["interview_id"]),
                InterviewTurn.speaker == "student",
            )
        ).all()

    # The student can answer again and the viva carries on.
    stt.set_stt(queue_mode)
    assert _answer(student, interview).status_code == 202
    _drain(worker_factory, now=soon)
    assert _poll(student, iid)["media"]["answer_outcome"]["status"] == "accepted"


def test_device_check_locks_the_interview_it_rewrites(
    login: Any,
    queue_mode: FakeSTT,
    session_factory: sessionmaker[Session],
    worker_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """interviews.media is rewritten whole and the worker changes it at the
    same time, so a device check (shown again after a reload while an answer
    is processing) must hold the row lock, or it could restore a finished
    job's "processing" marker and leave the viva on hold for good."""
    _, student, ctx = _start(login)
    interview = ctx["interview"]
    iid = interview["id"]
    _check(student, iid)
    assert _answer(student, interview).status_code == 202

    locked: list[uuid.UUID] = []
    real_lock = services.lock_interview

    def spy(db: Session, interview_id: uuid.UUID) -> Any:
        locked.append(interview_id)
        return real_lock(db, interview_id)

    monkeypatch.setattr(services, "lock_interview", spy)
    _check(student, iid)  # reload during processing
    assert locked == [uuid.UUID(iid)]
    assert _poll(student, iid)["media"]["processing"] is not None
    assert _drain(worker_factory) == 1
    _check(student, iid)
    polled = _poll(student, iid)
    assert polled["media"]["processing"] is None
    assert polled["media"]["answer_outcome"]["status"] == "accepted"


def test_queue_mode_refuses_a_replay_still_in_the_queue(
    login: Any, queue_mode: FakeSTT, session_factory: sessionmaker[Session]
) -> None:
    faculty = login("ananya.rao@dim.edu")
    assignment = _create_assignment(faculty)
    clip = make_webm(variant=424242)
    interviews = []
    for email in ("aarav@dim.edu", "kabir@dim.edu"):
        student = login(email)
        sub = _submit(student, assignment["id"], samples.STRONG_REPORT)
        interview = student.post(f"/api/v1/submissions/{sub['id']}/interview").json()
        _check(student, interview["id"])
        interviews.append((student, interview))
    (first, first_iv), (classmate, other_iv) = interviews
    assert _answer(first, first_iv, video=clip).status_code == 202
    # A classmate uploads the same bytes before the worker has run.
    replay = _answer(classmate, other_iv, video=clip)
    assert replay.status_code == 422 and "already submitted" in replay.text


def test_inline_mode_is_unchanged_and_queues_nothing(
    login: Any, session_factory: sessionmaker[Session]
) -> None:
    stt.set_stt(FakeSTT())
    try:
        _, student, ctx = _start(login)
        interview = ctx["interview"]
        _check(student, interview["id"])
        res = _answer(student, interview)
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["turns"][-2]["speaker"] == "student"
        assert body["media"]["processing"] is None
        assert body["open_question"] is not None
        with session_factory() as db:
            assert db.scalars(select(BackgroundJob)).all() == []
    finally:
        stt.set_stt(None)
