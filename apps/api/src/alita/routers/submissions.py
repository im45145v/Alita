import uuid
from typing import Annotated, Any

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from alita import accommodations, audit, calibration, serializers, services
from alita.ai.provider import get_engine as get_ai
from alita.config import settings
from alita.deps import CurrentPrincipal, DbSession, not_found
from alita.models import (
    Document,
    EvaluationRun,
    Interview,
    Result,
    ScoreDecision,
    SubmissionVersion,
)
from alita.permissions import Perm
from alita.storage import get_store

router = APIRouter(prefix="/api/v1", tags=["submissions"])


def _rid(request: Request) -> str | None:
    return getattr(request.state, "request_id", None)


@router.post("/assignments/{assignment_id}/submissions", status_code=201)
async def submit(
    assignment_id: uuid.UUID,
    request: Request,
    principal: CurrentPrincipal,
    db: DbSession,
    files: Annotated[list[UploadFile], File()],
    note: Annotated[str, Form()] = "",
) -> dict[str, Any]:
    if not principal.can(Perm.SUBMISSION_CREATE_OWN):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only students submit")
    assignment, viewer = services.load_assignment(db, principal, assignment_id)
    if viewer != "student":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only enrolled students submit")
    max_bytes = settings.max_upload_mb * 1024 * 1024
    uploaded = []
    for f in files:
        data = await f.read(max_bytes + 1)
        uploaded.append(
            services.UploadedFile(
                filename=f.filename or "upload",
                content_type=f.content_type or "application/octet-stream",
                data=data,
            )
        )
    submission = services.ingest_submission(
        db,
        principal,
        assignment,
        uploaded,
        note,
        get_store(),
        get_ai(),
        max_bytes,
        _rid(request),
    )
    db.commit()
    return get_submission(submission.id, principal, db)


@router.get("/submissions/{submission_id}")
def get_submission(
    submission_id: uuid.UUID, principal: CurrentPrincipal, db: DbSession
) -> dict[str, Any]:
    submission, assignment, viewer = services.load_submission(
        db, principal, submission_id
    )
    version = services.current_version(db, submission)
    documents = list(
        db.scalars(select(Document).where(Document.submission_version_id == version.id))
    )
    interview = db.scalar(
        select(Interview)
        .where(
            Interview.submission_id == submission.id, Interview.state != "superseded"
        )
        .order_by(Interview.started_at.desc())
        .limit(1)
    )
    staff = viewer != "student"
    data: dict[str, Any] = {
        **serializers.submission_summary(db, submission),
        "viewer": viewer,
        "assignment": serializers.assignment(db, assignment),
        "student": {
            "id": str(submission.student_id),
            "name": services.display_name(db, submission.student_id),
        },
        "note": version.student_note,
        "documents": [serializers.document(d) for d in documents],
        "interview": serializers.interview(db, interview, include_analysis=staff)
        if interview
        else None,
        "result": serializers.result(services.result_for(db, submission.id)),
    }
    # Viva accommodations for this student in this course. The student sees
    # only what applies to them; the staff note is for staff only.
    accommodation = accommodations.for_student(
        db, submission.institution_id, assignment.course_id, submission.student_id
    )
    data["accommodation"] = (
        accommodations.staff_view(accommodation)
        if staff
        else accommodations.student_view(accommodation)
    )
    if staff:
        # AI recommendations are staff-only until a human releases a result.
        run = services.latest_run(db, submission.id)
        data["profile"] = version.project_profile
        data["evaluation"] = serializers.run(db, run) if run else None
        data["engine"] = {"name": get_ai().name, "label": get_ai().label}
        data["chunks"] = [
            {"id": str(c.id), "locator": c.locator, "text": c.text}
            for c in services.version_chunks(db, version)
        ]
        decisions = services.latest_decisions(db, submission.id)
        data["decisions"] = {
            str(k): {
                "final_marks": d.final_marks,
                "ai_marks": d.ai_marks,
                "reason": d.reason,
                "reviewer": services.display_name(db, d.reviewer_id),
                "created_at": serializers.iso(d.created_at),
            }
            for k, d in decisions.items()
        }
        data["history"] = [
            {
                "id": str(r.id),
                "total": r.total_recommended,
                "max": r.max_total,
                "with_viva": r.interview_id is not None,
                "created_at": serializers.iso(r.created_at),
                "model": r.model,
            }
            for r in db.scalars(
                select(EvaluationRun)
                .where(EvaluationRun.submission_id == submission.id)
                .order_by(EvaluationRun.created_at.desc())
            )
        ]
        data["versions"] = [
            {"version": v.version, "created_at": serializers.iso(v.created_at)}
            for v in db.scalars(
                select(SubmissionVersion)
                .where(SubmissionVersion.submission_id == submission.id)
                .order_by(SubmissionVersion.version)
            )
        ]
        # Course faculty now know the AI's marks: if this submission is in a
        # blind calibration set, they can no longer mark it blind.
        if (
            viewer == "faculty"
            and run is not None
            and calibration.note_ai_marks_seen(
                db, principal.institution_id, principal.user_id, submission.id, None
            )
        ):
            db.commit()
    return data


