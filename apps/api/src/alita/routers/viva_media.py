"""Video viva endpoints: capabilities, device check, recorded answers,
examiner voice and institution-scoped recording playback."""

import hashlib
import re
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile, status
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import IntegrityError

from alita import audit, serializers, services
from alita.ai.provider import get_engine as get_ai
from alita.config import settings
from alita.deps import CurrentPrincipal, DbSession, Principal, not_found
from alita.media import stt as stt_mod
from alita.media import tts as tts_mod
from alita.media.probe import ProbeError, probe
from alita.media.remux import remux_webm
from alita.media.signals import analyse_recording, media_flags
from alita.models import Assignment, Interview, InterviewTurn, Submission
from alita.permissions import Perm
from alita.storage import get_store
from alita.viva_checks import (
    CLOCK_TOLERANCE_SECONDS,
    LONG_DELAY_SECONDS,
    aware,
    code_heard,
    strip_code,
)

router = APIRouter(prefix="/api/v1", tags=["video-viva"])

ALLOWED_TYPES = {"video/webm", "video/mp4", "video/x-matroska", "video/quicktime"}
SUFFIX = {"video/mp4": ".mp4", "video/quicktime": ".mov"}
NO_SPEECH_RETRIES = 1
BROWSER_ON_DEVICE = "web-speech-on-device"


def _rid(request: Request) -> str | None:
    return getattr(request.state, "request_id", None)


def _own_interview(
    db: DbSession, principal: Principal, interview_id: uuid.UUID, lock: bool = False
) -> Interview:
    interview = (
        services.lock_interview(db, interview_id)
        if lock
        else db.get(Interview, interview_id)
    )
    if (
        interview is None
        or interview.institution_id != principal.institution_id
        or interview.student_id != principal.user_id
        or not principal.can(Perm.INTERVIEW_TAKE_OWN)
    ):
        raise not_found()
    return interview


def _viewable_interview(
    db: DbSession, principal: Principal, interview_id: uuid.UUID
) -> tuple[Interview, str]:
    """Owner student or course faculty only. Admins see analytics, not faces."""
    interview = db.get(Interview, interview_id)
    if interview is None or interview.institution_id != principal.institution_id:
        raise not_found()
    _, _, viewer = services.load_submission(db, principal, interview.submission_id)
    if viewer == "student" and interview.student_id != principal.user_id:
        raise not_found()
    if viewer == "admin":
        raise not_found()
    return interview, viewer


def _turn(db: DbSession, interview: Interview, sequence: int) -> InterviewTurn:
    for t in services.interview_turns(db, interview.id):
        if t.sequence == sequence:
            return t
    raise not_found()


def _reject(
    db: DbSession,
    principal: Principal,
    interview: Interview,
    request: Request,
    code: int,
    reason: str,
    message: str,
) -> HTTPException:
    audit.record(
        db,
        institution_id=principal.institution_id,
        actor_id=principal.user_id,
        action="interview.recording_rejected",
        target_type="interview",
        target_id=interview.id,
        request_id=_rid(request),
        details={"reason": reason},
    )
    db.commit()
    return HTTPException(code, message)


def viva_mode(db: DbSession, interview: Interview) -> str:
    submission = db.get(Submission, interview.submission_id)
    assignment = db.get(Assignment, submission.assignment_id) if submission else None
    return str(
        ((assignment.settings or {}) if assignment else {}).get(
            "viva_mode", "video_or_typed"
        )
    )


@router.get("/media/capabilities")
def capabilities(principal: CurrentPrincipal) -> dict[str, Any]:
    return {
        "stt": stt_mod.describe(),
        "tts": tts_mod.describe(),
        "max_answer_seconds": settings.max_answer_seconds,
        "max_video_mb": settings.max_video_mb,
        "remote_ai": False,
    }


class DeviceCheck(BaseModel):
    model_config = ConfigDict(extra="forbid")
    camera: bool
    microphone: bool
    mic_level_ok: bool = False
    consent: bool
    camera_label: str | None = Field(default=None, max_length=200)
    microphone_label: str | None = Field(default=None, max_length=200)
    resolution: str | None = Field(default=None, max_length=40)
    user_agent: str | None = Field(default=None, max_length=300)


