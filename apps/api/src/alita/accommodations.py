"""Per-student viva accommodations (extra answer time, typed answers).

Course faculty or an institution admin set them; the server applies them.
Nothing here is taken from the browser: the upload endpoint looks the
accommodation up for the interview's own student and course, and each
answer records what applied in its append-only turn meta, so faculty see an
accommodation where they would otherwise see a signal.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from alita.config import settings
from alita.models import Assignment, Interview, Submission, VivaAccommodation
from alita.viva_checks import LONG_DELAY_SECONDS, aware

# Offered multipliers of the answer time cap. 1.0 means no extra time.
TIME_MULTIPLIERS: tuple[float, ...] = (1.0, 1.25, 1.5, 2.0)
NOTE_MAX_CHARS = 500


def for_student(
    db: Session,
    institution_id: uuid.UUID,
    course_id: uuid.UUID,
    student_id: uuid.UUID,
) -> VivaAccommodation | None:
    return db.scalar(
        select(VivaAccommodation).where(
            VivaAccommodation.institution_id == institution_id,
            VivaAccommodation.course_id == course_id,
            VivaAccommodation.student_id == student_id,
        )
    )


def for_interview(db: Session, interview: Interview) -> VivaAccommodation | None:
    """The accommodation for this interview's student in its course."""
    submission = db.get(Submission, interview.submission_id)
    if submission is None or submission.institution_id != interview.institution_id:
        return None
    assignment = db.get(Assignment, submission.assignment_id)
    if assignment is None or assignment.institution_id != interview.institution_id:
        return None
    return for_student(
        db, interview.institution_id, assignment.course_id, interview.student_id
    )


def multiplier(acc: VivaAccommodation | None) -> float:
    if acc is None or acc.time_multiplier not in TIME_MULTIPLIERS:
        return 1.0
    return float(acc.time_multiplier)


def answer_cap_seconds(acc: VivaAccommodation | None) -> int:
    """The longest answer this student may record, in seconds."""
    return int(round(settings.max_answer_seconds * multiplier(acc)))


def applied(acc: VivaAccommodation | None) -> dict[str, Any] | None:
    """What an answer records about the accommodation that applied to it,
    or None when nothing changes for the student."""
    if acc is None or (multiplier(acc) == 1.0 and not acc.typed_allowed):
        return None
    return {
        "time_multiplier": multiplier(acc),
        "typed_allowed": bool(acc.typed_allowed),
        "max_answer_seconds": answer_cap_seconds(acc),
    }


def student_view(acc: VivaAccommodation | None) -> dict[str, Any]:
    """What the student sees: only what applies to them, never the note."""
    return {
        "time_multiplier": multiplier(acc),
        "typed_allowed": bool(acc.typed_allowed) if acc else False,
        "max_answer_seconds": answer_cap_seconds(acc),
        "active": applied(acc) is not None,
    }


def staff_view(acc: VivaAccommodation | None) -> dict[str, Any] | None:
    if acc is None:
        return None
    return {
        **student_view(acc),
        "note": acc.staff_note,
        "updated_at": acc.updated_at.isoformat() if acc.updated_at else None,
    }


def typed_by_accommodation(media: dict[str, Any] | None) -> bool:
    """A typed answer allowed by an accommodation: not an integrity signal."""
    media = media or {}
    return media.get("mode") == "typed" and bool(
        (media.get("accommodation") or {}).get("typed_allowed")
    )


def typed_answer_timing(
    acc: VivaAccommodation | None, question_opened_at: datetime, now: datetime
) -> dict[str, Any]:
    """Timing for a typed answer allowed by an accommodation.

    Such an answer raises no ``typed_fallback`` signal, so it gets the same
    "long gap before answering" signal a recorded answer would. A typed
    answer has no recording length, so the gap is the time since the
    question was shown less the whole answer time this student is allowed
    (the extra time included). The threshold itself is not stretched."""
    elapsed = (now - aware(question_opened_at)).total_seconds()
    delay = round(elapsed - answer_cap_seconds(acc), 1)
    return {
        "question_opened_at": aware(question_opened_at).isoformat(),
        "seconds_since_question": round(elapsed, 1),
        "answer_delay_s": delay,
        "flags": ["long_delay_before_answer"] if delay > LONG_DELAY_SECONDS else [],
    }


def describe(snapshot: dict[str, Any] | None) -> str:
    """Plain words for faculty, for example "1.5x time; typed answers allowed"."""
    if not snapshot:
        return ""
    parts: list[str] = []
    mult = float(snapshot.get("time_multiplier") or 1.0)
    if mult != 1.0:
        parts.append(f"{mult:g}x time on each answer")
    if snapshot.get("typed_allowed"):
        parts.append("typed answers allowed")
    return "; ".join(parts)
