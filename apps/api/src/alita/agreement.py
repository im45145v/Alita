"""How far does the AI agree with faculty?

Reads the faculty decisions already on file (``score_decisions``: the AI's
recommended marks next to the marks faculty confirmed or chose) and reports
agreement overall, per criterion and per engine. PRODUCT.md says the LLM
scoring path ships only once its agreement with faculty beats the heuristic
baseline; this is the measurement.

Faculty see the AI's marks when they decide, which pulls their marks towards
the AI, so the same statistics are also computed against blind marks
(``blind_marks``: faculty marks on a calibration set given without the AI's
marks in view; see ``alita.routers.calibration``). ``load_blind_rows`` turns
them into the same rows, the blind mark taking the place of the final mark.

Only the latest decision per submission and criterion counts (decisions are
append-only, and a later one replaces an earlier one), the same rule the
release step uses.

Definitions (all in marks on the criterion's own scale):

- exact agreement: ``|final - ai| <= 0.01``
- within 10%: ``|final - ai| <= 0.1 * max_marks``
- signed difference: ``ai - final``; positive means the AI was more generous
  than faculty, negative means harsher
- override: faculty changed the AI's marks at all (``> 1e-9``), the same
  rule as the existing override rate
- quadratic weighted kappa: marks are bucketed into the rubric's four
  performance bands (Exemplary >= 80%, Proficient >= 60%, Developing >= 40%,
  Beginning below, the cut points the offline evaluator uses to name a level)
  when every criterion in the group carries those band descriptors; otherwise
  into five equal buckets of ``max_marks`` (0-20%, 20-40%, ... 80-100%). The
  response names which bucketing each figure used. Kappa is ``None`` when it
  is undefined (no decisions, or every mark falls in one bucket on both
  sides).
"""

from __future__ import annotations

import csv
import io
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from alita.ai import heuristic
from alita.ai.templates import BANDS
from alita.models import (
    Assignment,
    BlindMark,
    CalibrationItem,
    CriterionRecommendation,
    EvaluationRun,
    Membership,
    OrgUnit,
    RubricCriterion,
    ScoreDecision,
    Submission,
)
from alita.permissions import ROLE_LABELS

EXACT_TOLERANCE = 0.01
WITHIN_SHARE = 0.10
OVERRIDE_EPSILON = 1e-9
_EPS = 1e-9

# Ascending cut points (share of max marks) above the lowest band.
_BAND_CUTS = sorted(t for t, _ in heuristic.BANDS if t > 0)
BUCKETS_BANDS = "rubric_bands"
BUCKETS_FIFTHS = "equal_fifths"


@dataclass(frozen=True)
class DecisionRow:
    submission_id: uuid.UUID
    assignment_id: uuid.UUID
    assignment_title: str
    criterion_key: str
    criterion_name: str
    max_marks: float
    has_bands: bool
    provider: str
    model: str
    reviewer_role: str
    ai_marks: float
    final_marks: float
    created_at: datetime
    # The student and the viva the AI scored from, for the gap-by-group view
    # (``alita.score_gap``). Set by ``load_rows`` only.
    student_id: uuid.UUID | None = None
    interview_id: uuid.UUID | None = None

    @property
    def diff(self) -> float:
        return self.ai_marks - self.final_marks

    @property
    def overridden(self) -> bool:
        return abs(self.diff) > OVERRIDE_EPSILON


def engine_label(provider: str, model: str) -> str:
    if provider == heuristic.ENGINE_NAME:
        return f"Offline heuristic ({model})"
    return f"{provider} · {model}"


def bucket(marks: float, max_marks: float, scheme: str) -> int:
    share = marks / max_marks if max_marks > 0 else 0.0
    if scheme == BUCKETS_BANDS:
        return sum(1 for cut in _BAND_CUTS if share >= cut - _EPS)
    return min(int((share + _EPS) * 5), 4)


def bucket_count(scheme: str) -> int:
    return len(_BAND_CUTS) + 1 if scheme == BUCKETS_BANDS else 5


