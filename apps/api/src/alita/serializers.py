from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from alita import accommodations, retention, services, viva_review
from alita.models import (
    Assignment,
    Document,
    EvaluationRun,
    Institution,
    Interview,
    InterviewTurn,
    OrgUnit,
    RecordingDeletion,
    Result,
    RubricCriterion,
    RubricVersion,
    Submission,
)


def iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def course(db: Session, unit: OrgUnit) -> dict[str, Any]:
    parents: list[OrgUnit] = []
    cursor = unit
    while cursor.parent_id is not None and len(parents) < 6:
        parent = db.get(OrgUnit, cursor.parent_id)
        if parent is None:
            break
        parents.append(parent)
        cursor = parent
    return {
        "id": str(unit.id),
        "code": unit.code,
        "name": unit.name,
        "kind": unit.kind,
        "path": [
            {"kind": p.kind, "name": p.name, "code": p.code} for p in reversed(parents)
        ],
        "attributes": unit.attributes,
    }


def criterion(c: RubricCriterion) -> dict[str, Any]:
    return {
        "id": str(c.id),
        "key": c.key,
        "name": c.name,
        "description": c.description,
        "max_marks": c.max_marks,
        "evidence_source": c.evidence_source,
        "descriptors": c.descriptors,
    }


def rubric(db: Session, version: RubricVersion | None) -> dict[str, Any] | None:
    if version is None:
        return None
    criteria = services.rubric_criteria(db, version.id)
    goals = services.goals_for_criteria(db, [c.id for c in criteria])
    return {
        "id": str(version.id),
        "version": version.version,
        "status": version.status,
        "template_code": version.template_code,
        "content_hash": version.content_hash,
        "published_at": iso(version.published_at),
        "total_marks": sum(c.max_marks for c in criteria),
        "criteria": [
            {**criterion(c), "learning_goals": goals.get(c.id, [])} for c in criteria
        ],
    }


def assignment(db: Session, a: Assignment) -> dict[str, Any]:
    unit = db.get(OrgUnit, a.course_id)
    return {
        "id": str(a.id),
        "title": a.title,
        "kind": a.kind,
        "brief": a.brief,
        "status": a.status,
        "due_at": iso(a.due_at),
        "viva_required": a.viva_required,
        "viva_question_count": a.viva_question_count,
        "viva_mode": (a.settings or {}).get("viva_mode", "video_or_typed"),
        "created_at": iso(a.created_at),
        "published_at": iso(a.published_at),
        "course": course(db, unit) if unit else None,
        "created_by": services.display_name(db, a.created_by),
    }


def document(d: Document, include_text: bool = False) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": str(d.id),
        "filename": d.filename,
        "content_type": d.content_type,
        "size_bytes": d.size_bytes,
        "sha256": d.sha256,
        "processing_status": d.processing_status,
        "word_count": d.word_count,
        "created_at": iso(d.created_at),
    }
    return data


def _public_media(
    interview_id: Any, t: InterviewTurn, deleted: RecordingDeletion | None = None
) -> dict[str, Any] | None:
    media = (t.meta or {}).get("media")
    if t.speaker != "student" or not isinstance(media, dict):
        return None
    stt = media.get("stt") or {}
    out: dict[str, Any] = {
        "mode": media.get("mode"),
        "stt_engine": stt.get("engine"),
        "stt_model": stt.get("model"),
        "fallback_reason": media.get("fallback_reason"),
    }
    if media.get("storage_key"):
        if deleted is not None:
            # The file is gone (retention policy); the transcript stays.
            out["recording_deleted_at"] = iso(deleted.deleted_at)
            out["recording_deleted_reason"] = deleted.reason
        else:
            out["recording_url"] = (
                f"/api/v1/interviews/{interview_id}/turns/{t.sequence}/recording"
            )
    return out


def turns_for(
    rows: list[InterviewTurn],
    include_analysis: bool,
    deleted: dict[int, RecordingDeletion] | None = None,
) -> list[dict[str, Any]]:
    out = []
    deleted = deleted or {}
    for t in rows:
        item: dict[str, Any] = {
            "sequence": t.sequence,
            "speaker": t.speaker,
            "content": t.content,
            "created_at": iso(t.created_at),
            "media": _public_media(t.interview_id, t, deleted.get(t.sequence)),
        }
        if include_analysis:
            meta = dict(t.meta or {})
            if isinstance(meta.get("media"), dict):
                meta["media"] = {
                    k: v for k, v in meta["media"].items() if k != "storage_key"
                }
            item["meta"] = meta
        out.append(item)
    return out


def _open_question(i: Interview, rows: list[InterviewTurn]) -> dict[str, Any] | None:
    if i.state != "in_progress" or not rows or rows[-1].speaker != "examiner":
        return None
    if (i.media or {}).get("processing"):
        return None  # an answer to it is with the background worker
    last = rows[-1]
    return {
        "sequence": last.sequence,
        "check_code": (last.meta or {}).get("check_code"),
        "opened_at": iso(last.created_at),
    }


def _agreed_notice(stored: object) -> dict[str, Any] | None:
    if not isinstance(stored, dict):
        return None
    return {k: stored.get(k) for k in ("id", "recording_days", "how_long")}


