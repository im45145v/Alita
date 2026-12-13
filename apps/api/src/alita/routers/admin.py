import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select

from alita import (
    audit,
    calibration,
    oidc,
    retention,
    roster,
    serializers,
    sign_in_policy,
    throttle,
)
from alita.deps import DbSession, Principal, require
from alita.models import (
    Assignment,
    AuditLog,
    Membership,
    OrgUnit,
    RecordingDeletion,
    Submission,
    User,
)
from alita.permissions import ROLE_LABELS, Perm
from alita.routers.assignments import cohort_analytics

router = APIRouter(prefix="/api/v1/admin", tags=["admin"])
PLURAL = {"institution_admin": "Admins", "faculty": "Faculty", "student": "Students"}


@router.get("/overview")
def overview(
    request: Request,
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
    # An admin who also teaches a course with calibration items they have not
    # marked blind yet sees no AI-derived figures for those assessments.
    gate = calibration.blind_gate(db, principal, [a.id for a in assignments])
    shown: list[uuid.UUID] = []
    per_assignment = []
    for a in assignments:
        to_mark = gate.to_mark_in(a.id)
        if not to_mark:
            shown.append(a.id)
        stats = cohort_analytics(db, [a], to_mark=to_mark)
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
                "ai_withheld": stats["ai_withheld"],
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
    if calibration.note_seen(
        db,
        principal,
        gate.markable_in(shown),
        getattr(request.state, "request_id", None),
    ):
        db.commit()
    return {
        "members": {PLURAL.get(k, ROLE_LABELS.get(k, k)): v for k, v in roles.items()},
        "programmes": [{"name": p.name, "code": p.code} for p in programmes],
        "assignments": per_assignment,
        "cohort": cohort_analytics(db, assignments, to_mark=gate.to_mark),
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
    recent = throttle.recent_failures(db, [u.email for u, _ in rows])
    linked = oidc.linked_users(db, [u.id for u, _ in rows])
    institution_only = sign_in_policy.covered_emails(
        db, principal.institution, [u.email for u, _ in rows]
    )
    return [
        {
            "id": str(u.id),
            "name": u.display_name,
            "email": u.email,
            "recent_failed_logins": recent.get(u.email, 0),
            "role": ROLE_LABELS.get(m.role_code, m.role_code),
            "role_code": m.role_code,
            "external_ref": m.external_ref,
            "status": m.status,
            "account": (
                "active" if u.password_hash or u.id in linked else "setup_pending"
            ),
            "sso": u.id in linked,
            # "institution": this institution allows only its own sign-in
            # for this person (no password, no setup link).
            "sign_in": "institution" if u.email in institution_only else "any",
        }
        for u, m in rows
    ]


@router.get("/sign-in-policy")
def sign_in_policy_status(
    db: DbSession,
    principal: Annotated[Principal, Depends(require(Perm.MEMBERS_READ))],
) -> dict[str, Any]:
    """This institution's sign-in policy, read-only: only the platform
    operator changes it (python -m alita.sso policy)."""
    return sign_in_policy.status(db, principal.institution)


@router.post("/members/{user_id}/unlock-login")
def unlock_login(
    user_id: uuid.UUID,
    request: Request,
    db: DbSession,
    principal: Annotated[Principal, Depends(require(Perm.MEMBERS_MANAGE))],
) -> dict[str, Any]:
    """Clear an account's recent failed logins (all rules) so its owner can
    sign in now, e.g. after someone sprayed guesses at a known email."""
    user = db.scalar(
        select(User)
        .join(Membership, Membership.user_id == User.id)
        .where(
            User.id == user_id, Membership.institution_id == principal.institution_id
        )
    )
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Member not found")
    cleared = throttle.clear(db, user.email)
    audit.record(
        db,
        institution_id=principal.institution_id,
        actor_id=principal.user_id,
        action="auth.login_unlocked",
        target_type="user",
        target_id=user.id,
        details={"cleared_failures": cleared},
        request_id=getattr(request.state, "request_id", None),
    )
    db.commit()
    return {"cleared_failures": cleared}


class RosterRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    csv: str = Field(min_length=1, max_length=roster.MAX_CSV_CHARS)


def _planned(db: DbSession, principal: Principal, body: RosterRequest) -> list[Any]:
    try:
        rows = roster.parse(body.csv)
    except roster.RosterFormatError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    roster.plan(db, principal.institution_id, rows)
    return rows


@router.post("/roster/preview")
def roster_preview(
    body: RosterRequest,
    db: DbSession,
    principal: Annotated[Principal, Depends(require(Perm.MEMBERS_MANAGE))],
) -> dict[str, Any]:
    """Show what an import would do, row by row. Writes nothing."""
    rows = _planned(db, principal, body)
    return {
        "summary": roster.summary(rows),
        "rows": [r.as_dict() for r in rows],
    }


@router.post("/roster/import")
def roster_import(
    body: RosterRequest,
    request: Request,
    db: DbSession,
    principal: Annotated[Principal, Depends(require(Perm.MEMBERS_MANAGE))],
) -> dict[str, Any]:
    """Apply an import. All or nothing: any row error rejects the file.

    The response carries one-time setup links for new accounts. They are
    shown once and never stored in readable form."""
    rows = _planned(db, principal, body)
    counts = roster.summary(rows)
    request_id = getattr(request.state, "request_id", None)
    if counts["error"]:
        audit.record(
            db,
            institution_id=principal.institution_id,
            actor_id=principal.user_id,
            action="roster.import",
            outcome="rejected",
            details=counts,
            request_id=request_id,
        )
        db.commit()
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            {
                "message": "Fix the rows with errors, then import again.",
                "summary": counts,
                "rows": [r.as_dict() for r in rows],
            },
        )
    links = roster.apply(db, principal.institution_id, rows, principal.user_id)
    for link in links:
        audit.record(
            db,
            institution_id=principal.institution_id,
            actor_id=principal.user_id,
            action="account.setup_link_issued",
            target_type="user",
            target_id=link["user_id"],
            details={"via": "roster_import"},
            request_id=request_id,
        )
    audit.record(
        db,
        institution_id=principal.institution_id,
        actor_id=principal.user_id,
        action="roster.import",
        details=counts,
        request_id=request_id,
    )
    db.commit()
    return {
        "summary": counts,
        "rows": [r.as_dict() for r in rows],
        "setup_links": links,
    }


@router.post("/members/{user_id}/setup-link")
def new_setup_link(
    user_id: uuid.UUID,
    request: Request,
    db: DbSession,
    principal: Annotated[Principal, Depends(require(Perm.MEMBERS_MANAGE))],
) -> dict[str, Any]:
    """Issue a fresh setup link (revoking earlier ones) for a member who has
    not chosen a password yet. Never for an account already in use, so an
    admin can't take over someone's account this way."""
    user = db.scalar(
        select(User)
        .join(Membership, Membership.user_id == User.id)
        .where(
            User.id == user_id,
            Membership.institution_id == principal.institution_id,
            Membership.status == "active",
        )
    )
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Member not found")
    if user.password_hash is not None:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "This person has already set a password, so a setup link isn't needed.",
        )
    if oidc.linked_users(db, [user.id]):
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "This person signs in with their institution account, so a setup "
            "link isn't needed.",
        )
    if sign_in_policy.covered_in(db, principal.institution, user.email):
        raise HTTPException(status.HTTP_409_CONFLICT, sign_in_policy.ISSUE_REFUSED)
    token, expires = roster.issue_setup_token(
        db,
        institution_id=principal.institution_id,
        user_id=user.id,
        created_by=principal.user_id,
    )
    audit.record(
        db,
        institution_id=principal.institution_id,
        actor_id=principal.user_id,
        action="account.setup_link_issued",
        target_type="user",
        target_id=user.id,
        details={"via": "admin_reissue"},
        request_id=getattr(request.state, "request_id", None),
    )
    db.commit()
    return {
        "user_id": str(user.id),
        "email": user.email,
        "name": user.display_name,
        "link": roster.setup_link(token),
        "expires_at": expires.isoformat(),
    }


