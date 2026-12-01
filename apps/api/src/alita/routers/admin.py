from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select

from alita import serializers
from alita.deps import DbSession, Principal, require
from alita.models import Assignment, AuditLog, Membership, OrgUnit, Submission, User
from alita.permissions import ROLE_LABELS, Perm
from alita.routers.assignments import cohort_analytics

router = APIRouter(prefix="/api/v1/admin", tags=["admin"])
PLURAL = {"institution_admin": "Admins", "faculty": "Faculty", "student": "Students"}


@router.get("/overview")
def overview(
    db: DbSession,
    principal: Annotated[Principal, Depends(require(Perm.ANALYTICS_INSTITUTION))],
) -> dict[str, Any]:
    iid = principal.institution_id
    roles = dict(
        db.execute(
            select(Membership.role_code, func.count())
            .where(Membership.institution_id == iid)
            .group_by(Membership.role_code)
        ).all()
    )
    assignments = list(
        db.scalars(select(Assignment).where(Assignment.institution_id == iid))
    )
    per_assignment = []
    for a in assignments:
        stats = cohort_analytics(db, [a])
        subs = db.scalar(
            select(func.count())
            .select_from(Submission)
            .where(Submission.assignment_id == a.id)
        )
        per_assignment.append(
            {
                **serializers.assignment(db, a),
                "submissions": subs,
                "avg_ai_percent": stats["avg_ai_percent"],
                "avg_final_percent": stats["avg_final_percent"],
                "risk": stats["risk"],
                "override_rate": stats["override_rate"],
            }
        )
    programmes = db.scalars(
        select(OrgUnit).where(
            OrgUnit.institution_id == iid, OrgUnit.kind == "programme"
        )
    )
    return {
        "members": {PLURAL.get(k, ROLE_LABELS.get(k, k)): v for k, v in roles.items()},
        "programmes": [{"name": p.name, "code": p.code} for p in programmes],
        "assignments": per_assignment,
        "cohort": cohort_analytics(db, assignments),
    }


@router.get("/audit")
def audit_log(
    db: DbSession,
    principal: Annotated[Principal, Depends(require(Perm.AUDIT_READ))],
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    before: datetime | None = None,
) -> list[dict[str, Any]]:
    stmt = select(AuditLog).where(AuditLog.institution_id == principal.institution_id)
    if before is not None:
        stmt = stmt.where(AuditLog.occurred_at < before)
    rows = db.scalars(stmt.order_by(AuditLog.occurred_at.desc()).limit(limit))
    names = {
        u.id: u.display_name
        for u in db.scalars(
            select(User)
            .join(Membership, Membership.user_id == User.id)
            .where(Membership.institution_id == principal.institution_id)
        )
    }
    return [
        {
            "id": str(r.id),
            "occurred_at": serializers.iso(r.occurred_at),
            "actor": names.get(r.actor_id) if r.actor_id else None,
            "action": r.action,
            "target_type": r.target_type,
            "target_id": r.target_id,
            "outcome": r.outcome,
            "details": r.details,
        }
        for r in rows
    ]


@router.get("/members")
def members(
    db: DbSession,
    principal: Annotated[Principal, Depends(require(Perm.MEMBERS_READ))],
) -> list[dict[str, Any]]:
    rows = db.execute(
        select(User, Membership)
        .join(Membership, Membership.user_id == User.id)
        .where(Membership.institution_id == principal.institution_id)
        .order_by(Membership.role_code, User.display_name)
    ).all()
    return [
        {
            "name": u.display_name,
            "email": u.email,
            "role": ROLE_LABELS.get(m.role_code, m.role_code),
            "external_ref": m.external_ref,
            "status": m.status,
        }
        for u, m in rows
    ]
