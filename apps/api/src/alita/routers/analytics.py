"""AI-versus-faculty agreement report (faculty: their own courses; institution
admins: the whole institution)."""

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import Response
from sqlalchemy import select

from alita import agreement, audit, calibration, score_gap, services
from alita.deps import DbSession, Principal, not_found, require
from alita.models import Assignment, BlindMark, OrgUnit
from alita.permissions import Perm

router = APIRouter(prefix="/api/v1/analytics", tags=["analytics"])

Filter = Annotated[str | None, Query(max_length=120)]

BLIND_WITHHELD = (
    "Blind figures are shown once you have blind-marked every calibration "
    "item you can mark in this view."
)


def _scope(
    db: DbSession, principal: Principal, assignment_id: uuid.UUID | None
) -> tuple[bool, list[tuple[Assignment, OrgUnit | None]], set[uuid.UUID] | None]:
    """(whole institution?, visible assignments, assignment ids to load or
    None for the whole institution). Faculty see assignments in the courses
    they teach; institution admins see the whole institution. Asking for an
    assignment outside that scope is a 404, the same as a missing one."""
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
    return whole, visible, scope


def _engine_filter(
    rows: list[agreement.DecisionRow], provider: str | None, model: str | None
) -> list[agreement.DecisionRow]:
    return [
        r
        for r in rows
        if (not provider or r.provider == provider) and (not model or r.model == model)
    ]


def _scoped_rows(
    db: DbSession,
    principal: Principal,
    assignment_id: uuid.UUID | None,
    provider: str | None,
    model: str | None,
) -> tuple[dict[str, Any], list[agreement.DecisionRow], list[agreement.DecisionRow]]:
    """Returns (context, rows in scope before the engine filter, filtered rows)."""
    iid = principal.institution_id
    whole, visible, scope = _scope(db, principal, assignment_id)
    rows = agreement.load_rows(db, iid, scope)
    filtered = _engine_filter(rows, provider, model)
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


def _blind_rows(
    db: DbSession,
    principal: Principal,
    scope: set[uuid.UUID] | None,
    provider: str | None,
    model: str | None,
) -> tuple[list[agreement.DecisionRow], set[uuid.UUID]]:
    """Blind calibration marks in scope (engine filter applied) and the
    calibration submissions in scope."""
    iid = principal.institution_id
    rows = agreement.load_blind_rows(db, iid, scope)
    return (
        _engine_filter(rows, provider, model),
        agreement.calibration_submissions(db, iid, scope),
    )


def _blind_gate(
    db: DbSession, principal: Principal, scope: set[uuid.UUID] | None
) -> tuple[int, dict[uuid.UUID, uuid.UUID]]:
    """(calibration items in scope the caller could mark blind but has not
    marked yet, every item in scope the caller could still mark blind).

    Blind figures and the blind CSV put the AI's marks next to colleagues'
    blind marks, so someone who can still mark an item blind would anchor
    on them. They are withheld until the caller's own blind marks are in,
    whatever their role; seeing them then records ``ai_marks_seen`` for
    those items, which makes the caller's blind marks on them final."""
    markable = calibration.blind_markable(db, principal, scope)
    if not markable:
        return 0, {}
    marked = set(
        db.scalars(
            select(BlindMark.calibration_item_id).where(
                BlindMark.institution_id == principal.institution_id,
                BlindMark.reviewer_id == principal.user_id,
                BlindMark.calibration_item_id.in_(list(markable.values())),
            )
        )
    )
    return sum(1 for i in markable.values() if i not in marked), markable


def _note_seen(
    db: DbSession,
    principal: Principal,
    markable: dict[uuid.UUID, uuid.UUID],
    request_id: str | None,
) -> bool:
    added = False
    for sid in markable:
        added |= calibration.note_ai_marks_seen(
            db, principal.institution_id, principal.user_id, sid, request_id
        )
    return added


def _blind_section(
    request: Request,
    db: DbSession,
    principal: Principal,
    assignment_id: uuid.UUID | None,
    provider: str | None,
    model: str | None,
    unblind_rows: list[agreement.DecisionRow],
) -> dict[str, Any]:
    """Agreement between the AI and blind faculty marks, with the same
    statistics, plus the usual (unblind) figures restricted to the same
    (submission, criterion) pairs so the two can be compared like for like."""
    _, _, scope = _scope(db, principal, assignment_id)
    to_mark, markable = _blind_gate(db, principal, scope)
    blind, items = _blind_rows(db, principal, scope, provider, model)
    if to_mark:
        return {
            "withheld": True,
            "reason": BLIND_WITHHELD,
            "calibration_items": len(items),
            "to_mark": to_mark,
        }
    if _note_seen(db, principal, markable, getattr(request.state, "request_id", None)):
        db.commit()
    pairs = {(r.submission_id, r.criterion_key) for r in blind}
    same = [
        r
        for r in _engine_filter(unblind_rows, provider, model)
        if (r.submission_id, r.criterion_key) in pairs
    ]
    return {
        "withheld": False,
        "calibration_items": len(items),
        "marked_items": len({r.submission_id for r in blind}),
        **agreement.report(blind),
        "unblind_same_submissions": agreement.metrics(same),
    }


