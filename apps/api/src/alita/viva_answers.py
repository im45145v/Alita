"""Processing a recorded viva answer after its upload has been accepted.

The upload request always does the cheap checks that depend on *when* the
recording arrived (container probe, duration against the question window,
replay detection) and stores the file. What follows is slow and is the same
whether it runs inside the request (``JOB_MODE=inline``) or in the
background worker (``JOB_MODE=queue``):

1. ``analyse``: remux for seeking, measure speech and face presence,
   transcribe with the local engine, work out the flags. No database.
2. ``apply``: the no-speech re-record rule, then the append-only student
   turn and the next adaptive question (or the end of the viva and the
   evaluation), in one transaction.

In queue mode nothing is written to ``interview_turns`` until the answer is
fully processed, so the turn log stays append-only with no update path:
while the job is waiting, ``interviews.media["processing"]`` says so, and
the result for the student (accepted, record again, type instead) is left in
``interviews.media["answer_outcome"]``.
"""

from __future__ import annotations

import hashlib
import logging
import re
import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.orm import Session

from alita import audit, jobs, services
from alita.ai.provider import get_engine as get_ai
from alita.config import settings
from alita.media import stt as stt_mod
from alita.media.remux import remux_webm
from alita.media.signals import analyse_recording, media_flags
from alita.models import BackgroundJob, Interview
from alita.storage import get_store
from alita.viva_checks import LONG_DELAY_SECONDS, code_heard, strip_code

log = logging.getLogger(__name__)

KIND = "viva.process_answer"
NO_SPEECH_RETRIES = 1
BROWSER_ON_DEVICE = "web-speech-on-device"
NO_SPEECH_TEXT = "[No speech detected in the recording]"

NO_STT_MESSAGE = (
    "No local speech-to-text engine is available. Use the typed answer "
    "option below; your faculty will see it was typed."
)
NO_SPEECH_MESSAGE = (
    "We could not hear an answer in that recording. Check your "
    "microphone and record this answer again."
)
MISSING_MESSAGE = (
    "We could not process that recording. Record your answer again; if this "
    "keeps happening, tell your faculty."
)
FAILED_MESSAGE = MISSING_MESSAGE


class AnswerNotUsable(Exception):
    """The recording cannot become an answer; the student must act.

    ``reason`` is one of ``no_stt`` (type the answer instead), ``no_speech``
    (record again) or ``missing`` (record again)."""

    def __init__(self, reason: str, message: str) -> None:
        super().__init__(message)
        self.reason = reason
        self.message = message


@dataclass
class Processed:
    text: str
    media: dict[str, Any]
    flags: list[str] = field(default_factory=list)

    @property
    def no_speech(self) -> bool:
        return "no_speech_detected" in self.flags


def analyse(pending: dict[str, Any], question_meta: dict[str, Any]) -> Processed:
    """The slow part. Reads the stored file; never touches the database."""
    key = str(pending["storage_key"])
    path = get_store().path(key)
    if not path.exists():
        raise AnswerNotUsable("missing", MISSING_MESSAGE)
    remuxed = remux_webm(path) if key.endswith(".webm") else False
    # Sample the face check across the student's whole allowed answer time
    # (longer with an extra-time accommodation).
    accommodation = pending.get("accommodation") or None
    answer_cap = (accommodation or {}).get("max_answer_seconds")
    if isinstance(answer_cap, bool) or not isinstance(answer_cap, int | float):
        answer_cap = settings.max_answer_seconds
    signals = analyse_recording(path, float(answer_cap))

    engine = stt_mod.get_stt()
    client_text = str(pending.get("client_transcript") or "")
    if engine is not None:
        transcript = engine.transcribe(path)
        text = transcript.text
        stt_info: dict[str, Any] = {
            "engine": transcript.engine,
            "model": transcript.model,
            "where": "server-local",
            "language": transcript.language,
            "segments": transcript.segments[:200],
        }
    elif pending.get("client_stt") == BROWSER_ON_DEVICE and client_text.strip():
        text = re.sub(r"\s+", " ", client_text).strip()
        stt_info = {"engine": BROWSER_ON_DEVICE, "model": None, "where": "browser"}
    else:
        raise AnswerNotUsable("no_stt", NO_STT_MESSAGE)

    words = len(text.split())
    flags = media_flags(signals, words)
    code = str(question_meta.get("check_code") or "")
    heard: bool | None = None
    if code and stt_info["where"] == "server-local":
        heard = code_heard(code, text)
        if not heard and "no_speech_detected" not in flags:
            flags.append("check_code_not_heard")
    if stt_info["where"] == "browser":
        flags.append("transcript_from_browser")
    raw_text = text
    text = strip_code(code, text) if heard else text
    duration = pending.get("duration_s")
    elapsed = float(pending.get("seconds_since_question") or 0.0)
    client_ms = int(pending.get("client_duration_ms") or 0)
    delay = round(elapsed - (duration or client_ms / 1000), 1)
    # The accommodation was looked up on the server at upload time. Extra
    # time lengthens the answer itself, not the gap before it, so the "long
    # gap" threshold is the same for every student.
    if delay > LONG_DELAY_SECONDS:
        flags.append("long_delay_before_answer")

    media = {
        "mode": "video",
        "storage_key": key,
        "content_type": pending["content_type"],
        "size_bytes": path.stat().st_size,
        "upload_sha256": pending["upload_sha256"],
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "remuxed_for_playback": remuxed,
        "client_duration_ms": client_ms,  # browser-reported, not trusted
        "probe": pending.get("probe") or {},
        "duration_s": duration,
        "question_opened_at": pending.get("question_opened_at"),
        "seconds_since_question": round(elapsed, 1),
        "answer_delay_s": delay,
        "check_code": code or None,
        "check_code_heard": heard,
        "stt": {**stt_info, "raw_text": raw_text[:8000]},
        "signals": signals,
        "flags": flags,
    }
    if accommodation:
        media["accommodation"] = dict(accommodation)
    if pending.get("job_id"):
        media["processed_by"] = "worker"
    return Processed(text=text, media=media, flags=flags)


