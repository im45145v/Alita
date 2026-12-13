import uuid
from collections import Counter, defaultdict
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from alita import audit, calibration, serializers, services
from alita.ai.templates import ASSIGNMENT_KINDS, CREATIVITY_CRITERION, TEMPLATES
from alita.deps import CurrentPrincipal, DbSession, Principal, require
from alita.models import Assignment, OrgUnit, Submission, UnitMembership, User
from alita.permissions import Perm

router = APIRouter(prefix="/api/v1", tags=["assignments"])


class CriterionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str | None = Field(default=None, max_length=60)
    name: str = Field(min_length=2, max_length=200)
    description: str = Field(default="", max_length=2000)
    max_marks: float = Field(gt=0, le=1000)
    evidence_source: Literal["document", "viva", "both"] = "document"
    descriptors: dict[str, str] = Field(default_factory=dict)
    signals: list[str] = Field(default_factory=list, max_length=60)


class AssignmentCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    course_id: uuid.UUID
    title: str = Field(min_length=3, max_length=200)
    kind: str = Field(default="term_project")
    brief: str = Field(default="", max_length=10000)
    due_at: datetime | None = None
    viva_required: bool = True
    viva_question_count: int = Field(default=6, ge=3, le=12)
    # "video_or_typed" (default): typed fallback allowed but flagged.
    # "video_only": typed answers are refused for this assessment.
    viva_mode: Literal["video_or_typed", "video_only"] = "video_or_typed"
    template_code: str | None = "mba_term_project"
    criteria: list[CriterionBody] | None = Field(default=None, max_length=12)


class RubricUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    criteria: list[CriterionBody] = Field(min_length=1, max_length=12)


def _rid(request: Request) -> str | None:
    return getattr(request.state, "request_id", None)


_CATALOG_CRITERION_FIELDS = (
    "key",
    "name",
    "description",
    "max_marks",
    "evidence_source",
    "descriptors",
)
# Marks an optional criterion starts with when added in the rubric editor,
# the same as "+ Add criterion". Faculty adjust it like any other row.
OPTIONAL_CRITERION_DEFAULT_MARKS = 10


def _catalog_criterion(c: dict[str, Any]) -> dict[str, Any]:
    return {k: c[k] for k in _CATALOG_CRITERION_FIELDS}


@router.get("/catalog")
def catalog(principal: CurrentPrincipal) -> dict[str, Any]:
    return {
        "kinds": ASSIGNMENT_KINDS,
        "templates": [
            {
                "code": t["code"],
                "name": t["name"],
                "description": t["description"],
                "kinds": t["kinds"],
                "criteria": [_catalog_criterion(c) for c in t["criteria"]],
            }
            for t in TEMPLATES.values()
        ],
        # Criteria faculty can add to any rubric in one click; not part of a
        # template, so template weights are unchanged.
        "optional_criteria": [
            _catalog_criterion(
                {"max_marks": OPTIONAL_CRITERION_DEFAULT_MARKS, **CREATIVITY_CRITERION}
            )
        ],
    }


@router.get("/courses")
def courses(principal: CurrentPrincipal, db: DbSession) -> list[dict[str, Any]]:
    stmt = select(OrgUnit).where(
        OrgUnit.institution_id == principal.institution_id, OrgUnit.kind == "course"
    )
    if not principal.can(Perm.ASSIGNMENT_VIEW_ALL):
        ids = services.course_ids_for(
            db, principal, "faculty"
        ) | services.course_ids_for(db, principal, "student")
        stmt = stmt.where(OrgUnit.id.in_(ids))
    return [serializers.course(db, u) for u in db.scalars(stmt.order_by(OrgUnit.code))]


