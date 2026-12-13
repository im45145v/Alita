"""Faculty review queue: which submissions need a human look, and where.

Every reason here is a measured signal or a missing step, never a verdict.
The queue only orders work; faculty still decide every grade.
"""

import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select

from alita import calibration, serializers, services, viva_review
from alita.accommodations import typed_by_accommodation
from alita.deps import DbSession, Principal, require
from alita.models import (
    Assignment,
    CriterionRecommendation,
    InterviewTurn,
    RubricCriterion,
    Submission,
    User,
)
from alita.permissions import Perm

router = APIRouter(prefix="/api/v1", tags=["review"])

SEVERITY_RANK = {"high": 3, "medium": 2, "low": 1}
# Report-side signals are found in the document, not in a viva clip.
REPORT_CODES = {
    "generic_language",
    "instruction_text",
    "keyword_lists",
    "hidden_text",
    "short_submission",
    "unsourced_figures",
    "identical_file",
    "similar_to_classmate",
}
LABELS = {
    "check_code_not_heard": "Check code not heard",
    "video_static": "Picture barely changes",
    "face_not_visible": "Face not visible",
    "no_speech_detected": "No speech detected",
    "long_delay_before_answer": "Long gap before answering",
    "transcript_from_browser": "Transcript from browser",
    "typed_fallback": "Typed, not recorded",
    "thin_viva_answers": "Thin viva answers",
    "read_from_report": "Answer read from report",
    "viva_ungrounded": "Viva not grounded in report",
    "viva_restarted": "Viva restarted after resubmission",
    "ownership_low_confidence": "Ownership unclear",
    "identical_file": "Identical file to a classmate",
    "similar_to_classmate": "Similar to a classmate",
    "hidden_text": "Hidden text in document",
    "instruction_text": "Instructions aimed at the grader",
    "keyword_lists": "Framework name lists",
    "generic_language": "Generic language",
    "short_submission": "Short submission",
    "unsourced_figures": "Unsourced figures",
}
WAITING = {"submitted", "processing", "viva_pending", "viva_in_progress"}


def turn_codes(turn: InterviewTurn) -> set[str]:
    """Signal codes that point at this answer clip."""
    meta = turn.meta or {}
    analysis = meta.get("analysis") or {}
    media = meta.get("media") or {}
    codes = set(analysis.get("flags") or []) | set(media.get("flags") or [])
    if analysis.get("thin"):
        codes.add("thin_viva_answers")
    if "ungrounded" in codes:
        codes.add("viva_ungrounded")
    if media.get("mode") == "typed" and not typed_by_accommodation(media):
        codes.add("typed_fallback")
    return codes


def _reasons(db: DbSession, sub: Submission, assignment: Assignment) -> dict[str, Any]:
    run = services.latest_run(db, sub.id)
    if run is None:
        return {"run": None, "reasons": [], "turns": []}
    turns: list[InterviewTurn] = []
    if run.interview_id:
        turns = [
            t
            for t in services.interview_turns(db, run.interview_id)
            if t.speaker == "student"
        ]
    by_code: dict[str, list[int]] = {}
    for t in turns:
        for code in turn_codes(t):
            by_code.setdefault(code, []).append(t.sequence)
    reasons: list[dict[str, Any]] = []
    for flag in (run.integrity or {}).get("flags", []):
        code = flag.get("code", "")
        if code == "viva_pending":
            continue
        reasons.append(
            {
                "code": code,
                "label": LABELS.get(code, code.replace("_", " ")),
                "severity": flag.get("severity", "low"),
                "message": flag.get("message", ""),
                "target": "report" if code in REPORT_CODES else "viva",
                "turns": by_code.get(code, []),
            }
        )
    owner = db.execute(
        select(CriterionRecommendation.confidence)
        .join(
            RubricCriterion, RubricCriterion.id == CriterionRecommendation.criterion_id
        )
        .where(
            CriterionRecommendation.evaluation_run_id == run.id,
            RubricCriterion.key == "originality_ownership",
        )
    ).scalar()
    if owner == "low":
        reasons.append(
            {
                "code": "ownership_low_confidence",
                "label": LABELS["ownership_low_confidence"],
                "severity": "medium",
                "message": "The AI has low confidence the student owns this work.",
                "target": "viva",
                "turns": [],
            }
        )
    reasons.sort(key=lambda r: -SEVERITY_RANK.get(r["severity"], 0))
    return {"run": run, "reasons": reasons, "turns": turns}