# ---------------------------------------------------------------------------
# Recording retention (alita.retention)


class RetentionUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # None keeps recordings; otherwise days after the result is released.
    recording_days: int | None = Field(
        default=None, ge=retention.MIN_DAYS, le=retention.MAX_DAYS
    )


def _retention_view(db: DbSession, principal: Principal) -> dict[str, Any]:
    institution = principal.institution
    days = retention.recording_days(institution)
    # A dry run also without a policy: a notice a student agreed to can
    # still set a period for their recordings.
    dry = retention.purge_institution(db, institution, dry_run=True)
    preview = dry if days is not None or dry.counted else None
    deleted_total = db.scalar(
        select(func.count())
        .select_from(RecordingDeletion)
        .where(RecordingDeletion.institution_id == principal.institution_id)
    )
    return {
        "recording_days": days,
        "minimum_days": retention.MIN_DAYS,
        "maximum_days": retention.MAX_DAYS,
        "deleted_total": deleted_total or 0,
        # What the next purge would do now (a dry run; nothing is changed).
        "next_purge": preview.counts() if preview else None,
        "last_purge": retention.last_purge(db, principal.institution_id),
    }


@router.get("/retention")
def get_retention(
    db: DbSession,
    principal: Annotated[Principal, Depends(require(Perm.AUDIT_READ))],
) -> dict[str, Any]:
    return _retention_view(db, principal)


@router.put("/retention")
def put_retention(
    body: RetentionUpdate,
    request: Request,
    db: DbSession,
    principal: Annotated[Principal, Depends(require(Perm.MEMBERS_MANAGE))],
) -> dict[str, Any]:
    institution = principal.institution
    before = retention.recording_days(institution)
    retention.set_recording_days(institution, body.recording_days)
    audit.record(
        db,
        institution_id=institution.id,
        actor_id=principal.user_id,
        action=retention.POLICY_ACTION,
        target_type="institution",
        target_id=institution.id,
        details={"from_days": before, "to_days": body.recording_days},
        request_id=getattr(request.state, "request_id", None),
    )
    db.commit()
    return _retention_view(db, principal)
