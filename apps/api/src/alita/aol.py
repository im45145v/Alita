"""Assurance of learning (AoL): attainment of programme learning goals.

Accreditors (AACSB, EQUIS, NBA) ask a programme to show, per learning goal,
how many students were assessed and what share met the expected standard.
Rubric criteria are mapped to goals (``criterion_learning_goals``); this
module turns RELEASED results into that evidence. Drafts, AI recommendations
and unreleased faculty decisions are never counted.

How a number is made:

1. For every released result, each breakdown line is matched to its rubric
   criterion (by ``criterion_id``, or by name within the result's rubric
   version for results released before ids were recorded).
2. For each (goal, course, student), the released marks of every criterion
   mapped to the goal are summed, as are their maximum marks. A student's
   attainment is ``100 * marks / max``. Several mapped criteria or several
   assessments in one course therefore count once per student, weighted by
   their marks.
3. A student is "below" under the meets threshold, "meets" from the meets
   threshold up to the exceeds threshold, and "exceeds" at or above it.
   The overall row per goal does the same per student across all courses.

Thresholds are per institution, stored in ``institutions.configuration``
under ``aol`` (defaults: meets at 60%, exceeds at 80% of maximum marks).
"""

from __future__ import annotations

import csv
import io
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from alita.models import (
    Assignment,
    CriterionLearningGoal,
    EvaluationRun,
    Institution,
    LearningGoal,
    OrgUnit,
    Result,
    RubricCriterion,
    Submission,
)

DEFAULT_MEETS = 60.0
DEFAULT_EXCEEDS = 80.0
# Guards a percentage like 59.99999999 (float arithmetic) from falling a band.
_EPSILON = 1e-9


@dataclass(frozen=True)
class Thresholds:
    meets_at: float = DEFAULT_MEETS
    exceeds_at: float = DEFAULT_EXCEEDS

    def as_dict(self) -> dict[str, float]:
        return {"meets_at": self.meets_at, "exceeds_at": self.exceeds_at}


def thresholds(institution: Institution) -> Thresholds:
    stored = (institution.configuration or {}).get("aol") or {}
    try:
        meets = float(stored.get("meets_at", DEFAULT_MEETS))
        exceeds = float(stored.get("exceeds_at", DEFAULT_EXCEEDS))
    except (TypeError, ValueError):
        return Thresholds()
    if not 0 < meets < exceeds <= 100:
        return Thresholds()
    return Thresholds(meets, exceeds)


def set_thresholds(institution: Institution, value: Thresholds) -> None:
    # Assign a new dict so the JSON column is seen as changed.
    institution.configuration = {
        **(institution.configuration or {}),
        "aol": value.as_dict(),
    }


@dataclass
class _Score:
    marks: float = 0.0
    max_marks: float = 0.0


@dataclass
class _Bucket:
    # student id -> summed marks on the goal's criteria
    students: dict[uuid.UUID, _Score] = field(
        default_factory=lambda: defaultdict(_Score)
    )


def band(percent: float, t: Thresholds) -> str:
    if percent + _EPSILON >= t.exceeds_at:
        return "exceeds"
    if percent + _EPSILON >= t.meets_at:
        return "meets"
    return "below"


def _stats(bucket: _Bucket, t: Thresholds) -> dict[str, Any]:
    percents = [
        100 * s.marks / s.max_marks for s in bucket.students.values() if s.max_marks
    ]
    n = len(percents)
    counts = {"below": 0, "meets": 0, "exceeds": 0}
    for p in percents:
        counts[band(p, t)] += 1

    def share(count: int) -> float | None:
        return round(100 * count / n, 1) if n else None

    return {
        "students_assessed": n,
        "mean_percent": round(sum(percents) / n, 1) if n else None,
        "below_count": counts["below"],
        "meets_count": counts["meets"],
        "exceeds_count": counts["exceeds"],
        "below_share": share(counts["below"]),
        "meets_share": share(counts["meets"]),
        "exceeds_share": share(counts["exceeds"]),
        "meets_or_exceeds_share": share(counts["meets"] + counts["exceeds"]),
    }


def _term_of(
    db: Session, unit: OrgUnit, cache: dict[uuid.UUID, OrgUnit | None]
) -> OrgUnit | None:
    """Nearest ancestor of kind ``term`` (bounded walk, no cycles)."""
    cursor: OrgUnit | None = unit
    for _ in range(8):
        if cursor is None or cursor.parent_id is None:
            return None
        if cursor.parent_id not in cache:
            cache[cursor.parent_id] = db.get(OrgUnit, cursor.parent_id)
        cursor = cache[cursor.parent_id]
        if cursor is not None and cursor.kind == "term":
            return cursor
    return None


