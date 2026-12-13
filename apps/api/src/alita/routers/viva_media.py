"""Video viva endpoints: capabilities, device check, recorded answers,
examiner voice and institution-scoped recording playback."""

import hashlib
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile, status
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import IntegrityError

from alita import accommodations, audit, retention, serializers, services, viva_answers
from alita.config import settings
from alita.deps import CurrentPrincipal, DbSession, Principal, not_found
from alita.media import stt as stt_mod
from alita.media import tts as tts_mod
from alita.media.probe import ProbeError, probe
from alita.models import (
    Assignment,
    Institution,
    Interview,
    InterviewTurn,
    Submission,
)
from alita.permissions import Perm
from alita.storage import get_store
from alita.viva_checks import (
    CLOCK_TOLERANCE_SECONDS,
    aware,
)

router = APIRouter(prefix="/api/v1", tags=["video-viva"])

ALLOWED_TYPES = {"video/webm", "video/mp4", "video/x-matroska", "video/quicktime"}
SUFFIX = {"video/mp4": ".mp4", "video/quicktime": ".mov"}
STILL_PROCESSING = (
    "Your last answer is still being processed. Wait for it to finish, then continue."
)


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
    question_sequence: int | None = None,
) -> HTTPException:
    details: dict[str, Any] = {"reason": reason}
    if question_sequence is not None:
        # Lets the faculty review tie a refused clip to its question.
        details["question_sequence"] = question_sequence
    audit.record(
        db,
        institution_id=principal.institution_id,
        actor_id=principal.user_id,
        action="interview.recording_rejected",
        target_type="interview",
        target_id=interview.id,
        request_id=_rid(request),
        details=details,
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
        # "background": answers are transcribed by the worker after upload.
        "answer_processing": "background" if settings.queue_jobs else "inline",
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
    # The recording notice the student read (``recording_notice.id`` of the
    # interview). Required: it must match the institution's notice now, so
    # what is stored with the consent is what was shown.
    notice_id: str = Field(min_length=1, max_length=40)


NOTICE_CHANGED = (
    "Your institution's recording notice has changed. Read it again before you consent."
)


@router.post("/interviews/{interview_id}/device-check")
def device_check(
    interview_id: uuid.UUID,
    body: DeviceCheck,
    request: Request,
    principal: CurrentPrincipal,
    db: DbSession,
) -> dict[str, Any]:
    # Locked: interviews.media is rewritten whole, and in queue mode the
    # worker updates it concurrently (processing -> answer_outcome). An
    # unlocked read-modify-write here could put a finished job's
    # "processing" marker back and leave the viva on hold for good.
    interview = _own_interview(db, principal, interview_id, lock=True)
    if not body.consent:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Consent to recording is required for the video viva",
        )
    notice = retention.consent_notice(db.get(Institution, principal.institution_id))
    if body.notice_id != notice["id"]:
        raise HTTPException(status.HTTP_409_CONFLICT, NOTICE_CHANGED)
    services.record_device_check(
        db,
        principal,
        interview,
        body.model_dump(),
        _rid(request),
        agreed_notice=retention.agreed_notice(notice),
    )
    db.commit()
    return serializers.interview(db, interview, include_analysis=False)


@router.post("/interviews/{interview_id}/video-answers")
async def video_answer(
    interview_id: uuid.UUID,
    request: Request,
    response: Response,
    principal: CurrentPrincipal,
    db: DbSession,
    video: Annotated[UploadFile, File()],
    question_sequence: Annotated[int, Form()],
    duration_ms: Annotated[int, Form(ge=0)] = 0,
    client_transcript: Annotated[str, Form(max_length=8000)] = "",
    client_stt: Annotated[str, Form(max_length=60)] = "",
) -> dict[str, Any]:
    interview = _own_interview(db, principal, interview_id, lock=True)
    if viva_answers.processing(interview) is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, STILL_PROCESSING)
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
            question.sequence,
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
            db,
            principal,
            interview,
            request,
            415,
            "probe_failed",
            str(exc),
            question.sequence,
        ) from exc
    duration = probed.duration_s
    # Extra time is looked up on the server for this student and course;
    # nothing about it comes from the browser.
    accommodation = accommodations.for_interview(db, interview)
    cap = accommodations.answer_cap_seconds(accommodation)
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
                question.sequence,
            )
        if duration > cap + 5:
            store.delete(key)
            raise _reject(
                db,
                principal,
                interview,
                request,
                422,
                "too_long",
                f"Answers are limited to {cap} seconds.",
                question.sequence,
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
                question.sequence,
            )
    pending: dict[str, Any] = {
        "interview_id": str(interview.id),
        "question_sequence": question.sequence,
        "actor_id": str(principal.user_id),
        "request_id": _rid(request),
        "storage_key": key,
        "content_type": content_type,
        "upload_sha256": upload_sha,
        "probe": probed.as_dict(),
        "duration_s": duration,
        "question_opened_at": opened_at.isoformat(),
        "seconds_since_question": round(elapsed, 1),
        "client_duration_ms": duration_ms,
        "client_transcript": client_transcript,
        "client_stt": client_stt,
        "accommodation": accommodations.applied(accommodation),
    }

    if settings.queue_jobs:
        # Transcription and media checks run in `python -m alita.worker`.
        # The question stays open (no turn is written) until it finishes;
        # the client polls GET /interviews/{id} for the outcome.
        job = viva_answers.enqueue(db, interview, pending)
        audit.record(
            db,
            institution_id=principal.institution_id,
            actor_id=principal.user_id,
            action="interview.answer_queued",
            target_type="interview",
            target_id=interview.id,
            request_id=_rid(request),
            details={"question_sequence": question.sequence, "job_id": str(job.id)},
        )
        db.commit()
        response.status_code = status.HTTP_202_ACCEPTED
        return serializers.interview(db, interview, include_analysis=False)

    try:
        processed = await run_in_threadpool(
            viva_answers.analyse, pending, dict(question.meta or {})
        )
    except viva_answers.AnswerNotUsable as exc:
        store.delete(key)
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, exc.message) from exc
    try:
        viva_answers.apply(db, principal, interview, pending, processed)
        db.commit()
    except viva_answers.AnswerNotUsable as exc:
        store.delete(key)  # don't keep silent clips of a student's face
        db.commit()
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, exc.message) from exc
    except IntegrityError as exc:
        db.rollback()
        store.delete(key)
        raise HTTPException(
            status.HTTP_409_CONFLICT, "This question was already answered"
        ) from exc
    return serializers.interview(db, interview, include_analysis=False)


@router.get("/interviews/{interview_id}")
def get_interview(
    interview_id: uuid.UUID, principal: CurrentPrincipal, db: DbSession
) -> dict[str, Any]:
    """The student's own viva, for polling while an answer is processed."""
    interview = _own_interview(db, principal, interview_id)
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
    if sequence in retention.deletions(db, interview):
        raise HTTPException(
            status.HTTP_410_GONE,
            "This recording was deleted under the institution's retention policy.",
        )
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