@router.post("/interviews/{interview_id}/device-check")
def device_check(
    interview_id: uuid.UUID,
    body: DeviceCheck,
    request: Request,
    principal: CurrentPrincipal,
    db: DbSession,
) -> dict[str, Any]:
    interview = _own_interview(db, principal, interview_id)
    if not body.consent:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Consent to recording is required for the video viva",
        )
    services.record_device_check(
        db, principal, interview, body.model_dump(), _rid(request)
    )
    db.commit()
    return serializers.interview(db, interview, include_analysis=False)


@router.post("/interviews/{interview_id}/video-answers")
async def video_answer(
    interview_id: uuid.UUID,
    request: Request,
    principal: CurrentPrincipal,
    db: DbSession,
    video: Annotated[UploadFile, File()],
    question_sequence: Annotated[int, Form()],
    duration_ms: Annotated[int, Form(ge=0)] = 0,
    client_transcript: Annotated[str, Form(max_length=8000)] = "",
    client_stt: Annotated[str, Form(max_length=60)] = "",
) -> dict[str, Any]:
    interview = _own_interview(db, principal, interview_id, lock=True)
    question = services.open_question(db, interview)
    if question is None or question.sequence != question_sequence:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "This question is no longer open; reload the viva"
        )
    if not (interview.media or {}).get("consented_at"):
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Complete the camera and microphone check first"
        )
    content_type = (video.content_type or "").split(";")[0].strip().lower()
    if content_type not in ALLOWED_TYPES:
        raise HTTPException(
            status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "Upload a video recording"
        )
    limit = settings.max_video_mb * 1024 * 1024
    data = await video.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(
            status.HTTP_413_CONTENT_TOO_LARGE,
            f"Recording exceeds {settings.max_video_mb} MB",
        )
    if len(data) < 1024:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Recording is empty; try again"
        )

    upload_sha = hashlib.sha256(data).hexdigest()
    if services.recording_seen_before(db, interview, upload_sha):
        raise _reject(
            db,
            principal,
            interview,
            request,
            422,
            "duplicate_recording",
            "This exact recording was already submitted. Record a new answer.",
        )
    store = get_store()
    key = store.put(interview.institution_id, data, SUFFIX.get(content_type, ".webm"))
    path = store.path(key)

    # Never trust the browser: probe the actual bytes.
    try:
        probed = await run_in_threadpool(probe, path)
    except ProbeError as exc:
        store.delete(key)
        raise _reject(
            db, principal, interview, request, 415, "probe_failed", str(exc)
        ) from exc
    duration = probed.duration_s
    opened_at = aware(question.created_at)
    elapsed = (services.now() - opened_at).total_seconds()
    if duration is not None:
        if duration < 1.0:
            store.delete(key)
            raise _reject(
                db,
                principal,
                interview,
                request,
                422,
                "too_short",
                "Recording is shorter than one second; record your answer again.",
            )
        if duration > settings.max_answer_seconds + 5:
            store.delete(key)
            raise _reject(
                db,
                principal,
                interview,
                request,
                422,
                "too_long",
                f"Answers are limited to {settings.max_answer_seconds} seconds.",
            )
        if duration > elapsed + CLOCK_TOLERANCE_SECONDS:
            # Physically impossible for a recording made after the question
            # appeared: this is a pre-recorded or edited clip.
            store.delete(key)
            raise _reject(
                db,
                principal,
                interview,
                request,
                422,
                "longer_than_window",
                "This recording is longer than the time since the question was "
                "shown. Record your answer live in the viva.",
            )
    remuxed = False
    if key.endswith(".webm"):
        remuxed = await run_in_threadpool(remux_webm, path)
    signals = await run_in_threadpool(analyse_recording, path)

    engine = stt_mod.get_stt()
    if engine is not None:
        transcript = await run_in_threadpool(engine.transcribe, path)
        text = transcript.text
        stt_info: dict[str, Any] = {
            "engine": transcript.engine,
            "model": transcript.model,
            "where": "server-local",
            "language": transcript.language,
            "segments": transcript.segments[:200],
        }
    elif client_stt == BROWSER_ON_DEVICE and client_transcript.strip():
        text = re.sub(r"\s+", " ", client_transcript).strip()
        stt_info = {"engine": BROWSER_ON_DEVICE, "model": None, "where": "browser"}
    else:
        store.delete(key)
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "No local speech-to-text engine is available. Use the typed answer "
            "option below; your faculty will see it was typed.",
        )

    words = len(text.split())
    flags = media_flags(signals, words)
    code = str(question.meta.get("check_code") or "")
    heard: bool | None = None
    if code and stt_info["where"] == "server-local":
        heard = code_heard(code, text)
        if not heard and "no_speech_detected" not in flags:
            flags.append("check_code_not_heard")
    if stt_info["where"] == "browser":
        flags.append("transcript_from_browser")
    raw_text = text
    text = strip_code(code, text) if heard else text
    delay = round(elapsed - (duration or duration_ms / 1000), 1)
    if delay > LONG_DELAY_SECONDS:
        flags.append("long_delay_before_answer")
    if "no_speech_detected" in flags:
        tries = services.bump_no_speech_retry(interview, question.sequence)
        audit.record(
            db,
            institution_id=principal.institution_id,
            actor_id=principal.user_id,
            action="interview.no_speech_retry",
            target_type="interview",
            target_id=interview.id,
            request_id=_rid(request),
            details={"question_sequence": question.sequence, "attempt": tries},
        )
        if tries <= NO_SPEECH_RETRIES:
            store.delete(key)  # don't keep silent clips of a student's face
            db.commit()
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "We could not hear an answer in that recording. Check your "
                "microphone and record this answer again.",
            )
        text = "[No speech detected in the recording]"

    media = {
        "mode": "video",
        "storage_key": key,
        "content_type": content_type,
        "size_bytes": path.stat().st_size,
        "upload_sha256": upload_sha,
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "remuxed_for_playback": remuxed,
        "client_duration_ms": duration_ms,  # browser-reported, not trusted
        "probe": probed.as_dict(),
        "duration_s": duration,
        "question_opened_at": opened_at.isoformat(),
        "seconds_since_question": round(elapsed, 1),
        "answer_delay_s": delay,
        "check_code": code or None,
        "check_code_heard": heard,
        "stt": {**stt_info, "raw_text": raw_text[:8000]},
        "signals": signals,
        "flags": flags,
    }
    try:
        services.answer_interview(
            db, principal, interview, text, get_ai(), _rid(request), media=media
        )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        store.delete(key)
        raise HTTPException(
            status.HTTP_409_CONFLICT, "This question was already answered"
        ) from exc
    return serializers.interview(db, interview, include_analysis=False)