@router.get("/review-queue")
def review_queue(
    db: DbSession,
    principal: Annotated[Principal, Depends(require(Perm.SUBMISSION_REVIEW))],
    assignment_id: Annotated[uuid.UUID | None, Query()] = None,
    sort: Annotated[Literal["priority", "viva_flags"], Query()] = "priority",
) -> dict[str, Any]:
    courses = services.course_ids_for(db, principal, "faculty")
    stmt = select(Assignment).where(
        Assignment.institution_id == principal.institution_id,
        Assignment.course_id.in_(courses),
    )
    if assignment_id is not None:
        stmt = stmt.where(Assignment.id == assignment_id)
    assignments = {a.id: a for a in db.scalars(stmt)}
    subs = list(
        db.scalars(
            select(Submission).where(
                Submission.institution_id == principal.institution_id,
                Submission.assignment_id.in_(list(assignments)),
                Submission.status != "released",
            )
        )
    )
    names = {
        u.id: u.display_name
        for u in db.scalars(
            select(User).where(User.id.in_([s.student_id for s in subs]))
        )
    }
    infos = {sub.id: _reasons(db, sub, assignments[sub.assignment_id]) for sub in subs}
    # Answer-level viva signals (and audited refusals of replayed or
    # pre-recorded clips), counted from stored data in one extra query.
    flags = viva_review.flags_by_interview(
        db,
        principal.institution_id,
        {
            info["run"].interview_id: info["turns"]
            for info in infos.values()
            if info["run"] is not None and info["run"].interview_id
        },
    )
    # AI totals stay off calibration submissions the viewer could still mark
    # blind; opening the review page is what records that they saw them.
    still_blind = calibration.blind_markable(db, principal, list(assignments))
    needs_look, ready, waiting = [], [], []
    for sub in subs:
        a = assignments[sub.assignment_id]
        info = infos[sub.id]
        run = info["run"]
        reasons = info["reasons"]
        viva = flags.get(run.interview_id, []) if run and run.interview_id else []
        row = {
            "submission_id": str(sub.id),
            "student": names.get(sub.student_id, "Student"),
            "assignment": {"id": str(a.id), "title": a.title},
            "status": sub.status,
            "updated_at": serializers.iso(sub.updated_at),
            "ai_total": run.total_recommended
            if run and sub.id not in still_blind
            else None,
            "max_total": run.max_total if run else None,
            "with_viva": bool(run and run.interview_id),
            "risk": (run.integrity or {}).get("risk") if run else None,
            "reasons": reasons,
            "priority": sum(SEVERITY_RANK.get(r["severity"], 0) for r in reasons),
            "viva_flags": len(viva),
            "viva_flag_summary": viva_review.summary(viva),
        }
        if sub.status in WAITING or run is None:
            waiting.append(row)
        elif any(r["severity"] in ("medium", "high") for r in reasons):
            needs_look.append(row)
        else:
            ready.append(row)
    needs_look.sort(key=lambda r: (-r["priority"], r["updated_at"]))
    ready.sort(key=lambda r: r["updated_at"])
    waiting.sort(key=lambda r: r["updated_at"])
    reviewable = needs_look + ready
    if sort == "viva_flags":
        # "Most flagged first": one review order across both groups, so a
        # clip-heavy case is not hidden under "ready" by low severities.
        # Stable sort keeps the priority order among equal counts.
        reviewable.sort(key=lambda r: -r["viva_flags"])
        for group in (needs_look, ready, waiting):
            group.sort(key=lambda r: -r["viva_flags"])
    return {
        "needs_look": needs_look,
        "ready": ready,
        "waiting_on_student": waiting,
        "sort": sort,
        # Review order for "next in queue": flagged first, then clean ones.
        "order": [r["submission_id"] for r in reviewable],
    }