@router.get("/assignments")
def list_assignments(
    principal: CurrentPrincipal, db: DbSession
) -> list[dict[str, Any]]:
    stmt = select(Assignment).where(
        Assignment.institution_id == principal.institution_id
    )
    faculty_courses = services.course_ids_for(db, principal, "faculty")
    student_courses = services.course_ids_for(db, principal, "student")
    if principal.can(Perm.ASSIGNMENT_VIEW_ALL):
        pass
    elif principal.can(Perm.ASSIGNMENT_MANAGE):
        stmt = stmt.where(Assignment.course_id.in_(faculty_courses))
    elif principal.can(Perm.ASSIGNMENT_VIEW_ENROLLED):
        stmt = stmt.where(
            Assignment.course_id.in_(student_courses),
            Assignment.status.in_(["published", "closed"]),
        )
    else:
        return []
    out = []
    for a in db.scalars(stmt.order_by(Assignment.created_at.desc())):
        item = serializers.assignment(db, a)
        subs = list(
            db.scalars(select(Submission).where(Submission.assignment_id == a.id))
        )
        if principal.can(Perm.ASSIGNMENT_VIEW_ENROLLED) and not principal.can(
            Perm.SUBMISSION_REVIEW
        ):
            mine = next((s for s in subs if s.student_id == principal.user_id), None)
            item["my_submission"] = (
                serializers.submission_summary(db, mine) if mine else None
            )
        else:
            counts = Counter(s.status for s in subs)
            enrolled = len(
                set(
                    db.scalars(
                        select(User.id)
                        .join(
                            UnitMembership,
                            UnitMembership.user_id == User.id,
                        )
                        .where(
                            UnitMembership.unit_id == a.course_id,
                            UnitMembership.role == "student",
                        )
                    )
                )
            )
            item["stats"] = {
                "enrolled": enrolled,
                "submitted": len(subs),
                "viva_pending": counts["viva_pending"] + counts["viva_in_progress"],
                "to_review": counts["under_review"],
                "released": counts["released"],
            }
        out.append(item)
    return out


@router.post("/assignments", status_code=status.HTTP_201_CREATED)
def create_assignment(
    body: AssignmentCreate,
    request: Request,
    db: DbSession,
    principal: Annotated[Principal, Depends(require(Perm.ASSIGNMENT_CREATE))],
) -> dict[str, Any]:
    services.get_course(db, principal, body.course_id)
    if body.course_id not in services.course_ids_for(db, principal, "faculty"):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "You do not teach this course")
    if body.kind not in ASSIGNMENT_KINDS:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Unknown assignment kind"
        )
    if body.criteria:
        criteria = [c.model_dump() for c in body.criteria]
    else:
        criteria = services.template_criteria(body.template_code or "mba_term_project")
    assignment = Assignment(
        institution_id=principal.institution_id,
        course_id=body.course_id,
        created_by=principal.user_id,
        title=body.title.strip(),
        kind=body.kind,
        brief=body.brief,
        due_at=body.due_at,
        viva_required=body.viva_required,
        viva_question_count=body.viva_question_count,
        settings={"viva_mode": body.viva_mode},
        status="draft",
    )
    db.add(assignment)
    db.flush()
    rubric = services.write_rubric(
        db, principal, assignment, criteria, body.template_code
    )
    audit.record(
        db,
        institution_id=principal.institution_id,
        actor_id=principal.user_id,
        action="assignment.created",
        target_type="assignment",
        target_id=assignment.id,
        request_id=_rid(request),
        details={"rubric_version": rubric.version, "template": body.template_code},
    )
    db.commit()
    return assignment_detail(assignment.id, principal, db)


@router.get("/assignments/{assignment_id}")
def assignment_detail(
    assignment_id: uuid.UUID, principal: CurrentPrincipal, db: DbSession
) -> dict[str, Any]:
    assignment, viewer = services.load_assignment(db, principal, assignment_id)
    data = serializers.assignment(db, assignment)
    data["viewer"] = viewer
    published = services.latest_rubric(db, assignment.id, published_only=True)
    data["rubric"] = serializers.rubric(db, published)
    if viewer != "student":
        latest = services.latest_rubric(db, assignment.id)
        data["draft_rubric"] = (
            serializers.rubric(db, latest)
            if latest and latest.status == "draft"
            else None
        )
    else:
        mine = db.scalar(
            select(Submission).where(
                Submission.assignment_id == assignment.id,
                Submission.student_id == principal.user_id,
            )
        )
        data["my_submission"] = (
            serializers.submission_summary(db, mine) if mine else None
        )
    return data


