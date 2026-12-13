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
from dataclasses import dataclass
from typing import TYPE_CHECKING

from sqlalchemy import select
from sqlalchemy.orm import Session

from alita import audit, services
from alita.models import (
    Assignment,
    AuditLog,
    BlindMark,
    CalibrationItem,
    CriterionRecommendation,
    EvaluationRun,
    RubricCriterion,
    ScoreDecision,
)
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


def latest_run(
    db: Session, institution_id: uuid.UUID, submission_id: uuid.UUID
) -> EvaluationRun | None:
    """The submission's latest evaluation run, the one blind marks are
    compared with."""
    return db.scalar(
        select(EvaluationRun)
        .where(
            EvaluationRun.institution_id == institution_id,
            EvaluationRun.submission_id == submission_id,
        )
        .order_by(EvaluationRun.created_at.desc(), EvaluationRun.id.desc())
        .limit(1)
    )


def blind_criteria(
    db: Session, institution_id: uuid.UUID, run_id: uuid.UUID
) -> dict[uuid.UUID, RubricCriterion]:
    """The criteria a blind mark is asked for: those the AI marked in this
    run, since only those can be compared with it."""
    return {
        c.id: c
        for c in db.scalars(
            select(RubricCriterion)
            .join(
                CriterionRecommendation,
                (CriterionRecommendation.criterion_id == RubricCriterion.id)
                & (CriterionRecommendation.institution_id == institution_id),
            )
            .where(
                RubricCriterion.institution_id == institution_id,
                CriterionRecommendation.evaluation_run_id == run_id,
            )
        )
    }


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


def _markable_rows(
    db: Session,
    principal: Principal,
    assignment_ids: Iterable[uuid.UUID] | None,
) -> list[tuple[uuid.UUID, uuid.UUID, uuid.UUID]]:
    """(submission id, calibration item id, assignment id) for every item
    this person could still mark blind. See ``blind_markable``."""
    if not principal.can(Perm.SUBMISSION_REVIEW):
        return []
    iid = principal.institution_id
    courses = services.course_ids_for(db, principal, "faculty")
    if not courses:
        return []
    stmt = (
        select(
            CalibrationItem.submission_id,
            CalibrationItem.id,
            CalibrationItem.assignment_id,
        )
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
            return []
        stmt = stmt.where(CalibrationItem.assignment_id.in_(ids))
    rows = [(sid, item_id, aid) for sid, item_id, aid in db.execute(stmt).all()]
    if not rows:
        return []
    seen = not_blind_for(db, iid, principal.user_id)
    return [row for row in rows if row[0] not in seen]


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
    return {
        sid: item_id
        for sid, item_id, _ in _markable_rows(db, principal, assignment_ids)
    }


@dataclass(frozen=True)
class BlindGate:
    """Whether figures built from the AI's marks may be shown to someone.

    Someone who could still mark a calibration item blind and has not given
    their blind mark yet would anchor on the AI's marks, so figures built
    from them are withheld for the assessments holding those items. Once
    their blind marks are in, the figures show, and showing them records
    ``ai_marks_seen`` for the items still in ``markable`` (``note_seen``),
    which makes those blind marks final."""

    markable: dict[uuid.UUID, uuid.UUID]
    """``{submission_id: calibration_item_id}`` still markable blind."""
    assignment_of: dict[uuid.UUID, uuid.UUID]
    """``{submission_id: assignment_id}`` for the markable submissions."""
    unmarked: frozenset[uuid.UUID]
    """Markable submissions this person has not blind-marked yet, or has
    marked for only some of the criteria blind marking asks for."""

    @property
    def to_mark(self) -> int:
        return len(self.unmarked)

    def to_mark_in(self, assignment_id: uuid.UUID) -> int:
        return sum(
            1 for sid in self.unmarked if self.assignment_of[sid] == assignment_id
        )

    def markable_in(
        self, assignment_ids: Iterable[uuid.UUID]
    ) -> dict[uuid.UUID, uuid.UUID]:
        wanted = set(assignment_ids)
        return {
            sid: item_id
            for sid, item_id in self.markable.items()
            if self.assignment_of[sid] in wanted
        }


def blind_gate(
    db: Session,
    principal: Principal,
    assignment_ids: Iterable[uuid.UUID] | None = None,
) -> BlindGate:
    """The ``BlindGate`` for this person over these assessments
    (``None``: every course they teach)."""
    rows = _markable_rows(db, principal, assignment_ids)
    if not rows:
        return BlindGate({}, {}, frozenset())
    iid = principal.institution_id
    given: dict[uuid.UUID, set[uuid.UUID]] = {}
    for item_id, criterion_id in db.execute(
        select(BlindMark.calibration_item_id, BlindMark.criterion_id).where(
            BlindMark.institution_id == iid,
            BlindMark.reviewer_id == principal.user_id,
            BlindMark.calibration_item_id.in_([item_id for _, item_id, _ in rows]),
        )
    ):
        given.setdefault(item_id, set()).add(criterion_id)
    # An item counts as marked only once every criterion blind marking asks
    # for has a mark: a partial mark can still be completed, and showing
    # the figures would record the view and make it final.
    marked = set()
    for sid, item_id, _ in rows:
        mine = given.get(item_id)
        if not mine:
            continue
        run = latest_run(db, iid, sid)
        if run is not None and set(blind_criteria(db, iid, run.id)) <= mine:
            marked.add(item_id)
    return BlindGate(
        markable={sid: item_id for sid, item_id, _ in rows},
        assignment_of={sid: aid for sid, _, aid in rows},
        unmarked=frozenset(sid for sid, item_id, _ in rows if item_id not in marked),
    )


def note_seen(
    db: Session,
    principal: Principal,
    submission_ids: Iterable[uuid.UUID],
    request_id: str | None,
) -> bool:
    """Record ``ai_marks_seen`` for each submission (once per person).
    Returns True when anything was added; the caller commits."""
    added = False
    for sid in submission_ids:
        added |= note_ai_marks_seen(
            db, principal.institution_id, principal.user_id, sid, request_id
        )
    return added
