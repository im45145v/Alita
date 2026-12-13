"""Blind calibration set for the AI agreement report.

Faculty normally decide with the AI's recommended marks on screen, so
agreement measured from those decisions is biased towards the AI. Course
faculty put some submissions of an assessment into a calibration set; any
faculty member of the course can then mark them per criterion on a page
that shows the work and the rubric but never the AI's marks, its evidence,
its integrity signals, faculty decisions or anyone else's blind marks.

Someone who has seen the AI's marks for a submission (a decision they
recorded, or its review page opened while it was in a set) cannot mark it
blind; see ``alita.calibration``.

Blind marks are evidence for calibration only. Nothing here touches
``score_decisions``, results or submission status, and no student endpoint
reads these tables.
"""

import secrets
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from alita import audit, calibration, serializers, services
from alita.deps import DbSession, Principal, not_found, require
from alita.models import (
    Assignment,
    BlindMark,
    CalibrationItem,
    CriterionRecommendation,
    EvaluationRun,
    InterviewTurn,
    RubricCriterion,
    Submission,
    SubmissionVersion,
)
from alita.permissions import Perm

router = APIRouter(prefix="/api/v1", tags=["calibration"])

MAX_SAMPLE = 50
NOT_BLIND = (
    "You have seen the AI's marks for this submission, on its review page or "
    "in a decision you recorded, so a mark from you would not be blind."
)


def _rid(request: Request) -> str | None:
    return getattr(request.state, "request_id", None)


def _course_assignment(
    db: DbSession, principal: Principal, assignment_id: uuid.UUID
) -> Assignment:
    """The assignment, if the caller teaches its course; otherwise 404."""
    assignment = db.get(Assignment, assignment_id)
    if (
        assignment is None
        or assignment.institution_id != principal.institution_id
        or assignment.course_id not in services.course_ids_for(db, principal, "faculty")
    ):
        raise not_found()
    return assignment


def _items(
    db: DbSession, institution_id: uuid.UUID, assignment_ids: list[uuid.UUID]
) -> list[CalibrationItem]:
    if not assignment_ids:
        return []
    return list(
        db.scalars(
            select(CalibrationItem)
            .where(
                CalibrationItem.institution_id == institution_id,
                CalibrationItem.assignment_id.in_(assignment_ids),
            )
            .order_by(CalibrationItem.created_at, CalibrationItem.id)
        )
    )


def _labels(items: list[CalibrationItem]) -> dict[uuid.UUID, str]:
    """ "Item 1", "Item 2", ... per assessment, in the order they were added.
    Student names stay off every calibration screen."""
    counts: dict[uuid.UUID, int] = {}
    labels: dict[uuid.UUID, str] = {}
    for item in items:
        counts[item.assignment_id] = counts.get(item.assignment_id, 0) + 1
        labels[item.id] = f"Item {counts[item.assignment_id]}"
    return labels


def _my_marks(
    db: DbSession,
    institution_id: uuid.UUID,
    user_id: uuid.UUID,
    item_ids: list[uuid.UUID],
) -> dict[uuid.UUID, dict[uuid.UUID, BlindMark]]:
    """This person's latest blind mark per item and criterion."""
    out: dict[uuid.UUID, dict[uuid.UUID, BlindMark]] = {}
    if not item_ids:
        return out
    for mark in db.scalars(
        select(BlindMark)
        .where(
            BlindMark.institution_id == institution_id,
            BlindMark.reviewer_id == user_id,
            BlindMark.calibration_item_id.in_(item_ids),
        )
        .order_by(BlindMark.created_at, BlindMark.id)
    ):
        out.setdefault(mark.calibration_item_id, {})[mark.criterion_id] = mark
    return out


def _latest_run(
    db: DbSession, institution_id: uuid.UUID, submission_id: uuid.UUID
) -> EvaluationRun | None:
    return db.scalar(
        select(EvaluationRun)
        .where(
            EvaluationRun.institution_id == institution_id,
            EvaluationRun.submission_id == submission_id,
        )
        .order_by(EvaluationRun.created_at.desc(), EvaluationRun.id.desc())
        .limit(1)
    )


def _with_runs(
    db: DbSession, institution_id: uuid.UUID, assignment_id: uuid.UUID
) -> set[uuid.UUID]:
    """Submissions of the assignment that have AI marks to compare with."""
    return set(
        db.scalars(
            select(Submission.id)
            .join(
                EvaluationRun,
                (EvaluationRun.submission_id == Submission.id)
                & (EvaluationRun.institution_id == institution_id),
            )
            .where(
                Submission.institution_id == institution_id,
                Submission.assignment_id == assignment_id,
            )
        )
    )


