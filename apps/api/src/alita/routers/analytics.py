"""AI-versus-faculty agreement report (faculty: their own courses; institution
admins: the whole institution)."""

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import Response

from alita import agreement, audit, services
from alita.deps import DbSession, Principal, not_found, require
from alita.permissions import Perm

router = APIRouter(prefix="/api/v1/analytics", tags=["analytics"])

Filter = Annotated[str | None, Query(max_length=120)]


def _scoped_rows(
    db: DbSession,
    principal: Principal,
    assignment_id: uuid.UUID | None,
    provider: str | None,
    model: str | None,
) -> tuple[dict[str, Any], list[agreement.DecisionRow], list[agreement.DecisionRow]]:
    """Returns (context, rows in scope before the engine filter, filtered rows).

    Faculty see assignments in the courses they teach; institution admins see
    the whole institution. Asking for an assignment outside that scope is a
    404, the same as a missing one."""
    iid = principal.institution_id
    whole = principal.can(Perm.ANALYTICS_INSTITUTION)
    course_ids = None if whole else services.course_ids_for(db, principal, "faculty")
    visible = agreement.visible_assignments(db, iid, course_ids)
    visible_ids = {a.id for a, _ in visible}
    if assignment_id is not None and assignment_id not in visible_ids:
        raise not_found()
    if assignment_id is not None:
        scope: set[uuid.UUID] | None = {assignment_id}
    else:
        scope = None if whole else visible_ids
    rows = agreement.load_rows(db, iid, scope)
    filtered = [
        r
        for r in rows
        if (not provider or r.provider == provider) and (not model or r.model == model)
    ]
    context = {
        "scope": "institution" if whole else "my_courses",
        "filters": {
            "assignment_id": str(assignment_id) if assignment_id else None,
            "provider": provider or None,
            "model": model or None,
        },
        "assignments": [
            {
                "id": str(a.id),
                "title": a.title,
                "course_code": unit.code if unit else None,
            }
            for a, unit in visible
        ],
    }
    return context, rows, filtered


@router.get("/agreement")
def agreement_report(
    db: DbSession,
    principal: Annotated[Principal, Depends(require(Perm.ANALYTICS_COURSE))],
    assignment_id: uuid.UUID | None = None,
    provider: Filter = None,
    model: Filter = None,
) -> dict[str, Any]:
    context, rows, filtered = _scoped_rows(
        db, principal, assignment_id, provider, model
    )
    engines: dict[tuple[str, str], int] = {}
    for r in rows:
        engines[(r.provider, r.model)] = engines.get((r.provider, r.model), 0) + 1
    return {
        **context,
        "engines": [
            {
                "provider": p,
                "model": m,
                "label": agreement.engine_label(p, m),
                "decisions": n,
            }
            for (p, m), n in sorted(engines.items())
        ],
        **agreement.report(filtered),
        "method": {
            "exact_tolerance_marks": agreement.EXACT_TOLERANCE,
            "within_share_of_max": agreement.WITHIN_SHARE,
            "signed_difference": "AI marks minus faculty marks; positive means "
            "the AI was more generous",
            "kappa": "Quadratic weighted kappa on marks bucketed into the "
            "rubric's four performance bands (80/60/40% cut points) when every "
            "criterion in the group has them, otherwise five equal buckets of "
            "the criterion's maximum.",
            "counted": "The latest faculty decision for each submission and criterion.",
        },
    }


@router.get("/agreement.csv")
def agreement_csv(
    request: Request,
    db: DbSession,
    principal: Annotated[Principal, Depends(require(Perm.ANALYTICS_COURSE))],
    assignment_id: uuid.UUID | None = None,
    provider: Filter = None,
    model: Filter = None,
) -> Response:
    context, _, filtered = _scoped_rows(db, principal, assignment_id, provider, model)
    body = agreement.to_csv(filtered)
    audit.record(
        db,
        institution_id=principal.institution_id,
        actor_id=principal.user_id,
        action="analytics.agreement_exported",
        details={"rows": len(filtered), **context["filters"]},
        request_id=getattr(request.state, "request_id", None),
    )
    db.commit()
    return Response(
        content=body,
        media_type="text/csv; charset=utf-8",
        headers={
            "content-disposition": 'attachment; filename="ai-agreement.csv"',
            "cache-control": "no-store",
        },
    )