@router.post("/submissions/{submission_id}/evaluate")
def re_evaluate(
    submission_id: uuid.UUID,
    request: Request,
    principal: CurrentPrincipal,
    db: DbSession,
) -> dict[str, Any]:
    submission, assignment, viewer = services.load_submission(
        db, principal, submission_id
    )
    services.require_faculty(viewer)
    if submission.status == "released":
        raise HTTPException(status.HTTP_409_CONFLICT, "Result already released")
    interview = services.latest_completed_interview(db, submission)
    services.run_evaluation(
        db,
        submission,
        assignment,
        get_ai(),
        interview,
        principal.user_id,
        _rid(request),
    )
    db.commit()
    return get_submission(submission_id, principal, db)


class DecisionItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    criterion_id: uuid.UUID
    final_marks: float = Field(ge=0)
    reason: str = Field(default="", max_length=2000)


class DecisionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decisions: list[DecisionItem] = Field(min_length=1, max_length=20)


@router.post("/submissions/{submission_id}/decisions")
def record_decisions(
    submission_id: uuid.UUID,
    body: DecisionBody,
    request: Request,
    principal: CurrentPrincipal,
    db: DbSession,
) -> dict[str, Any]:
    submission, _, viewer = services.load_submission(db, principal, submission_id)
    services.require_faculty(viewer)
    if not principal.can(Perm.EVALUATION_OVERRIDE):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not permitted")
    if submission.status == "released":
        raise HTTPException(status.HTTP_409_CONFLICT, "Result already released")
    run = services.latest_run(db, submission.id)
    if run is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "No evaluation yet")
    recs = {r.criterion_id: r for r in services.recommendations(db, run.id)}
    for item in body.decisions:
        rec = recs.get(item.criterion_id)
        if rec is None:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT, "Unknown criterion"
            )
        if item.final_marks > rec.max_marks:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "Marks exceed the criterion maximum",
            )
        changed = abs(item.final_marks - rec.recommended_marks) > 1e-9
        if changed and len(item.reason.strip()) < 5:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "A reason is required when overriding the AI recommendation",
            )
        db.add(
            ScoreDecision(
                institution_id=principal.institution_id,
                submission_id=submission.id,
                criterion_id=item.criterion_id,
                evaluation_run_id=run.id,
                reviewer_id=principal.user_id,
                ai_marks=rec.recommended_marks,
                final_marks=item.final_marks,
                reason=item.reason.strip(),
            )
        )
        audit.record(
            db,
            institution_id=principal.institution_id,
            actor_id=principal.user_id,
            action="evaluation.overridden" if changed else "evaluation.accepted",
            target_type="submission",
            target_id=submission.id,
            request_id=_rid(request),
            details={
                "criterion_id": str(item.criterion_id),
                "ai_marks": rec.recommended_marks,
                "final_marks": item.final_marks,
            },
        )
    db.commit()
    return get_submission(submission_id, principal, db)


class ReleaseBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    feedback: str = Field(default="", max_length=5000)
    allow_without_viva: bool = False