def quadratic_weighted_kappa(pairs: list[tuple[int, int]], k: int) -> float | None:
    """Cohen's kappa with quadratic weights for ordinal ratings 0..k-1.

    ``pairs`` are (ai_bucket, faculty_bucket). Returns None when undefined."""
    n = len(pairs)
    if n == 0 or k < 2:
        return None
    observed = [[0] * k for _ in range(k)]
    for a, b in pairs:
        observed[a][b] += 1
    rows = [sum(observed[i]) for i in range(k)]
    cols = [sum(observed[i][j] for i in range(k)) for j in range(k)]
    num = 0.0
    den = 0.0
    for i in range(k):
        for j in range(k):
            w = (i - j) ** 2 / (k - 1) ** 2
            num += w * observed[i][j]
            den += w * rows[i] * cols[j] / n
    if den <= _EPS:
        return None
    return 1 - num / den


def _rate(count: int, n: int) -> float:
    return round(count / n, 3)


def metrics(rows: list[DecisionRow]) -> dict[str, Any]:
    n = len(rows)
    if n == 0:
        return {
            "decisions": 0,
            "exact_rate": None,
            "within_10_rate": None,
            "mean_abs_diff": None,
            "mean_abs_diff_percent": None,
            "mean_signed_diff": None,
            "mean_signed_diff_percent": None,
            "override_rate": None,
            "kappa": None,
            "kappa_buckets": None,
        }
    scheme = BUCKETS_BANDS if all(r.has_bands for r in rows) else BUCKETS_FIFTHS
    pairs = [
        (
            bucket(r.ai_marks, r.max_marks, scheme),
            bucket(r.final_marks, r.max_marks, scheme),
        )
        for r in rows
    ]
    kappa = quadratic_weighted_kappa(pairs, bucket_count(scheme))

    def pct(value: float, r: DecisionRow) -> float:
        return 100 * value / r.max_marks if r.max_marks > 0 else 0.0

    return {
        "decisions": n,
        "exact_rate": _rate(
            sum(1 for r in rows if abs(r.diff) <= EXACT_TOLERANCE + _EPS), n
        ),
        "within_10_rate": _rate(
            sum(1 for r in rows if abs(r.diff) <= WITHIN_SHARE * r.max_marks + _EPS),
            n,
        ),
        "mean_abs_diff": round(sum(abs(r.diff) for r in rows) / n, 2),
        "mean_abs_diff_percent": round(sum(pct(abs(r.diff), r) for r in rows) / n, 1),
        "mean_signed_diff": round(sum(r.diff for r in rows) / n, 2),
        "mean_signed_diff_percent": round(sum(pct(r.diff, r) for r in rows) / n, 1),
        "override_rate": _rate(sum(1 for r in rows if r.overridden), n),
        "kappa": None if kappa is None else round(kappa, 3),
        "kappa_buckets": scheme,
    }


def report(rows: list[DecisionRow]) -> dict[str, Any]:
    by_criterion: dict[tuple[str, str], list[DecisionRow]] = {}
    by_engine: dict[tuple[str, str], list[DecisionRow]] = {}
    for r in rows:
        by_criterion.setdefault((r.criterion_key, r.criterion_name), []).append(r)
        by_engine.setdefault((r.provider, r.model), []).append(r)
    return {
        "overall": metrics(rows),
        "per_criterion": [
            {"key": key, "name": name, **metrics(group)}
            for (key, name), group in sorted(
                by_criterion.items(), key=lambda kv: kv[0][1]
            )
        ],
        "per_engine": [
            {
                "provider": provider,
                "model": model,
                "label": engine_label(provider, model),
                **metrics(group),
            }
            for (provider, model), group in sorted(by_engine.items())
        ],
    }


def _reviewer_roles(db: Session, institution_id: uuid.UUID) -> dict[uuid.UUID, str]:
    roles: dict[uuid.UUID, str] = {}
    for user_id, role_code in db.execute(
        select(Membership.user_id, Membership.role_code).where(
            Membership.institution_id == institution_id
        )
    ):
        # A faculty membership wins if someone holds several roles.
        if roles.get(user_id) != "faculty":
            roles[user_id] = role_code
    return roles