@router.put("/assignments/{assignment_id}/rubric")
def update_rubric(
    assignment_id: uuid.UUID,
    body: RubricUpdate,
    request: Request,
    principal: CurrentPrincipal,
    db: DbSession,
) -> dict[str, Any]:
    assignment, viewer = services.load_assignment(db, principal, assignment_id)
    services.require_faculty(viewer)
    rubric = services.write_rubric(
        db, principal, assignment, [c.model_dump() for c in body.criteria], None
    )
    audit.record(
        db,
        institution_id=principal.institution_id,
        actor_id=principal.user_id,
        action="rubric.drafted",
        target_type="rubric_version",
        target_id=rubric.id,
        request_id=_rid(request),
        details={"version": rubric.version},
    )
    db.commit()
    return assignment_detail(assignment_id, principal, db)


@router.post("/assignments/{assignment_id}/publish")
def publish_assignment(
    assignment_id: uuid.UUID,
    request: Request,
    principal: CurrentPrincipal,
    db: DbSession,
) -> dict[str, Any]:
    assignment, viewer = services.load_assignment(db, principal, assignment_id)
    services.require_faculty(viewer)
    if not principal.can(Perm.RUBRIC_PUBLISH):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not permitted")
    latest = services.latest_rubric(db, assignment.id)
    if latest is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Add a rubric first")
    if latest.status == "draft":
        services.publish_rubric(db, latest)
        audit.record(
            db,
            institution_id=principal.institution_id,
            actor_id=principal.user_id,
            action="rubric.published",
            target_type="rubric_version",
            target_id=latest.id,
            request_id=_rid(request),
            details={"version": latest.version, "content_hash": latest.content_hash},
        )
    if assignment.status == "draft":
        assignment.status = "published"
        assignment.published_at = services.now()
        audit.record(
            db,
            institution_id=principal.institution_id,
            actor_id=principal.user_id,
            action="assignment.published",
            target_type="assignment",
            target_id=assignment.id,
            request_id=_rid(request),
        )
    db.commit()
    return assignment_detail(assignment_id, principal, db)


@router.post("/assignments/{assignment_id}/close")
def close_assignment(
    assignment_id: uuid.UUID,
    request: Request,
    principal: CurrentPrincipal,
    db: DbSession,
) -> dict[str, Any]:
    assignment, viewer = services.load_assignment(db, principal, assignment_id)
    services.require_faculty(viewer)
    assignment.status = "closed"
    audit.record(
        db,
        institution_id=principal.institution_id,
        actor_id=principal.user_id,
        action="assignment.closed",
        target_type="assignment",
        target_id=assignment.id,
        request_id=_rid(request),
    )
    db.commit()
    return assignment_detail(assignment_id, principal, db)


@router.get("/assignments/{assignment_id}/submissions")
def assignment_submissions(
    assignment_id: uuid.UUID, principal: CurrentPrincipal, db: DbSession
) -> list[dict[str, Any]]:
    assignment, viewer = services.load_assignment(db, principal, assignment_id)
    if viewer == "student":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not permitted")
    students = db.execute(
        select(User)
        .join(UnitMembership, UnitMembership.user_id == User.id)
        .where(
            UnitMembership.unit_id == assignment.course_id,
            UnitMembership.role == "student",
        )
        .order_by(User.display_name)
    ).scalars()
    subs = {
        s.student_id: s
        for s in db.scalars(
            select(Submission).where(Submission.assignment_id == assignment.id)
        )
    }
    # AI totals stay off calibration submissions the viewer could still mark
    # blind; opening the review page is what records that they saw them.
    still_blind = calibration.blind_markable(db, principal, [assignment.id])
    rows = []
    for student in students:
        sub = subs.get(student.id)
        row: dict[str, Any] = {
            "student": {
                "id": str(student.id),
                "name": student.display_name,
                "email": student.email,
            },
            "submission": serializers.submission_summary(db, sub) if sub else None,
        }
        if sub:
            run = services.latest_run(db, sub.id)
            res = services.result_for(db, sub.id)
            row["ai_total"] = (
                run.total_recommended if run and sub.id not in still_blind else None
            )
            row["max_total"] = run.max_total if run else None
            row["risk"] = (run.integrity or {}).get("risk") if run else None
            row["with_viva"] = bool(run and run.interview_id)
            row["final_total"] = res.total_marks if res else None
            row["grade"] = res.grade if res else None
        rows.append(row)
    return rows