@router.get("/agreement")
def agreement_report(
    request: Request,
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
        "gap_by_group": score_gap.report(
            filtered, score_gap.load_facts(db, principal.institution_id, filtered)
        ),
        "blind": _blind_section(
            request, db, principal, assignment_id, provider, model, rows
        ),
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
            "blind": "Blind marks are given on calibration items without seeing "
            "the AI's marks, its evidence or other faculty marks. The latest "
            "blind mark per item, criterion and faculty member counts, compared "
            "with the AI marks of the evaluation run current when it was given. "
            "Someone who can still mark calibration items in this view sees the "
            "blind figures only once their own blind marks are in, and seeing "
            "them makes those blind marks final.",
            "gap_by_group": "The same decisions grouped by course section, how "
            "the viva was answered and viva accommodation. Mean gap is the AI's "
            "mark minus the faculty decision as a share of the criterion's "
            "maximum; within one band means the two marks fall in the same or "
            "a neighbouring band. Groups with fewer than "
            f"{score_gap.MIN_STUDENTS} students show no figures, and further "
            "groups are hidden where their figures would let a hidden group's "
            "be worked out. Blind marks are not used. A gap is a prompt to "
            "look closer, not proof of bias.",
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


@router.get("/agreement/blind.csv")
def blind_agreement_csv(
    request: Request,
    db: DbSession,
    principal: Annotated[Principal, Depends(require(Perm.ANALYTICS_COURSE))],
    assignment_id: uuid.UUID | None = None,
    provider: Filter = None,
    model: Filter = None,
) -> Response:
    """One row per blind mark (the latest per item, criterion and faculty
    member). Same privacy rules as the main export, and withheld like the
    blind figures (see ``_blind_gate``)."""
    _, _, scope = _scope(db, principal, assignment_id)
    to_mark, markable = _blind_gate(db, principal, scope)
    if to_mark:
        raise HTTPException(status.HTTP_403_FORBIDDEN, BLIND_WITHHELD)
    _note_seen(db, principal, markable, getattr(request.state, "request_id", None))
    rows, _ = _blind_rows(db, principal, scope, provider, model)
    body = agreement.to_csv(rows, agreement.BLIND_CSV_COLUMNS)
    audit.record(
        db,
        institution_id=principal.institution_id,
        actor_id=principal.user_id,
        action="analytics.blind_agreement_exported",
        details={
            "rows": len(rows),
            "assignment_id": str(assignment_id) if assignment_id else None,
            "provider": provider or None,
            "model": model or None,
        },
        request_id=getattr(request.state, "request_id", None),
    )
    db.commit()
    return Response(
        content=body,
        media_type="text/csv; charset=utf-8",
        headers={
            "content-disposition": 'attachment; filename="ai-agreement-blind.csv"',
            "cache-control": "no-store",
        },
    )


@router.get("/agreement/gap.csv")
def gap_by_group_csv(
    request: Request,
    db: DbSession,
    principal: Annotated[Principal, Depends(require(Perm.ANALYTICS_COURSE))],
    assignment_id: uuid.UUID | None = None,
    provider: Filter = None,
    model: Filter = None,
) -> Response:
    """One row per group of the gap-by-group view, with the same scope,
    filters and small-group hiding as the report. No student names or ids."""
    context, _, filtered = _scoped_rows(db, principal, assignment_id, provider, model)
    gap = score_gap.report(
        filtered, score_gap.load_facts(db, principal.institution_id, filtered)
    )
    body = score_gap.to_csv(gap)
    audit.record(
        db,
        institution_id=principal.institution_id,
        actor_id=principal.user_id,
        action="analytics.gap_by_group_exported",
        details={"decisions": len(filtered), **context["filters"]},
        request_id=getattr(request.state, "request_id", None),
    )
    db.commit()
    return Response(
        content=body,
        media_type="text/csv; charset=utf-8",
        headers={
            "content-disposition": 'attachment; filename="ai-gap-by-group.csv"',
            "cache-control": "no-store",
        },
    )