def _role_label(role: str | None) -> str:
    return ROLE_LABELS.get(role, role) if role else "Unknown"


def load_rows(
    db: Session,
    institution_id: uuid.UUID,
    assignment_ids: Iterable[uuid.UUID] | None,
) -> list[DecisionRow]:
    """Latest decision per (submission, criterion), tenant-scoped on every
    table. ``assignment_ids=None`` means the whole institution."""
    stmt = (
        select(ScoreDecision, Submission, Assignment, RubricCriterion, EvaluationRun)
        .join(
            Submission,
            (Submission.id == ScoreDecision.submission_id)
            & (Submission.institution_id == institution_id),
        )
        .join(
            Assignment,
            (Assignment.id == Submission.assignment_id)
            & (Assignment.institution_id == institution_id),
        )
        .join(
            RubricCriterion,
            (RubricCriterion.id == ScoreDecision.criterion_id)
            & (RubricCriterion.institution_id == institution_id),
        )
        .join(
            EvaluationRun,
            (EvaluationRun.id == ScoreDecision.evaluation_run_id)
            & (EvaluationRun.institution_id == institution_id),
        )
        .where(ScoreDecision.institution_id == institution_id)
        .order_by(ScoreDecision.created_at, ScoreDecision.id)
    )
    if assignment_ids is not None:
        ids = list(assignment_ids)
        if not ids:
            return []
        stmt = stmt.where(Assignment.id.in_(ids))
    roles = _reviewer_roles(db, institution_id)
    latest: dict[tuple[uuid.UUID, uuid.UUID], DecisionRow] = {}
    for decision, sub, assignment, criterion, run in db.execute(stmt).all():
        reviewer = roles.get(decision.reviewer_id)
        latest[(decision.submission_id, decision.criterion_id)] = DecisionRow(
            submission_id=sub.id,
            assignment_id=assignment.id,
            assignment_title=assignment.title,
            criterion_key=criterion.key,
            criterion_name=criterion.name,
            max_marks=float(criterion.max_marks),
            has_bands=set(BANDS) <= set(criterion.descriptors or {}),
            provider=run.provider,
            model=run.model,
            reviewer_role=_role_label(reviewer),
            ai_marks=float(decision.ai_marks),
            final_marks=float(decision.final_marks),
            created_at=decision.created_at,
            student_id=sub.student_id,
            interview_id=run.interview_id,
        )
    return list(latest.values())


def load_blind_rows(
    db: Session,
    institution_id: uuid.UUID,
    assignment_ids: Iterable[uuid.UUID] | None,
) -> list[DecisionRow]:
    """Blind calibration marks as rows the same statistics can read.

    One row per (calibration item, criterion, faculty member): that person's
    latest blind mark, as ``final_marks``, next to the AI's recommended marks
    for that criterion in the evaluation run the mark was compared with.
    Several faculty marking the same item give several rows. Tenant-scoped
    on every table; ``assignment_ids=None`` means the whole institution."""
    stmt = (
        select(
            BlindMark,
            CalibrationItem,
            Assignment,
            RubricCriterion,
            EvaluationRun,
            CriterionRecommendation,
        )
        .join(
            CalibrationItem,
            (CalibrationItem.id == BlindMark.calibration_item_id)
            & (CalibrationItem.institution_id == institution_id),
        )
        .join(
            Assignment,
            (Assignment.id == CalibrationItem.assignment_id)
            & (Assignment.institution_id == institution_id),
        )
        .join(
            RubricCriterion,
            (RubricCriterion.id == BlindMark.criterion_id)
            & (RubricCriterion.institution_id == institution_id),
        )
        .join(
            EvaluationRun,
            (EvaluationRun.id == BlindMark.evaluation_run_id)
            & (EvaluationRun.institution_id == institution_id),
        )
        .join(
            CriterionRecommendation,
            (CriterionRecommendation.evaluation_run_id == BlindMark.evaluation_run_id)
            & (CriterionRecommendation.criterion_id == BlindMark.criterion_id)
            & (CriterionRecommendation.institution_id == institution_id),
        )
        .where(BlindMark.institution_id == institution_id)
        .order_by(BlindMark.created_at, BlindMark.id)
    )
    if assignment_ids is not None:
        ids = list(assignment_ids)
        if not ids:
            return []
        stmt = stmt.where(Assignment.id.in_(ids))
    roles = _reviewer_roles(db, institution_id)
    latest: dict[tuple[uuid.UUID, uuid.UUID, uuid.UUID], DecisionRow] = {}
    for mark, item, assignment, criterion, run, rec in db.execute(stmt).all():
        latest[(item.id, criterion.id, mark.reviewer_id)] = DecisionRow(
            submission_id=item.submission_id,
            assignment_id=assignment.id,
            assignment_title=assignment.title,
            criterion_key=criterion.key,
            criterion_name=criterion.name,
            max_marks=float(criterion.max_marks),
            has_bands=set(BANDS) <= set(criterion.descriptors or {}),
            provider=run.provider,
            model=run.model,
            reviewer_role=_role_label(roles.get(mark.reviewer_id)),
            ai_marks=float(rec.recommended_marks),
            final_marks=float(mark.marks),
            created_at=mark.created_at,
        )
    return list(latest.values())