def _set_view(
    db: DbSession, principal: Principal, assignment: Assignment
) -> dict[str, Any]:
    iid = principal.institution_id
    items = _items(db, iid, [assignment.id])
    labels = _labels(items)
    markers: dict[uuid.UUID, int] = {}
    if items:
        for item_id, count in db.execute(
            select(
                BlindMark.calibration_item_id,
                func.count(func.distinct(BlindMark.reviewer_id)),
            )
            .where(
                BlindMark.institution_id == iid,
                BlindMark.calibration_item_id.in_([i.id for i in items]),
            )
            .group_by(BlindMark.calibration_item_id)
        ):
            markers[item_id] = int(count)
    in_set = {i.submission_id for i in items}
    candidates = _with_runs(db, iid, assignment.id) - in_set
    return {
        "assignment": {"id": str(assignment.id), "title": assignment.title},
        "items": [
            {
                "id": str(i.id),
                "label": labels[i.id],
                "how": i.how,
                "added_at": serializers.iso(i.created_at),
                "blind_markers": markers.get(i.id, 0),
            }
            for i in items
        ],
        "candidates": len(candidates),
        "max_sample": MAX_SAMPLE,
    }


@router.get("/assignments/{assignment_id}/calibration")
def calibration_set(
    assignment_id: uuid.UUID,
    db: DbSession,
    principal: Annotated[Principal, Depends(require(Perm.ASSIGNMENT_MANAGE))],
) -> dict[str, Any]:
    assignment = _course_assignment(db, principal, assignment_id)
    return _set_view(db, principal, assignment)


class AddItems(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sample_size: int | None = Field(default=None, ge=1, le=MAX_SAMPLE)
    submission_ids: list[uuid.UUID] | None = Field(
        default=None, min_length=1, max_length=MAX_SAMPLE
    )

    @model_validator(mode="after")
    def one_way(self) -> "AddItems":
        if (self.sample_size is None) == (self.submission_ids is None):
            raise ValueError("Give either sample_size or submission_ids")
        return self


@router.post("/assignments/{assignment_id}/calibration")
def add_to_calibration_set(
    assignment_id: uuid.UUID,
    body: AddItems,
    request: Request,
    db: DbSession,
    principal: Annotated[Principal, Depends(require(Perm.ASSIGNMENT_MANAGE))],
) -> dict[str, Any]:
    assignment = _course_assignment(db, principal, assignment_id)
    iid = principal.institution_id
    in_set = {i.submission_id for i in _items(db, iid, [assignment.id])}
    with_runs = _with_runs(db, iid, assignment.id)
    if body.submission_ids is not None:
        how = "picked"
        wanted = list(dict.fromkeys(body.submission_ids))
        if any(sid not in with_runs for sid in wanted):
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "Only submissions of this assessment that have AI marks can be added",
            )
        chosen = [sid for sid in wanted if sid not in in_set]
    else:
        how = "random"
        pool = sorted(with_runs - in_set)
        if not pool:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "No submissions with AI marks are left to add",
            )
        size = min(body.sample_size or 0, len(pool))
        chosen = secrets.SystemRandom().sample(pool, size)
    for sid in chosen:
        db.add(
            CalibrationItem(
                institution_id=iid,
                assignment_id=assignment.id,
                submission_id=sid,
                how=how,
                added_by=principal.user_id,
            )
        )
    audit.record(
        db,
        institution_id=iid,
        actor_id=principal.user_id,
        action="calibration.items_added",
        target_type="assignment",
        target_id=assignment.id,
        request_id=_rid(request),
        details={"how": how, "added": len(chosen)},
    )
    try:
        db.commit()
    except IntegrityError:
        # Someone else added one of these submissions at the same moment
        # (UNIQUE(submission_id)); nothing from this request was saved.
        db.rollback()
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "The calibration set changed while you were adding to it. "
            "Reload and try again.",
        ) from None
    return _set_view(db, principal, assignment)


@router.get("/calibration")
def my_calibration_items(
    db: DbSession,
    principal: Annotated[Principal, Depends(require(Perm.SUBMISSION_REVIEW))],
) -> dict[str, Any]:
    """Calibration items in the courses the caller teaches, with whether the
    caller has marked each one or can still mark it blind."""
    iid = principal.institution_id
    courses = services.course_ids_for(db, principal, "faculty")
    assignments = {
        a.id: a
        for a in db.scalars(
            select(Assignment).where(
                Assignment.institution_id == iid,
                Assignment.course_id.in_(courses),
            )
        )
    }
    items = _items(db, iid, list(assignments))
    labels = _labels(items)
    decided = calibration.not_blind_for(db, iid, principal.user_id)
    mine = _my_marks(db, iid, principal.user_id, [i.id for i in items])
    rows = []
    for item in items:
        marks = mine.get(item.id, {})
        a = assignments[item.assignment_id]
        rows.append(
            {
                "id": str(item.id),
                "label": labels[item.id],
                "assignment": {"id": str(a.id), "title": a.title},
                "marked": bool(marks),
                "marked_at": serializers.iso(max(m.created_at for m in marks.values()))
                if marks
                else None,
                "can_mark": item.submission_id not in decided,
            }
        )
    return {"items": rows}


def _load_item(
    db: DbSession, principal: Principal, item_id: uuid.UUID
) -> tuple[CalibrationItem, Assignment]:
    item = db.get(CalibrationItem, item_id)
    if item is None or item.institution_id != principal.institution_id:
        raise not_found()
    assignment = _course_assignment(db, principal, item.assignment_id)
    return item, assignment