def report(db: Session, institution: Institution) -> dict[str, Any]:
    iid = institution.id
    t = thresholds(institution)
    goals = list(
        db.scalars(
            select(LearningGoal)
            .where(LearningGoal.institution_id == iid, LearningGoal.active.is_(True))
            .order_by(LearningGoal.code)
        )
    )
    goal_ids = {g.id for g in goals}
    goals_of: dict[uuid.UUID, set[uuid.UUID]] = defaultdict(set)
    for criterion_id, goal_id in db.execute(
        select(CriterionLearningGoal.criterion_id, CriterionLearningGoal.goal_id).where(
            CriterionLearningGoal.institution_id == iid
        )
    ):
        if goal_id in goal_ids:
            goals_of[criterion_id].add(goal_id)

    per_course: dict[tuple[uuid.UUID, uuid.UUID], _Bucket] = defaultdict(_Bucket)
    overall: dict[uuid.UUID, _Bucket] = defaultdict(_Bucket)
    criteria_cache: dict[uuid.UUID, list[RubricCriterion]] = {}
    results_used = 0
    # A result row exists only once faculty released it, so this reads
    # released marks only. Submission status is checked as well.
    rows = db.execute(
        select(Result, Submission.student_id, Assignment.course_id, EvaluationRun)
        .join(Submission, Submission.id == Result.submission_id)
        .join(Assignment, Assignment.id == Submission.assignment_id)
        .join(EvaluationRun, EvaluationRun.id == Result.evaluation_run_id)
        .where(Result.institution_id == iid, Submission.status == "released")
    ).all()
    for result, student_id, course_id, run in rows:
        version_id = run.rubric_version_id
        if version_id not in criteria_cache:
            criteria_cache[version_id] = list(
                db.scalars(
                    select(RubricCriterion).where(
                        RubricCriterion.rubric_version_id == version_id
                    )
                )
            )
        criteria = criteria_cache[version_id]
        by_id = {str(c.id): c.id for c in criteria}
        names: dict[str, list[uuid.UUID]] = defaultdict(list)
        for c in criteria:
            names[c.name].append(c.id)
        counted = False
        for line in result.breakdown or []:
            cid = by_id.get(str(line.get("criterion_id") or ""))
            if cid is None:
                same_name = names.get(str(line.get("criterion") or ""), [])
                cid = same_name[0] if len(same_name) == 1 else None
            if cid is None or cid not in goals_of:
                continue
            try:
                marks = float(line["marks"])
                max_marks = float(line["max_marks"])
            except (KeyError, TypeError, ValueError):
                continue
            if max_marks <= 0:
                continue
            for goal_id in goals_of[cid]:
                for bucket in (per_course[(goal_id, course_id)], overall[goal_id]):
                    score = bucket.students[student_id]
                    score.marks += marks
                    score.max_marks += max_marks
            counted = True
        if counted:
            results_used += 1

    units = {
        u.id: u
        for u in db.scalars(
            select(OrgUnit).where(
                OrgUnit.institution_id == iid,
                OrgUnit.id.in_({course for _, course in per_course}),
            )
        )
    }
    term_cache: dict[uuid.UUID, OrgUnit | None] = {}
    mapped_counts: dict[uuid.UUID, int] = defaultdict(int)
    for goal_set in goals_of.values():
        for goal_id in goal_set:
            mapped_counts[goal_id] += 1

    out_goals = []
    for goal in goals:
        courses = []
        for (goal_id, course_id), bucket in per_course.items():
            if goal_id != goal.id:
                continue
            unit = units.get(course_id)
            term = _term_of(db, unit, term_cache) if unit else None
            courses.append(
                {
                    "course_id": str(course_id),
                    "course_code": unit.code if unit else "",
                    "course_name": unit.name if unit else "",
                    "term_id": str(term.id) if term else None,
                    "term": term.name if term else None,
                    **_stats(bucket, t),
                }
            )
        courses.sort(key=lambda c: (c["term"] or "", c["course_code"]))
        out_goals.append(
            {
                "id": str(goal.id),
                "code": goal.code,
                "title": goal.title,
                "description": goal.description,
                "mapped_criteria": mapped_counts.get(goal.id, 0),
                "overall": _stats(overall[goal.id], t) if goal.id in overall else None,
                "courses": courses,
            }
        )
    return {
        "thresholds": t.as_dict(),
        "results_counted": results_used,
        "goals": out_goals,
    }


CSV_COLUMNS = (
    "goal_code",
    "goal_title",
    "term",
    "course_code",
    "course_name",
    "students_assessed",
    "mean_percent",
    "below_count",
    "below_share",
    "meets_count",
    "meets_share",
    "exceeds_count",
    "exceeds_share",
    "meets_or_exceeds_share",
    "meets_threshold",
    "exceeds_threshold",
)

_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def defuse(value: object) -> object:
    """Stop a spreadsheet from running a cell as a formula: text starting
    with = + - @ tab or carriage return gets a leading quote mark."""
    if isinstance(value, str) and value.startswith(_FORMULA_START):
        return "'" + value
    return value


def report_csv(data: dict[str, Any]) -> str:
    """Anonymised counts only: no student names, emails or ids."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(CSV_COLUMNS)
    t = data["thresholds"]
    for goal in data["goals"]:
        rows = [{**c, "term": c["term"] or ""} for c in goal["courses"]]
        if goal["overall"] is not None:
            rows.append(
                {
                    **goal["overall"],
                    "term": "",
                    "course_code": "",
                    "course_name": "All courses",
                }
            )
        for row in rows:
            cells = [
                goal["code"],
                goal["title"],
                row["term"],
                row["course_code"],
                row["course_name"],
                row["students_assessed"],
                row["mean_percent"],
                row["below_count"],
                row["below_share"],
                row["meets_count"],
                row["meets_share"],
                row["exceeds_count"],
                row["exceeds_share"],
                row["meets_or_exceeds_share"],
                t["meets_at"],
                t["exceeds_at"],
            ]
            writer.writerow(["" if c is None else defuse(c) for c in cells])
    return buffer.getvalue()