def _interview_media(media: dict[str, Any], staff: bool) -> dict[str, Any]:
    checks = media.get("device_checks") or []
    processing = media.get("processing") or None
    outcome = media.get("answer_outcome") or None
    out: dict[str, Any] = {
        "consented_at": media.get("consented_at"),
        # The recording notice shown when the student consented (how long
        # recordings are kept), as stored then; None for consent given
        # before notices were recorded.
        "agreed_notice": _agreed_notice(media.get("agreed_notice")),
        "device_checked": bool(checks),
        # Queue mode: an uploaded answer waiting for the background worker,
        # and what became of the last one (accepted, record again, type it).
        "processing": {
            "job_id": processing.get("job_id"),
            "question_sequence": processing.get("question_sequence"),
            "queued_at": processing.get("queued_at"),
        }
        if processing
        else None,
        "answer_outcome": {
            "job_id": outcome.get("job_id"),
            "question_sequence": outcome.get("question_sequence"),
            "status": outcome.get("status"),
            "message": outcome.get("message"),
        }
        if outcome
        else None,
    }
    if staff:
        out["last_device_check"] = checks[-1] if checks else None
        out["no_speech_retries"] = media.get("no_speech_retries", {})
    return out


def interview(db: Session, i: Interview, include_analysis: bool) -> dict[str, Any]:
    rows = services.interview_turns(db, i.id)
    deleted = retention.deletions(db, i)
    institution = db.get(Institution, i.institution_id)
    asked = sum(
        1 for t in rows if t.speaker == "examiner" and not (t.meta or {}).get("closing")
    )
    return {
        "id": str(i.id),
        "state": i.state,
        "max_questions": i.max_questions,
        "questions_asked": asked,
        "started_at": iso(i.started_at),
        "completed_at": iso(i.completed_at),
        "summary": i.summary if include_analysis else None,
        "plan": i.plan if include_analysis else None,
        "media": _interview_media(i.media or {}, include_analysis),
        "open_question": _open_question(i, rows),
        # Extra time and typed answers set by course staff, looked up on the
        # server. Never includes the staff note.
        "accommodation": accommodations.student_view(
            accommodations.for_interview(db, i)
        ),
        "turns": turns_for(rows, include_analysis, deleted),
        # Staff only: answer-level integrity signals to jump between.
        "review_flags": viva_review.flags_by_interview(
            db, i.institution_id, {i.id: rows}
        )[i.id]
        if include_analysis
        else None,
        "recordings": {
            "deleted_count": len(deleted),
            "deleted_at": iso(max(d.deleted_at for d in deleted.values()))
            if deleted
            else None,
            # Days kept after the result is released; None means kept. The
            # shorter of the policy and the notice agreed to at consent.
            "retention_days": retention.effective_days(
                retention.recording_days(institution) if institution else None,
                i.media,
            ),
        },
        # What to show at the consent step now, from this institution's
        # policy: what is recorded, who can watch it, how long it is kept.
        "recording_notice": retention.consent_notice(institution),
    }


def run(db: Session, r: EvaluationRun) -> dict[str, Any]:
    criteria = {
        c.id: c
        for c in db.scalars(
            select(RubricCriterion).where(
                RubricCriterion.rubric_version_id == r.rubric_version_id
            )
        )
    }
    recs = services.recommendations(db, r.id)
    recs.sort(
        key=lambda x: (
            criteria[x.criterion_id].ordinal if x.criterion_id in criteria else 0
        )
    )
    return {
        "id": str(r.id),
        "provider": r.provider,
        "model": r.model,
        "status": r.status,
        "total_recommended": r.total_recommended,
        "max_total": r.max_total,
        "summary": r.summary,
        "integrity": r.integrity,
        "with_viva": r.interview_id is not None,
        "created_at": iso(r.created_at),
        "recommendations": [
            {
                "id": str(x.id),
                "criterion_id": str(x.criterion_id),
                "criterion_name": criteria[x.criterion_id].name
                if x.criterion_id in criteria
                else "",
                "evidence_source": criteria[x.criterion_id].evidence_source
                if x.criterion_id in criteria
                else "document",
                "recommended_marks": x.recommended_marks,
                "max_marks": x.max_marks,
                "level": x.level,
                "confidence": x.confidence,
                "rationale": x.rationale,
                "evidence": x.evidence,
            }
            for x in recs
        ],
    }


def result(r: Result | None) -> dict[str, Any] | None:
    if r is None:
        return None
    return {
        "total_marks": r.total_marks,
        "max_marks": r.max_marks,
        "grade": r.grade,
        "breakdown": r.breakdown,
        "feedback": r.feedback,
        "released_at": iso(r.released_at),
    }


STUDENT_STATUS = {
    "processing": "Processing upload",
    "viva_pending": "Viva pending",
    "viva_in_progress": "Viva in progress",
    "under_review": "With faculty for review",
    "released": "Result released",
}


def submission_summary(db: Session, s: Submission) -> dict[str, Any]:
    return {
        "id": str(s.id),
        "status": s.status,
        "status_label": STUDENT_STATUS.get(s.status, s.status),
        "current_version": s.current_version,
        "created_at": iso(s.created_at),
        "updated_at": iso(s.updated_at),
    }