@router.get("/calibration/{item_id}")
def blind_item(
    item_id: uuid.UUID,
    db: DbSession,
    principal: Annotated[Principal, Depends(require(Perm.SUBMISSION_REVIEW))],
) -> dict[str, Any]:
    """The work and the rubric, and only the caller's own blind marks.

    Deliberately leaves out: the AI's recommended marks, levels, rationale,
    evidence citations and integrity signals; faculty decisions; other
    faculty members' blind marks; the student's name; the viva's AI
    analysis and summary."""
    iid = principal.institution_id
    item, assignment = _load_item(db, principal, item_id)
    run = _latest_run(db, iid, item.submission_id)
    if run is None:  # every item was added with a run; runs are kept
        raise not_found()
    version = db.get(SubmissionVersion, run.submission_version_id)
    if version is None or version.institution_id != iid:
        raise not_found()
    criteria = list(
        db.scalars(
            select(RubricCriterion)
            .where(
                RubricCriterion.institution_id == iid,
                RubricCriterion.rubric_version_id == run.rubric_version_id,
            )
            .order_by(RubricCriterion.ordinal)
        )
    )
    turns: list[InterviewTurn] = []
    if run.interview_id:
        turns = list(
            db.scalars(
                select(InterviewTurn)
                .where(
                    InterviewTurn.institution_id == iid,
                    InterviewTurn.interview_id == run.interview_id,
                )
                .order_by(InterviewTurn.sequence)
            )
        )
    labels = _labels(_items(db, iid, [assignment.id]))
    mine = _my_marks(db, iid, principal.user_id, [item.id]).get(item.id, {})
    can_mark = item.submission_id not in calibration.not_blind_for(
        db, iid, principal.user_id
    )
    return {
        "id": str(item.id),
        "label": labels[item.id],
        "assignment": {
            "id": str(assignment.id),
            "title": assignment.title,
            "brief": assignment.brief,
        },
        "criteria": [
            {
                "id": str(c.id),
                "key": c.key,
                "name": c.name,
                "description": c.description,
                "max_marks": c.max_marks,
                "descriptors": c.descriptors,
            }
            for c in criteria
        ],
        "note": version.student_note,
        "report": [
            {"locator": c.locator, "text": c.text}
            for c in services.version_chunks(db, version)
        ],
        "viva": [
            {"sequence": t.sequence, "speaker": t.speaker, "content": t.content}
            for t in turns
        ],
        "my_marks": {str(cid): m.marks for cid, m in mine.items()},
        "marked_at": serializers.iso(max(m.created_at for m in mine.values()))
        if mine
        else None,
        "can_mark": can_mark,
        "blocked_reason": None if can_mark else NOT_BLIND,
    }


class MarkItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    criterion_id: uuid.UUID
    marks: float = Field(ge=0)


class MarkBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    marks: list[MarkItem] = Field(min_length=1, max_length=20)


@router.post("/calibration/{item_id}/marks")
def record_blind_marks(
    item_id: uuid.UUID,
    body: MarkBody,
    request: Request,
    db: DbSession,
    principal: Annotated[Principal, Depends(require(Perm.SUBMISSION_REVIEW))],
) -> dict[str, Any]:
    iid = principal.institution_id
    item, _ = _load_item(db, principal, item_id)
    if item.submission_id in calibration.not_blind_for(db, iid, principal.user_id):
        raise HTTPException(status.HTTP_409_CONFLICT, NOT_BLIND)
    run = _latest_run(db, iid, item.submission_id)
    if run is None:
        raise not_found()
    # Only criteria the AI marked in this run can be compared with it.
    criteria = {
        c.id: c
        for c in db.scalars(
            select(RubricCriterion)
            .join(
                CriterionRecommendation,
                (CriterionRecommendation.criterion_id == RubricCriterion.id)
                & (CriterionRecommendation.institution_id == iid),
            )
            .where(
                RubricCriterion.institution_id == iid,
                CriterionRecommendation.evaluation_run_id == run.id,
            )
        )
    }
    if len({m.criterion_id for m in body.marks}) != len(body.marks):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Each criterion can be marked once"
        )
    for m in body.marks:
        criterion = criteria.get(m.criterion_id)
        if criterion is None:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT, "Unknown criterion"
            )
        if m.marks > criterion.max_marks:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "Marks exceed the criterion maximum",
            )
        db.add(
            BlindMark(
                institution_id=iid,
                calibration_item_id=item.id,
                evaluation_run_id=run.id,
                criterion_id=m.criterion_id,
                reviewer_id=principal.user_id,
                marks=m.marks,
            )
        )
    audit.record(
        db,
        institution_id=iid,
        actor_id=principal.user_id,
        action="calibration.blind_marked",
        target_type="calibration_item",
        target_id=item.id,
        request_id=_rid(request),
        details={"criteria": len(body.marks), "evaluation_run_id": str(run.id)},
    )
    db.commit()
    return blind_item(item.id, db, principal)
