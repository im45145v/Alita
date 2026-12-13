"""Who can still mark a calibration item blind.

A blind mark is only blind if the person giving it has not seen the AI's
marks for that submission. Alita knows two ways someone has seen them:

* they recorded a faculty decision on the submission (``score_decisions``);
* they opened the submission's review page as course faculty while the
  submission was in a calibration set. That view is written to the audit
  log as ``calibration.ai_marks_seen`` (once per person and submission), so
  it is append-only and visible in the audit trail.

Views of the review page from before the submission joined a calibration
set were not recorded and cannot be known.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from typing import TYPE_CHECKING

from sqlalchemy import select
from sqlalchemy.orm import Session

from alita import audit, services
from alita.models import Assignment, AuditLog, CalibrationItem, ScoreDecision
from alita.permissions import Perm

if TYPE_CHECKING:
    from alita.deps import Principal

SEEN_ACTION = "calibration.ai_marks_seen"


def note_ai_marks_seen(
    db: Session,
    institution_id: uuid.UUID,
    user_id: uuid.UUID,
    submission_id: uuid.UUID,
    request_id: str | None,
) -> bool:
    """Record that this person saw the AI's marks for a calibration
    submission. Returns True when a new record was added (the caller
    commits); False when the submission is not in a calibration set or the
    view is already on record."""
    in_set = db.scalar(
        select(CalibrationItem.id).where(
            CalibrationItem.institution_id == institution_id,
            CalibrationItem.submission_id == submission_id,
        )
    )
    if in_set is None:
        return False
    already = db.scalar(
        select(AuditLog.id)
        .where(
            AuditLog.institution_id == institution_id,
            AuditLog.action == SEEN_ACTION,
            AuditLog.actor_id == user_id,
            AuditLog.target_type == "submission",
            AuditLog.target_id == str(submission_id),
        )
        .limit(1)
    )
    if already is not None:
        return False
    audit.record(
        db,
        institution_id=institution_id,
        actor_id=user_id,
        action=SEEN_ACTION,
        target_type="submission",
        target_id=submission_id,
        request_id=request_id,
    )
    return True


def not_blind_for(
    db: Session, institution_id: uuid.UUID, user_id: uuid.UUID
) -> set[uuid.UUID]:
    """Submissions whose AI marks this person is known to have seen."""
    decided = set(
        db.scalars(
            select(ScoreDecision.submission_id).where(
                ScoreDecision.institution_id == institution_id,
                ScoreDecision.reviewer_id == user_id,
            )
        )
    )
    seen = {
        uuid.UUID(target)
        for target in db.scalars(
            select(AuditLog.target_id).where(
                AuditLog.institution_id == institution_id,
                AuditLog.action == SEEN_ACTION,
                AuditLog.actor_id == user_id,
                AuditLog.target_type == "submission",
            )
        )
        if target
    }
    return decided | seen


def blind_markable(
    db: Session,
    principal: Principal,
    assignment_ids: Iterable[uuid.UUID] | None = None,
) -> dict[uuid.UUID, uuid.UUID]:
    """Calibration items this person could still mark blind, as
    ``{submission_id: calibration_item_id}``: items in courses they teach
    (with submission review), minus submissions whose AI marks they are
    known to have seen. Screens must not show these people the AI's marks,
    or figures built from them, without recording the view.
    ``assignment_ids=None`` means every course they teach."""
    if not principal.can(Perm.SUBMISSION_REVIEW):
        return {}
    iid = principal.institution_id
    courses = services.course_ids_for(db, principal, "faculty")
    if not courses:
        return {}
    stmt = (
        select(CalibrationItem.submission_id, CalibrationItem.id)
        .join(
            Assignment,
            (Assignment.id == CalibrationItem.assignment_id)
            & (Assignment.institution_id == iid),
        )
        .where(
            CalibrationItem.institution_id == iid,
            Assignment.course_id.in_(courses),
        )
    )
    if assignment_ids is not None:
        ids = list(assignment_ids)
        if not ids:
            return {}
        stmt = stmt.where(CalibrationItem.assignment_id.in_(ids))
    rows = db.execute(stmt).all()
    if not rows:
        return {}
    seen = not_blind_for(db, iid, principal.user_id)
    return {sid: item_id for sid, item_id in rows if sid not in seen}