AI_WITHHELD = (
    "The AI's average marks and score distribution are hidden while you still "
    "have calibration items to mark blind in this view, so they cannot anchor "
    "your blind marks. They show once your blind marks are in, and "
    "seeing them then makes those blind marks final."
)


@router.get("/assignments/{assignment_id}/analytics")
def assignment_analytics(
    assignment_id: uuid.UUID,
    request: Request,
    principal: CurrentPrincipal,
    db: DbSession,
) -> dict[str, Any]:
    assignment, viewer = services.load_assignment(db, principal, assignment_id)
    if viewer == "student":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not permitted")
    gate = calibration.blind_gate(db, principal, [assignment.id])
    if gate.to_mark:
        return cohort_analytics(db, [assignment], to_mark=gate.to_mark)
    if calibration.note_seen(
        db, principal, gate.markable, getattr(request.state, "request_id", None)
    ):
        db.commit()
    return cohort_analytics(db, [assignment])


def cohort_analytics(
    db: DbSession, assignments: list[Assignment], *, to_mark: int = 0
) -> dict[str, Any]:
    """Cohort figures for these assessments. ``to_mark`` > 0 means the
    viewer still has that many calibration items to mark blind here (see
    ``calibration.BlindGate``): figures built from the AI's marks (average
    AI mark, per-criterion averages, the score distribution) are left out.
    Faculty decision figures, released results and integrity counts stay."""
    withheld = to_mark > 0
    per_criterion: dict[str, list[float]] = defaultdict(list)
    risks: Counter[str] = Counter()
    flags: Counter[str] = Counter()
    totals: list[float] = []
    finals: list[float] = []
    overrides = 0
    decisions_total = 0
    grades: Counter[str] = Counter()
    for assignment in assignments:
        for sub in db.scalars(
            select(Submission).where(Submission.assignment_id == assignment.id)
        ):
            run = services.latest_run(db, sub.id)
            if run is None:
                continue
            risks[(run.integrity or {}).get("risk", "low")] += 1
            for f in (run.integrity or {}).get("flags", []):
                flags[f["code"]] += 1
            if run.max_total:
                totals.append(100 * run.total_recommended / run.max_total)
            if not withheld:
                for view in serializers.run(db, run)["recommendations"]:
                    per_criterion[view["criterion_name"]].append(
                        100 * view["recommended_marks"] / view["max_marks"]
                    )
            for decision in services.latest_decisions(db, sub.id).values():
                decisions_total += 1
                if abs(decision.final_marks - decision.ai_marks) > 1e-9:
                    overrides += 1
            res = services.result_for(db, sub.id)
            if res is not None and res.max_marks:
                finals.append(100 * res.total_marks / res.max_marks)
                grades[res.grade] += 1

    def avg(xs: list[float]) -> float | None:
        return round(sum(xs) / len(xs), 1) if xs else None

    return {
        "evaluated": len(totals),
        "ai_withheld": withheld,
        "ai_withheld_reason": AI_WITHHELD if withheld else None,
        "to_mark": to_mark,
        "avg_ai_percent": None if withheld else avg(totals),
        "avg_final_percent": avg(finals),
        "criteria": [
            {"name": name, "avg_percent": avg(values), "n": len(values)}
            for name, values in per_criterion.items()
        ],
        "risk": dict(risks),
        "flags": dict(flags),
        "override_rate": round(overrides / decisions_total, 2)
        if decisions_total
        else None,
        "grades": dict(grades),
        "distribution": [] if withheld else _histogram(totals),
    }


def _histogram(values: list[float]) -> list[dict[str, Any]]:
    buckets = [(0, 40), (40, 55), (55, 65), (65, 75), (75, 85), (85, 101)]
    return [
        {
            "label": f"{lo}–{min(hi, 100)}%",
            "count": sum(1 for v in values if lo <= v < hi),
        }
        for lo, hi in buckets
    ]