@router.get("/interviews/{interview_id}/turns/{sequence}/recording")
def recording(
    interview_id: uuid.UUID,
    sequence: int,
    request: Request,
    principal: CurrentPrincipal,
    db: DbSession,
) -> FileResponse:
    interview, viewer = _viewable_interview(db, principal, interview_id)
    turn = _turn(db, interview, sequence)
    media = (turn.meta or {}).get("media") or {}
    key = media.get("storage_key")
    if turn.speaker != "student" or not key:
        raise not_found()
    path = get_store().path(str(key))
    if not path.exists():
        raise not_found()
    rng = request.headers.get("range", "")
    if viewer == "faculty" and (not rng or rng.startswith("bytes=0-")):
        audit.record(
            db,
            institution_id=principal.institution_id,
            actor_id=principal.user_id,
            action="recording.viewed",
            target_type="interview",
            target_id=interview.id,
            request_id=_rid(request),
            details={"turn": sequence},
        )
        db.commit()
    return FileResponse(
        path,
        media_type=str(media.get("content_type") or "video/webm"),
        headers={"Cache-Control": "private, no-store"},
    )


@router.get("/interviews/{interview_id}/turns/{sequence}/speech")
async def speech(
    interview_id: uuid.UUID,
    sequence: int,
    principal: CurrentPrincipal,
    db: DbSession,
) -> Response:
    interview, _ = _viewable_interview(db, principal, interview_id)
    turn = _turn(db, interview, sequence)
    if turn.speaker != "examiner":
        raise not_found()
    engine = tts_mod.get_tts()
    if engine is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No local voice installed")
    digest = hashlib.sha256(f"{engine.voice}\n{turn.content}".encode()).hexdigest()
    key = f"{interview.institution_id}/tts/{digest}.wav"
    store = get_store()
    path = store.path(key)
    if not path.exists():
        audio = await run_in_threadpool(engine.synthesize, turn.content)
        store.put_at(key, audio)
    return FileResponse(
        path, media_type="audio/wav", headers={"Cache-Control": "private, max-age=3600"}
    )