def apply(
    db: Session,
    actor: services.Actor,
    interview: Interview,
    pending: dict[str, Any],
    processed: Processed,
) -> None:
    """Write the answer (or count a no-speech retry). Does not commit.

    Raises ``AnswerNotUsable('no_speech')`` when the student gets their one
    re-record; the retry counter and its audit event are still pending in
    the session and the caller must commit them."""
    text = processed.text
    sequence = int(pending["question_sequence"])
    request_id = pending.get("request_id")
    if processed.no_speech:
        tries = services.bump_no_speech_retry(interview, sequence)
        audit.record(
            db,
            institution_id=actor.institution_id,
            actor_id=actor.user_id,
            action="interview.no_speech_retry",
            target_type="interview",
            target_id=interview.id,
            request_id=request_id,
            details={"question_sequence": sequence, "attempt": tries},
        )
        if tries <= NO_SPEECH_RETRIES:
            raise AnswerNotUsable("no_speech", NO_SPEECH_MESSAGE)
        text = NO_SPEECH_TEXT
    services.answer_interview(
        db, actor, interview, text, get_ai(), request_id, media=processed.media
    )


# ---------------------------------------------------------------------------
# Queue mode


def processing(interview: Interview) -> dict[str, Any] | None:
    value = (interview.media or {}).get("processing")
    return value if isinstance(value, dict) else None


def enqueue(
    db: Session, interview: Interview, pending: dict[str, Any]
) -> BackgroundJob:
    """Queue an accepted upload and mark the interview as processing, in the
    caller's transaction."""
    job = jobs.enqueue(db, interview.institution_id, KIND, pending)
    media = dict(interview.media or {})
    media["processing"] = {
        "job_id": str(job.id),
        "question_sequence": int(pending["question_sequence"]),
        "queued_at": services.now().isoformat(),
    }
    interview.media = media
    return job


def _finish(
    interview: Interview,
    job: BackgroundJob,
    status: str,
    message: str | None = None,
) -> None:
    media = dict(interview.media or {})
    media.pop("processing", None)
    media["answer_outcome"] = {
        "job_id": str(job.id),
        "question_sequence": int(job.payload.get("question_sequence") or 0),
        "status": status,
        "message": message,
        "at": services.now().isoformat(),
    }
    interview.media = media


def _owned_pending(db: Session, job: BackgroundJob) -> Interview | None:
    """Lock the interview and return it only if it still waits for this job."""
    try:
        interview_id = uuid.UUID(str(job.payload.get("interview_id")))
    except ValueError:
        return None
    interview = db.get(
        Interview, interview_id, with_for_update=True, populate_existing=True
    )
    if interview is None or interview.institution_id != job.institution_id:
        return None
    current = processing(interview)
    if current is None or current.get("job_id") != str(job.id):
        return None
    return interview


def _discard_clip(job: BackgroundJob) -> None:
    key = job.payload.get("storage_key")
    if key:
        try:
            get_store().delete(str(key))
        except ValueError:
            log.warning("job %s has an invalid storage key", job.id)


def run_job(db: Session, job: BackgroundJob) -> None:
    pending = dict(job.payload or {})
    pending["job_id"] = str(job.id)
    interview = _owned_pending(db, job)
    if interview is None:
        return  # superseded or deleted: nothing to do
    question = services.open_question(db, interview)
    if question is None or question.sequence != pending.get("question_sequence"):
        _discard_clip(job)
        _finish(interview, job, "superseded")
        return
    question_meta = dict(question.meta or {})
    # Release the row lock during the slow work; take it again to write.
    db.commit()

    actor = services.WorkerActor(
        institution_id=job.institution_id,
        user_id=uuid.UUID(str(pending["actor_id"])),
    )
    try:
        processed = analyse(pending, question_meta)
    except AnswerNotUsable as exc:
        interview = _owned_pending(db, job)
        if interview is not None:
            _discard_clip(job)
            _finish(interview, job, exc.reason, exc.message)
        return

    interview = _owned_pending(db, job)
    if interview is None:
        return
    try:
        apply(db, actor, interview, pending, processed)
    except AnswerNotUsable as exc:
        _discard_clip(job)  # don't keep silent clips of a student's face
        _finish(interview, job, exc.reason, exc.message)
        return
    _finish(interview, job, "accepted")


def on_job_failure(db: Session, job: BackgroundJob, error: str) -> None:
    """Out of retries: give the student their question back."""
    interview = _owned_pending(db, job)
    if interview is None:
        return
    _discard_clip(job)
    _finish(interview, job, "failed", FAILED_MESSAGE)
    audit.record(
        db,
        institution_id=job.institution_id,
        actor_id=None,
        action="interview.answer_processing_failed",
        target_type="interview",
        target_id=interview.id,
        outcome="failure",
        details={
            "question_sequence": job.payload.get("question_sequence"),
            "job_id": str(job.id),
            "attempts": job.attempts,
            "error": error[:200],
        },
    )


jobs.register(KIND, jobs.Handler(run=run_job, on_failure=on_job_failure))