def calibration_submissions(
    db: Session,
    institution_id: uuid.UUID,
    assignment_ids: Iterable[uuid.UUID] | None,
) -> set[uuid.UUID]:
    """Submissions in a calibration set, in scope."""
    stmt = select(CalibrationItem.submission_id).where(
        CalibrationItem.institution_id == institution_id
    )
    if assignment_ids is not None:
        ids = list(assignment_ids)
        if not ids:
            return set()
        stmt = stmt.where(CalibrationItem.assignment_id.in_(ids))
    return set(db.scalars(stmt))


def visible_assignments(
    db: Session, institution_id: uuid.UUID, course_ids: set[uuid.UUID] | None
) -> list[tuple[Assignment, OrgUnit | None]]:
    stmt = (
        select(Assignment, OrgUnit)
        .outerjoin(
            OrgUnit,
            (OrgUnit.id == Assignment.course_id)
            & (OrgUnit.institution_id == institution_id),
        )
        .where(Assignment.institution_id == institution_id)
        .order_by(Assignment.created_at.desc())
    )
    if course_ids is not None:
        stmt = stmt.where(Assignment.course_id.in_(course_ids))
    return [(a, u) for a, u in db.execute(stmt).all()]


CSV_COLUMNS = (
    "assignment",
    "criterion",
    "engine_provider",
    "engine_model",
    "ai_marks",
    "final_marks",
    "max_marks",
    "reviewer_role",
    "overridden",
)


def _cell(value: object) -> str:
    text = str(value)
    # A leading = + - @ (or a tab / carriage return) runs as a formula when
    # the file is opened in a spreadsheet, so it is defused with a quote mark.
    # Same rule as the roster export in the web app.
    if text and text[0] in "=+-@\t\r":
        return "'" + text
    return text


def _marks(value: float) -> str:
    return f"{value:g}"


# The blind export: the same columns, the faculty mark being a blind mark.
BLIND_CSV_COLUMNS = (
    "assignment",
    "criterion",
    "engine_provider",
    "engine_model",
    "ai_marks",
    "blind_marks",
    "max_marks",
    "reviewer_role",
    "differs_from_ai",
)


def to_csv(rows: list[DecisionRow], columns: tuple[str, ...] = CSV_COLUMNS) -> str:
    """One row per decision (or blind mark). No student names, ids or
    free-text reasons."""
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(columns)
    for r in sorted(
        rows, key=lambda r: (r.assignment_title, r.criterion_name, r.created_at)
    ):
        writer.writerow(
            [
                _cell(r.assignment_title),
                _cell(r.criterion_name),
                _cell(r.provider),
                _cell(r.model),
                _marks(r.ai_marks),
                _marks(r.final_marks),
                _marks(r.max_marks),
                _cell(r.reviewer_role),
                "yes" if r.overridden else "no",
            ]
        )
    return out.getvalue()