@router.post("/submissions/{submission_id}/release")
def release(
    submission_id: uuid.UUID,
    body: ReleaseBody,
    request: Request,
    principal: CurrentPrincipal,
    db: DbSession,
) -> dict[str, Any]:
    submission, assignment, viewer = services.load_submission(
        db, principal, submission_id
    )
    services.require_faculty(viewer)
    if not principal.can(Perm.RESULT_RELEASE):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not permitted")
    if services.result_for(db, submission.id) is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Already released")
    run = services.latest_run(db, submission.id)
    if run is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "No evaluation yet")
    if (
        assignment.viva_required
        and run.interview_id is None
        and not body.allow_without_viva
    ):
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Viva not completed. Confirm release without viva to proceed.",
        )
    view = serializers.run(db, run)
    decisions = services.latest_decisions(db, submission.id)
    breakdown = []
    for rec in view["recommendations"]:
        decision = decisions.get(uuid.UUID(rec["criterion_id"]))
        final = decision.final_marks if decision else rec["recommended_marks"]
        breakdown.append(
            {
                "criterion_id": rec["criterion_id"],
                "criterion": rec["criterion_name"],
                "marks": final,
                "max_marks": rec["max_marks"],
                "level": rec["level"],
                "faculty_note": decision.reason if decision else "",
            }
        )
    total = sum(b["marks"] for b in breakdown)
    max_total = sum(b["max_marks"] for b in breakdown)
    grade = services.grade_for(100 * total / max_total if max_total else 0)
    db.add(
        Result(
            institution_id=principal.institution_id,
            submission_id=submission.id,
            evaluation_run_id=run.id,
            total_marks=total,
            max_marks=max_total,
            grade=grade,
            breakdown=breakdown,
            feedback=body.feedback.strip(),
            released_by=principal.user_id,
        )
    )
    submission.status = "released"
    audit.record(
        db,
        institution_id=principal.institution_id,
        actor_id=principal.user_id,
        action="result.released",
        target_type="submission",
        target_id=submission.id,
        request_id=_rid(request),
        details={
            "total": total,
            "max": max_total,
            "grade": grade,
            "ai_total": run.total_recommended,
            "overrides": sum(
                1 for d in decisions.values() if abs(d.final_marks - d.ai_marks) > 1e-9
            ),
            "without_viva": run.interview_id is None,
        },
    )
    db.commit()
    return get_submission(submission_id, principal, db)


# ---------------------------------------------------------------------------
# viva


class AnswerBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    content: str = Field(min_length=1, max_length=6000)
    fallback_reason: str = Field(default="not given", max_length=200)
    # The question being answered; stale or racing submissions are refused.
    question_sequence: int | None = None


@router.post("/submissions/{submission_id}/interview")
def start_interview(
    submission_id: uuid.UUID,
    request: Request,
    principal: CurrentPrincipal,
    db: DbSession,
) -> dict[str, Any]:
    submission, assignment, viewer = services.load_submission(
        db, principal, submission_id
    )
    if viewer != "student" or not principal.can(Perm.INTERVIEW_TAKE_OWN):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the submitting student")
    interview = services.start_or_resume_interview(
        db, principal, submission, assignment, get_ai(), _rid(request)
    )
    db.commit()
    return serializers.interview(db, interview, include_analysis=False)


@router.post("/interviews/{interview_id}/answers")
def answer(
    interview_id: uuid.UUID,
    body: AnswerBody,
    request: Request,
    principal: CurrentPrincipal,
    db: DbSession,
) -> dict[str, Any]:
    interview = services.lock_interview(db, interview_id)
    if (
        interview is None
        or interview.institution_id != principal.institution_id
        or interview.student_id != principal.user_id
    ):
        raise not_found()
    from alita.routers.viva_media import viva_mode

    # An accommodation set by course staff allows typed answers without a
    # reason, even on a video-only assessment. Looked up on the server.
    accommodation = accommodations.for_interview(db, interview)
    typed_ok = bool(accommodation and accommodation.typed_allowed)
    if viva_mode(db, interview) == "video_only" and not typed_ok:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "This assessment requires recorded video answers. If your camera "
            "or microphone cannot work, contact your faculty.",
        )
    from alita.routers.viva_media import STILL_PROCESSING
    from alita.viva_answers import processing

    if processing(interview) is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, STILL_PROCESSING)
    question = services.open_question(db, interview)
    if body.question_sequence is not None and (
        question is None or question.sequence != body.question_sequence
    ):
        raise HTTPException(
            status.HTTP_409_CONFLICT, "This question is no longer open; reload the viva"
        )
    media: dict[str, Any] = {
        "mode": "typed",
        "fallback_reason": body.fallback_reason.strip(),
    }
    snapshot = accommodations.applied(accommodation)
    if snapshot:
        media["accommodation"] = snapshot
        if typed_ok:
            media["fallback_reason"] = "accommodation"
            if question is not None:
                media.update(
                    accommodations.typed_answer_timing(
                        accommodation, question.created_at, services.now()
                    )
                )
    services.answer_interview(
        db,
        principal,
        interview,
        body.content.strip(),
        get_ai(),
        _rid(request),
        media=media,
    )
    db.commit()
    return serializers.interview(db, interview, include_analysis=False)
