import hashlib
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from media_fixtures import HAS_AV, HAS_CV, make_webm
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from test_flow import _create_assignment, _submit

from alita.demo import samples
from alita.media import stt, tts
from alita.media.signals import analyse_recording, media_flags
from alita.models import AuditLog


class FakeSTT:
    name = "fake-whisper"
    model = "test"

    def __init__(self) -> None:
        self.queue: list[str] = []

    def transcribe(self, path: Path) -> stt.Transcript:
        assert path.exists()
        text = self.queue.pop(0) if self.queue else samples.STRONG_VIVA_ANSWERS[0]
        segs = [{"start": 0.0, "end": 1.0, "text": text}] if text else []
        return stt.Transcript(text, self.name, self.model, "en", 1.0, segs)


class FakeTTS:
    name = "fake-piper"
    voice = "test"

    def synthesize(self, text: str) -> bytes:
        return b"RIFF" + text.encode()[:16]


@pytest.fixture
def fake_stt() -> Iterator[FakeSTT]:
    engine = FakeSTT()
    stt.set_stt(engine)
    tts.set_tts(FakeTTS())
    yield engine
    stt.set_stt(None)
    tts.set_tts(None)


VIDEO = make_webm()
_variant = iter(range(1, 10_000))


def _start(login: Any) -> tuple[TestClient, TestClient, dict[str, Any]]:
    faculty = login("ananya.rao@dim.edu")
    student = login("aarav@dim.edu")
    assignment = _create_assignment(faculty)
    sub = _submit(student, assignment["id"], samples.STRONG_REPORT)
    interview = student.post(f"/api/v1/submissions/{sub['id']}/interview").json()
    return faculty, student, {"sub": sub, "interview": interview}


def _notice_id(student: TestClient, interview_id: str) -> str:
    """The recording notice the page shows, which consent must name."""
    got = student.get(f"/api/v1/interviews/{interview_id}")
    assert got.status_code == 200, got.text
    return str(got.json()["recording_notice"]["id"])


def _check(student: TestClient, interview_id: str, consent: bool = True) -> Any:
    return student.post(
        f"/api/v1/interviews/{interview_id}/device-check",
        json={
            "camera": True,
            "microphone": True,
            "mic_level_ok": True,
            "consent": consent,
            "notice_id": _notice_id(student, interview_id),
        },
    )


def _answer(
    student: TestClient,
    interview: dict[str, Any],
    video: bytes | None = None,
    **form: str,
) -> Any:
    open_q = interview["turns"][-1]["sequence"]
    blob = video if video is not None else make_webm(variant=next(_variant))
    return student.post(
        f"/api/v1/interviews/{interview['id']}/video-answers",
        files={"video": ("answer.webm", blob, "video/webm")},
        data={"question_sequence": str(open_q), "duration_ms": "2000", **form},
    )


def test_capabilities_are_labelled_and_local(login, fake_stt) -> None:  # type: ignore[no-untyped-def]
    caps = login("aarav@dim.edu").get("/api/v1/media/capabilities").json()
    assert caps["remote_ai"] is False
    assert caps["stt"]["engine"] == "fake-whisper"
    assert "locally" in caps["stt"]["label"]
    assert caps["tts"]["available"] is True


def test_video_viva_end_to_end(
    login, fake_stt, session_factory: sessionmaker[Session]
) -> None:  # type: ignore[no-untyped-def]
    faculty, student, ctx = _start(login)
    interview = ctx["interview"]
    iid = interview["id"]

    # Recording requires the device check + consent first.
    assert _answer(student, interview).status_code == 409
    assert _check(student, iid, consent=False).status_code == 422
    checked = _check(student, iid)
    assert checked.status_code == 200
    assert checked.json()["media"]["consented_at"]

    # Stale question sequence is rejected (no double submit / skipping).
    bad = student.post(
        f"/api/v1/interviews/{iid}/video-answers",
        files={"video": ("a.webm", VIDEO, "video/webm")},
        data={"question_sequence": "99"},
    )
    assert bad.status_code == 409
    # Non-video uploads are rejected.
    wrong = student.post(
        f"/api/v1/interviews/{iid}/video-answers",
        files={"video": ("a.txt", b"x" * 2000, "text/plain")},
        data={"question_sequence": str(interview["turns"][-1]["sequence"])},
    )
    assert wrong.status_code == 415

    # Examiner voice comes from the local TTS engine.
    speech = student.get(f"/api/v1/interviews/{iid}/turns/1/speech")
    assert speech.status_code == 200 and speech.content.startswith(b"RIFF")

    fake_stt.queue = list(samples.STRONG_VIVA_ANSWERS * 2)
    while interview["state"] == "in_progress":
        res = _answer(student, interview)
        assert res.status_code == 200, res.text
        interview = res.json()
    student_turns = [t for t in interview["turns"] if t["speaker"] == "student"]
    assert student_turns and all(t["media"]["mode"] == "video" for t in student_turns)
    assert student_turns[0]["content"] == samples.STRONG_VIVA_ANSWERS[0]
    assert student_turns[0]["media"]["stt_engine"] == "fake-whisper"
    url = student_turns[0]["media"]["recording_url"]

    # Owner can replay; classmates, admins and other tenants cannot.
    own = student.get(url)
    assert own.status_code == 200 and own.headers["content-type"] == "video/webm"
    assert login("kabir@dim.edu").get(url).status_code == 404
    assert login("admin@dim.edu").get(url).status_code == 404
    assert login("faculty@northfield.edu").get(url).status_code == 404

    # Faculty plays it back next to transcript + analysis; viewing is audited.
    played = faculty.get(url)
    assert played.status_code == 200 and played.content == own.content
    review = faculty.get(f"/api/v1/submissions/{ctx['sub']['id']}").json()
    turn = next(t for t in review["interview"]["turns"] if t["speaker"] == "student")
    assert "storage_key" not in turn["meta"]["media"]
    assert turn["meta"]["media"]["stt"]["segments"]
    stored = turn["meta"]["media"]
    assert len(stored["upload_sha256"]) == 64
    first_url = turn["media"]["recording_url"]
    assert (
        stored["sha256"] == hashlib.sha256(faculty.get(first_url).content).hexdigest()
    )
    assert review["interview"]["media"]["last_device_check"]["camera"] is True
    assert review["interview"]["summary"]["video_answers"] == len(student_turns)
    assert review["evaluation"]["with_viva"] is True
    with session_factory() as db:
        actions = set(db.scalars(select(AuditLog.action)))
    assert {
        "interview.device_check",
        "interview.answer_recorded",
        "recording.viewed",
    } <= actions


