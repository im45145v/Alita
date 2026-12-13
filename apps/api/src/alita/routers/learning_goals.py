"""Programme learning goals, criterion mappings and the assurance-of-learning
report (accreditation evidence for AACSB / EQUIS / NBA).

Goals and mappings are managed with ``learning_goals.manage``; the report and
its CSV need ``analytics.institution``. Everyone in the institution can read
the active goals, so faculty see what their criteria evidence.
"""

import re
import uuid
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError

from alita import aol, audit, serializers
from alita.deps import CurrentPrincipal, DbSession, Principal, not_found, require
from alita.models import (
    Assignment,
    CriterionLearningGoal,
    LearningGoal,
    OrgUnit,
    Result,
    RubricCriterion,
    RubricVersion,
    Submission,
)
from alita.permissions import Perm

router = APIRouter(prefix="/api/v1", tags=["assurance of learning"])

Manager = Annotated[Principal, Depends(require(Perm.LEARNING_GOALS_MANAGE))]
Analyst = Annotated[Principal, Depends(require(Perm.ANALYTICS_INSTITUTION))]

_CODE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,19}$")


def _rid(request: Request) -> str | None:
    return getattr(request.state, "request_id", None)


def _check_code(value: str) -> str:
    value = value.strip()
    if not _CODE.match(value):
        raise ValueError(
            "Use up to 20 letters, digits, dots, dashes or underscores, "
            "starting with a letter or digit (for example LG2)."
        )
    return value


class GoalCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: str = Field(min_length=1, max_length=20)
    title: str = Field(min_length=2, max_length=200)
    description: str = Field(default="", max_length=2000)

    @field_validator("code")
    @classmethod
    def _valid_code(cls, value: str) -> str:
        return _check_code(value)


class GoalUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: str | None = Field(default=None, min_length=1, max_length=20)
    title: str | None = Field(default=None, min_length=2, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    active: bool | None = None

    @field_validator("code")
    @classmethod
    def _valid_code(cls, value: str | None) -> str | None:
        return None if value is None else _check_code(value)


class MappingUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    goal_ids: list[uuid.UUID] = Field(default_factory=list, max_length=20)


class ThresholdsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    meets_at: float = Field(gt=0, le=100)
    exceeds_at: float = Field(gt=0, le=100)


def _goal_view(goal: LearningGoal, mapped: int | None = None) -> dict[str, Any]:
    view: dict[str, Any] = {
        "id": str(goal.id),
        "code": goal.code,
        "title": goal.title,
        "description": goal.description,
        "active": goal.active,
    }
    if mapped is not None:
        view["mapped_criteria"] = mapped
    return view


def _load_goal(db: DbSession, principal: Principal, goal_id: uuid.UUID) -> LearningGoal:
    goal = db.scalar(
        select(LearningGoal).where(
            LearningGoal.id == goal_id,
            LearningGoal.institution_id == principal.institution_id,
        )
    )
    if goal is None:
        raise not_found()
    return goal


def _duplicate_code() -> HTTPException:
    return HTTPException(
        status.HTTP_409_CONFLICT, "Another learning goal already uses this code."
    )


@router.get("/learning-goals")
def list_goals(principal: CurrentPrincipal, db: DbSession) -> list[dict[str, Any]]:
    """Active goals for everyone; retired goals and mapping counts too for
    people who manage goals."""
    manager = principal.can(Perm.LEARNING_GOALS_MANAGE)
    stmt = select(LearningGoal).where(
        LearningGoal.institution_id == principal.institution_id
    )
    if not manager:
        stmt = stmt.where(LearningGoal.active.is_(True))
    goals = list(db.scalars(stmt.order_by(LearningGoal.code)))
    if not manager:
        return [_goal_view(g) for g in goals]
    counts = dict(
        db.execute(
            select(CriterionLearningGoal.goal_id, func.count())
            .where(CriterionLearningGoal.institution_id == principal.institution_id)
            .group_by(CriterionLearningGoal.goal_id)
        ).all()
    )
    return [_goal_view(g, counts.get(g.id, 0)) for g in goals]


@router.post("/admin/learning-goals", status_code=status.HTTP_201_CREATED)
def create_goal(
    body: GoalCreate, request: Request, db: DbSession, principal: Manager
) -> dict[str, Any]:
    goal = LearningGoal(
        institution_id=principal.institution_id,
        code=body.code,
        title=body.title.strip(),
        description=body.description.strip(),
        active=True,
    )
    db.add(goal)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise _duplicate_code() from exc
    audit.record(
        db,
        institution_id=principal.institution_id,
        actor_id=principal.user_id,
        action="learning_goal.created",
        target_type="learning_goal",
        target_id=goal.id,
        details={"code": goal.code},
        request_id=_rid(request),
    )
    db.commit()
    return _goal_view(goal, 0)


@router.patch("/admin/learning-goals/{goal_id}")
def update_goal(
    goal_id: uuid.UUID,
    body: GoalUpdate,
    request: Request,
    db: DbSession,
    principal: Manager,
) -> dict[str, Any]:
    goal = _load_goal(db, principal, goal_id)
    changed: dict[str, Any] = {}
    if body.code is not None and body.code != goal.code:
        changed["code"] = {"from": goal.code, "to": body.code}
        goal.code = body.code
    if body.title is not None and body.title.strip() != goal.title:
        goal.title = body.title.strip()
        changed["title"] = True
    if body.description is not None and body.description.strip() != goal.description:
        goal.description = body.description.strip()
        changed["description"] = True
    if body.active is not None and body.active != goal.active:
        goal.active = body.active
        changed["active"] = body.active
    if changed:
        goal.updated_at = datetime.now(UTC)
        try:
            db.flush()
        except IntegrityError as exc:
            db.rollback()
            raise _duplicate_code() from exc
        audit.record(
            db,
            institution_id=principal.institution_id,
            actor_id=principal.user_id,
            action="learning_goal.updated",
            target_type="learning_goal",
            target_id=goal.id,
            details={"code": goal.code, "changed": changed},
            request_id=_rid(request),
        )
        db.commit()
    mapped = db.scalar(
        select(func.count())
        .select_from(CriterionLearningGoal)
        .where(CriterionLearningGoal.goal_id == goal.id)
    )
    return _goal_view(goal, mapped or 0)


@router.get("/admin/learning-goals/mapping")
def mapping(db: DbSession, principal: Manager) -> list[dict[str, Any]]:
    """Every assessment's rubric versions and criteria with their goals."""
    iid = principal.institution_id
    assignments = list(
        db.execute(
            select(Assignment, OrgUnit)
            .join(OrgUnit, OrgUnit.id == Assignment.course_id)
            .where(Assignment.institution_id == iid)
            .order_by(OrgUnit.code, Assignment.title)
        ).all()
    )
    versions = list(
        db.scalars(
            select(RubricVersion)
            .where(RubricVersion.institution_id == iid)
            .order_by(RubricVersion.version.desc())
        )
    )
    criteria = list(
        db.scalars(
            select(RubricCriterion)
            .where(RubricCriterion.institution_id == iid)
            .order_by(RubricCriterion.ordinal)
        )
    )
    links: dict[uuid.UUID, list[str]] = {}
    for criterion_id, goal_id in db.execute(
        select(CriterionLearningGoal.criterion_id, CriterionLearningGoal.goal_id)
        .join(LearningGoal, LearningGoal.id == CriterionLearningGoal.goal_id)
        .where(CriterionLearningGoal.institution_id == iid)
        .order_by(LearningGoal.code)
    ):
        links.setdefault(criterion_id, []).append(str(goal_id))
    released = dict(
        db.execute(
            select(Submission.assignment_id, func.count())
            .join(Result, Result.submission_id == Submission.id)
            .where(Submission.institution_id == iid)
            .group_by(Submission.assignment_id)
        ).all()
    )
    by_version: dict[uuid.UUID, list[RubricCriterion]] = {}
    for c in criteria:
        by_version.setdefault(c.rubric_version_id, []).append(c)
    by_assignment: dict[uuid.UUID, list[RubricVersion]] = {}
    for v in versions:
        by_assignment.setdefault(v.assignment_id, []).append(v)
    return [
        {
            "id": str(a.id),
            "title": a.title,
            "status": a.status,
            "course": {"id": str(unit.id), "code": unit.code, "name": unit.name},
            "released_results": released.get(a.id, 0),
            "rubrics": [
                {
                    "id": str(v.id),
                    "version": v.version,
                    "status": v.status,
                    "content_hash": v.content_hash,
                    "criteria": [
                        {
                            "id": str(c.id),
                            "key": c.key,
                            "name": c.name,
                            "max_marks": c.max_marks,
                            "goal_ids": links.get(c.id, []),
                        }
                        for c in by_version.get(v.id, [])
                    ],
                }
                for v in by_assignment.get(a.id, [])
            ],
        }
        for a, unit in assignments
    ]


@router.put("/admin/criteria/{criterion_id}/learning-goals")
def map_criterion(
    criterion_id: uuid.UUID,
    body: MappingUpdate,
    request: Request,
    db: DbSession,
    principal: Manager,
) -> dict[str, Any]:
    """Replace the goals a criterion evidences. The rubric itself (criteria,
    marks, content hash) is untouched, so this is allowed on published and
    already graded versions: it only changes how results are reported."""
    iid = principal.institution_id
    criterion = db.scalar(
        select(RubricCriterion).where(
            RubricCriterion.id == criterion_id, RubricCriterion.institution_id == iid
        )
    )
    if criterion is None:
        raise not_found()
    wanted = set(body.goal_ids)
    goals = {
        g.id: g
        for g in db.scalars(
            select(LearningGoal).where(
                LearningGoal.institution_id == iid, LearningGoal.id.in_(wanted)
            )
        )
    }
    if set(goals) != wanted:
        # Same answer for "missing" and "another institution's".
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Unknown learning goal."
        )
    existing = set(
        db.scalars(
            select(CriterionLearningGoal.goal_id).where(
                CriterionLearningGoal.criterion_id == criterion.id
            )
        )
    )
    added = wanted - existing
    if any(not goals[g].active for g in added):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "A retired learning goal can't be mapped. Make it active first.",
        )
    removed = existing - wanted
    if removed:
        db.execute(
            delete(CriterionLearningGoal).where(
                CriterionLearningGoal.criterion_id == criterion.id,
                CriterionLearningGoal.goal_id.in_(removed),
            )
        )
    for goal_id in sorted(added):
        db.add(
            CriterionLearningGoal(
                institution_id=iid,
                criterion_id=criterion.id,
                goal_id=goal_id,
                created_by=principal.user_id,
            )
        )
    if added or removed:
        codes = {g.id: g.code for g in goals.values()}
        removed_codes = dict(
            db.execute(
                select(LearningGoal.id, LearningGoal.code).where(
                    LearningGoal.id.in_(removed)
                )
            ).all()
        )
        audit.record(
            db,
            institution_id=iid,
            actor_id=principal.user_id,
            action="learning_goal.mapping_changed",
            target_type="rubric_criterion",
            target_id=criterion.id,
            details={
                "rubric_version_id": str(criterion.rubric_version_id),
                "added": sorted(codes[g] for g in added),
                "removed": sorted(removed_codes.get(g, str(g)) for g in removed),
            },
            request_id=_rid(request),
        )
    db.commit()
    return {
        "criterion_id": str(criterion.id),
        "goal_ids": [
            str(g)
            for g in db.scalars(
                select(CriterionLearningGoal.goal_id).where(
                    CriterionLearningGoal.criterion_id == criterion.id
                )
            )
        ],
    }


