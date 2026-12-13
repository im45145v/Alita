"""Viva flags for faculty review: which answers to watch first, and where.

Everything here is read from data the viva already stores (each answer's
measured media signals and analysis flags, and the audited refusals of
replayed or pre-recorded clips). Nothing is re-measured and nothing changes
marks. A flag is a reason to watch a clip, never a finding.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from alita.accommodations import typed_by_accommodation
from alita.media.signals import silence_raised_flag
from alita.models import AuditLog, InterviewTurn
from alita.viva_checks import aware

# Answer-level integrity signals, strongest first. Content-quality notes
# (thin or ungrounded answers) are shown on each answer but are not counted
# as viva flags: they say how good an answer is, not whether to doubt it.
VIVA_FLAG_LABELS: dict[str, str] = {
    "refused_replay": "Replayed recording refused",
    "refused_prerecorded": "Clip longer than the question window refused",
    "no_speech_detected": "No speech detected",
    "face_not_visible": "Face not visible",
    "no_video_track": "No video track",
    "video_static": "Picture barely changes",
    "check_code_not_heard": "Check code not heard",
    "read_from_report": "Answer read from report",
    "long_delay_before_answer": "Long gap before answering",
    "typed_fallback": "Typed, not recorded",
    "transcript_from_browser": "Transcript from browser",
}
_ORDER = {code: i for i, code in enumerate(VIVA_FLAG_LABELS)}

# Upload refusals (audited by the video answer endpoint) that point at a
# replayed or pre-recorded clip. Too short, too long or unreadable files are
# ordinary retries and are not flags.
REFUSAL_CODES = {
    "duplicate_recording": "refused_replay",
    "longer_than_window": "refused_prerecorded",
}


# Signals whose measured stretch of the clip is stored as a
# ``<prefix>_from_s`` / ``<prefix>_to_s`` pair in ``media.signals``.
_STRETCH_SIGNALS = {
    "face_not_visible": "face_missing",
    "no_speech_detected": "silence",
    "video_static": "static",
}


def _seconds(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return round(float(value), 2) if value >= 0 else None


def _moment(code: str, media: dict[str, Any]) -> tuple[float | None, float | None]:
    """Where in the clip the signal points (start, end), when the data says
    so. The end is None for a single moment or for answers analysed before
    end times were stored."""
    if not media.get("storage_key"):
        return None, None
    if code == "check_code_not_heard":
        return 0.0, None  # the code is said first, at the start of the clip
    prefix = _STRETCH_SIGNALS.get(code)
    if prefix is None:
        return None, None
    signals = media.get("signals") or {}
    if code == "no_speech_detected" and not silence_raised_flag(signals):
        # Speech-to-text heard no words in a clip with sound: the longest
        # pause is not what the flag is about, so it carries no time.
        return None, None
    start = _seconds(signals.get(f"{prefix}_from_s"))
    if start is None:
        return None, None
    end = _seconds(signals.get(f"{prefix}_to_s"))
    return start, end if end is not None and end > start else None


def answer_codes(turn: InterviewTurn) -> list[str]:
    """Integrity signal codes measured on one answer, strongest first."""
    meta = turn.meta or {}
    media = meta.get("media") or {}
    analysis = meta.get("analysis") or {}
    codes = set(analysis.get("flags") or []) | set(media.get("flags") or [])
    if media.get("mode") == "typed" and not typed_by_accommodation(media):
        codes.add("typed_fallback")
    return sorted((c for c in codes if c in VIVA_FLAG_LABELS), key=_ORDER.__getitem__)


def _refusals(
    db: Session, institution_id: uuid.UUID, interview_ids: Iterable[uuid.UUID]
) -> dict[str, list[tuple[str, datetime, int | None]]]:
    ids = [str(i) for i in interview_ids]
    out: dict[str, list[tuple[str, datetime, int | None]]] = {}
    if not ids:
        return out
    rows = db.execute(
        select(AuditLog.target_id, AuditLog.details, AuditLog.occurred_at).where(
            AuditLog.institution_id == institution_id,
            AuditLog.action == "interview.recording_rejected",
            AuditLog.target_type == "interview",
            AuditLog.target_id.in_(ids),
        )
    ).all()
    for target_id, details, occurred_at in rows:
        code = REFUSAL_CODES.get(str((details or {}).get("reason")))
        if code is None or target_id is None:
            continue
        seq = (details or {}).get("question_sequence")
        out.setdefault(str(target_id), []).append(
            (code, aware(occurred_at), int(seq) if isinstance(seq, int) else None)
        )
    return out


def _answer_for(
    turns: list[InterviewTurn], at: datetime, question_seq: int | None
) -> int | None:
    """The answer to the question that was open when a clip was refused."""
    ordered = sorted(turns, key=lambda t: t.sequence)
    if question_seq is None:
        asked = [
            t for t in ordered if t.speaker == "examiner" and aware(t.created_at) <= at
        ]
        if not asked:
            return None
        question_seq = asked[-1].sequence
    for t in ordered:
        if t.speaker == "student" and t.sequence > question_seq:
            return t.sequence
    return None


def interview_flags(
    turns: list[InterviewTurn],
    refusals: list[tuple[str, datetime, int | None]] | None = None,
) -> list[dict[str, Any]]:
    """Every viva flag of one interview, in answer order.

    Each item has ``sequence`` (the answer turn, or None when a refused clip
    belongs to a question that was never answered), ``code``, ``label`` and
    ``offset_s`` (seconds into the clip, or None) and ``offset_end_s`` (where
    the flagged stretch ends, or None for a single moment)."""
    out: list[dict[str, Any]] = []
    for t in sorted(turns, key=lambda t: t.sequence):
        if t.speaker != "student":
            continue
        media = (t.meta or {}).get("media") or {}
        for code in answer_codes(t):
            start, end = _moment(code, media)
            out.append(
                {
                    "sequence": t.sequence,
                    "code": code,
                    "label": VIVA_FLAG_LABELS[code],
                    "offset_s": start,
                    "offset_end_s": end,
                }
            )
    for code, at, question_seq in refusals or []:
        out.append(
            {
                "sequence": _answer_for(turns, at, question_seq),
                "code": code,
                "label": VIVA_FLAG_LABELS[code],
                "offset_s": None,
                "offset_end_s": None,
            }
        )
    out.sort(
        key=lambda f: (
            f["sequence"] is None,
            f["sequence"] or 0,
            _ORDER[f["code"]],
        )
    )
    return out


def flags_by_interview(
    db: Session,
    institution_id: uuid.UUID,
    turns_by_interview: dict[uuid.UUID, list[InterviewTurn]],
) -> dict[uuid.UUID, list[dict[str, Any]]]:
    """Viva flags for several interviews of one institution, with one query
    for the audited refusals."""
    refused = _refusals(db, institution_id, turns_by_interview)
    return {
        iid: interview_flags(turns, refused.get(str(iid)))
        for iid, turns in turns_by_interview.items()
    }


def summary(flags: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Counts per code, strongest first, for a compact queue badge."""
    counts: dict[str, int] = {}
    for f in flags:
        counts[f["code"]] = counts.get(f["code"], 0) + 1
    return [
        {"code": c, "label": VIVA_FLAG_LABELS[c], "count": n}
        for c, n in sorted(counts.items(), key=lambda kv: _ORDER[kv[0]])
    ]