def test_no_speech_gets_one_retry_then_is_flagged(login, fake_stt) -> None:  # type: ignore[no-untyped-def]
    faculty, student, ctx = _start(login)
    interview = ctx["interview"]
    _check(student, interview["id"])
    fake_stt.queue = ["", ""]
    first = _answer(student, interview)
    assert first.status_code == 422 and "could not hear" in first.json()["detail"]
    second = _answer(student, interview)
    assert second.status_code == 200
    answer = [t for t in second.json()["turns"] if t["speaker"] == "student"][-1]
    assert answer["content"].startswith("[No speech detected")
    review = faculty.get(f"/api/v1/submissions/{ctx['sub']['id']}").json()
    turn = next(t for t in review["interview"]["turns"] if t["speaker"] == "student")
    assert "no_speech_detected" in turn["meta"]["analysis"]["flags"]


def test_without_server_stt_browser_or_typed_fallback(login) -> None:  # type: ignore[no-untyped-def]
    stt.set_stt(None)
    faculty, student, ctx = _start(login)
    interview = ctx["interview"]
    _check(student, interview["id"])
    refused = _answer(student, interview)
    assert refused.status_code == 422 and "typed" in refused.json()["detail"]
    ok = _answer(
        student,
        interview,
        client_transcript=samples.STRONG_VIVA_ANSWERS[0],
        client_stt="web-speech-on-device",
    )
    assert ok.status_code == 200
    interview = ok.json()
    assert interview["turns"][-2]["media"]["stt_engine"] == "web-speech-on-device"

    typed = student.post(
        f"/api/v1/interviews/{interview['id']}/answers",
        json={"content": samples.STRONG_VIVA_ANSWERS[1], "fallback_reason": "camera"},
    ).json()
    assert typed["turns"][-2]["media"]["mode"] == "typed"
    review = faculty.get(f"/api/v1/submissions/{ctx['sub']['id']}").json()
    flags = [
        f
        for t in review["interview"]["turns"]
        for f in (t.get("meta") or {}).get("analysis", {}).get("flags", [])
    ]
    assert "typed_fallback" in flags


@pytest.mark.skipif(not HAS_AV, reason="PyAV not installed")
def test_signals_measure_speech_and_silence(tmp_path: Path) -> None:
    speech = tmp_path / "speech.webm"
    speech.write_bytes(make_webm(seconds=3))
    silent = tmp_path / "silent.webm"
    silent.write_bytes(make_webm(seconds=3, tone=False))
    s1 = analyse_recording(speech)
    s2 = analyse_recording(silent)
    assert s1["has_audio"] and s1["has_video"]
    assert s1["speech_seconds"] >= 1.0
    assert s2["speech_seconds"] < 0.5
    # Where the quiet stretch is, for the reviewer's jump to the moment.
    assert s2["silence_from_s"] == 0.0 and s2["silence_to_s"] >= 2.0
    assert s1["silence_from_s"] is None and s1["silence_to_s"] is None
    assert "no_speech_detected" in media_flags(s2, words=0)
    assert "no_speech_detected" not in media_flags(s1, words=20)
    # Without a transcript, audio energy decides.
    assert "no_speech_detected" not in media_flags(s1, 0, transcribed=False)
    assert "no_speech_detected" in media_flags(s2, 0, transcribed=False)


@pytest.mark.skipif(not HAS_CV, reason="OpenCV not installed")
def test_face_presence_check(tmp_path: Path) -> None:
    face = tmp_path / "face.webm"
    face.write_bytes(make_webm(face=True))
    blank = tmp_path / "blank.webm"
    blank.write_bytes(make_webm(face=False))
    f1 = analyse_recording(face)
    f2 = analyse_recording(blank)
    assert f1["face_checked"] and f1["face_visible_ratio"] >= 0.5
    assert f2["face_checked"] and f2["face_visible_ratio"] == 0.0
    assert "face_not_visible" in media_flags(f2, words=20)
    assert "face_not_visible" not in media_flags(f1, words=20)