@router.get("/admin/aol/settings")
def get_settings(principal: Analyst) -> dict[str, Any]:
    return aol.thresholds(principal.institution).as_dict()


@router.put("/admin/aol/settings")
def put_settings(
    body: ThresholdsUpdate, request: Request, db: DbSession, principal: Manager
) -> dict[str, Any]:
    if body.meets_at >= body.exceeds_at:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "The exceeds threshold must be higher than the meets threshold.",
        )
    institution = principal.institution
    before = aol.thresholds(institution).as_dict()
    value = aol.Thresholds(body.meets_at, body.exceeds_at)
    aol.set_thresholds(institution, value)
    audit.record(
        db,
        institution_id=institution.id,
        actor_id=principal.user_id,
        action="aol.thresholds_changed",
        target_type="institution",
        target_id=institution.id,
        details={"from": before, "to": value.as_dict()},
        request_id=_rid(request),
    )
    db.commit()
    return value.as_dict()


@router.get("/admin/aol/report")
def aol_report(db: DbSession, principal: Analyst) -> dict[str, Any]:
    return aol.report(db, principal.institution)


@router.get("/admin/aol/report.csv")
def aol_report_csv(request: Request, db: DbSession, principal: Analyst) -> Response:
    data = aol.report(db, principal.institution)
    audit.record(
        db,
        institution_id=principal.institution_id,
        actor_id=principal.user_id,
        action="aol.report_exported",
        details={"goals": len(data["goals"]), "results": data["results_counted"]},
        request_id=_rid(request),
    )
    db.commit()
    stamp = serializers.iso(datetime.now(UTC)) or ""
    return Response(
        content=aol.report_csv(data),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": (
                f'attachment; filename="assurance-of-learning-{stamp[:10]}.csv"'
            ),
            "Cache-Control": "no-store",
        },
    )
