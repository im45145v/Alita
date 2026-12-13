"""Does the AI mark one group of students differently from the rest?

PRODUCT.md lists model, language and accent bias as a risk, with
per-cohort score-gap monitoring as the next step. This module reads the same
faculty decisions as the AI agreement report (``alita.agreement.load_rows``:
the latest decision per submission and criterion) and, for each group,
reports how far the AI's marks sit from the faculty decision.

Only groups Alita already records, none of them a protected characteristic:

- ``section``: the section (organisation unit of kind ``section``) the
  student is enrolled in. A student in several sections counts in each; a
  student in none is in "No section on record".
- ``viva_mode``: how the viva the AI scored from was answered. "Some answers
  typed instead of recorded" wins over "Typed under an accommodation", which
  wins over "Spoken": one typed fallback answer is enough to put a viva in
  the first group. A run with no viva, or a viva with no answers, is "No
  viva answers".
- ``accommodation``: whether the student had a viva accommodation: one was
  recorded on an answer of that viva, or the student has an active one in
  the assessment's course now.

Nothing here adds or infers gender, caste, religion, language background or
any similar characteristic.

Figures per group (all on each criterion's own scale, so criteria with
different maxima can be pooled):

- ``mean_gap_percent``: mean of ``(ai - final) / max_marks``, in percent.
  Positive means the AI was more generous than faculty for that group.
- ``within_one_band_rate``: share of decisions where the AI's mark and the
  faculty mark fall in the same or a neighbouring band (the rubric's four
  performance bands when the criterion has them, otherwise five equal
  ranges; the same bucketing as ``alita.agreement``).
- ``rest_mean_gap_percent`` and ``gap_vs_rest_points``: the same mean gap
  for every other decision in view, and the group's gap minus it.

Small groups are hidden: a group with fewer than ``MIN_STUDENTS`` students
shows no figures. Because the other groups of a dimension and the overall
figures are on the same page, a single hidden group could be worked out by
subtraction, so further groups (smallest first) are hidden until the hidden
groups of that dimension hold at least ``MIN_STUDENTS`` distinct students
together (a student in two hidden groups counts once).

Blind calibration marks are never read here, so nothing the blind section
withholds can show up in these figures.

A gap is a prompt to look closer, not proof of bias: groups differ in the
work they hand in, and faculty decisions are themselves the yardstick.
"""

from __future__ import annotations

import csv
import io
import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from alita import accommodations
from alita.agreement import (
    BUCKETS_BANDS,
    BUCKETS_FIFTHS,
    DecisionRow,
    _cell,
    bucket,
)
from alita.models import (
    Assignment,
    InterviewTurn,
    OrgUnit,
    UnitMembership,
    VivaAccommodation,
)

MIN_STUDENTS = 5
HIDDEN_SMALL = "fewer_than_min_students"
HIDDEN_COMPLEMENT = "protects_smaller_group"
HIDDEN_NOTES = {
    HIDDEN_SMALL: f"fewer than {MIN_STUDENTS} students",
    HIDDEN_COMPLEMENT: "hidden so a smaller group's figures cannot be worked "
    "out from the rest",
}

DIMENSIONS: tuple[tuple[str, str], ...] = (
    ("section", "Course section"),
    ("viva_mode", "How the viva was answered"),
    ("accommodation", "Viva accommodation"),
)

NO_SECTION = ("none", "No section on record")
MODE_SPOKEN = "spoken"
MODE_TYPED_FALLBACK = "typed_fallback"
MODE_TYPED_ACCOMMODATION = "typed_accommodation"
MODE_NO_VIVA = "no_viva"
MODE_LABELS = {
    MODE_SPOKEN: "Spoken (recorded answers)",
    MODE_TYPED_FALLBACK: "Some answers typed instead of recorded",
    MODE_TYPED_ACCOMMODATION: "Typed under an accommodation",
    MODE_NO_VIVA: "No viva answers",
}
ACCOMMODATION_LABELS = {
    "yes": "Had a viva accommodation",
    "no": "No viva accommodation",
}
_ORDER = {
    "viva_mode": list(MODE_LABELS),
    "accommodation": list(ACCOMMODATION_LABELS),
}


@dataclass
class VivaFacts:
    mode: str = MODE_NO_VIVA
    accommodated: bool = False


@dataclass
class GroupFacts:
    """What the grouping needs, loaded once for a set of decision rows."""

    sections: dict[uuid.UUID, list[tuple[str, str]]] = field(default_factory=dict)
    vivas: dict[uuid.UUID, VivaFacts] = field(default_factory=dict)
    # (course id, student id) with an active accommodation now.
    accommodated_now: set[tuple[uuid.UUID, uuid.UUID]] = field(default_factory=set)
    course_of: dict[uuid.UUID, uuid.UUID] = field(default_factory=dict)


def viva_facts(metas: Iterable[dict[str, Any] | None]) -> VivaFacts:
    """How a viva was answered, from its student turns' meta."""
    modes: set[str] = set()
    accommodated = False
    for meta in metas:
        media = (meta or {}).get("media") or {}
        # Answers from before media was recorded were typed (the same default
        # the offline evaluator uses).
        if media.get("mode", "typed") == "typed":
            modes.add(
                MODE_TYPED_ACCOMMODATION
                if accommodations.typed_by_accommodation({"mode": "typed", **media})
                else MODE_TYPED_FALLBACK
            )
        else:
            modes.add(MODE_SPOKEN)
        accommodated |= bool(media.get("accommodation"))
    for mode in (MODE_TYPED_FALLBACK, MODE_TYPED_ACCOMMODATION, MODE_SPOKEN):
        if mode in modes:
            return VivaFacts(mode, accommodated)
    return VivaFacts(MODE_NO_VIVA, accommodated)


def load_facts(
    db: Session, institution_id: uuid.UUID, rows: list[DecisionRow]
) -> GroupFacts:
    """Sections, viva answers and accommodations for these rows' students.
    Tenant-scoped on every table."""
    facts = GroupFacts()
    students = {r.student_id for r in rows if r.student_id is not None}
    interviews = {r.interview_id for r in rows if r.interview_id is not None}
    assignments = {r.assignment_id for r in rows}
    if not rows:
        return facts
    if students:
        for user_id, unit_id, code, name in db.execute(
            select(UnitMembership.user_id, OrgUnit.id, OrgUnit.code, OrgUnit.name)
            .join(
                OrgUnit,
                (OrgUnit.id == UnitMembership.unit_id)
                & (OrgUnit.institution_id == institution_id),
            )
            .where(
                UnitMembership.institution_id == institution_id,
                UnitMembership.role == "student",
                UnitMembership.user_id.in_(students),
                OrgUnit.kind == "section",
            )
        ):
            facts.sections.setdefault(user_id, []).append(
                (str(unit_id), f"{name} ({code})")
            )
    if interviews:
        metas: dict[uuid.UUID, list[dict[str, Any] | None]] = {
            i: [] for i in interviews
        }
        for interview_id, meta in db.execute(
            select(InterviewTurn.interview_id, InterviewTurn.meta)
            .where(
                InterviewTurn.institution_id == institution_id,
                InterviewTurn.interview_id.in_(interviews),
                InterviewTurn.speaker == "student",
            )
            .order_by(InterviewTurn.interview_id, InterviewTurn.sequence)
        ):
            metas[interview_id].append(meta)
        facts.vivas = {i: viva_facts(m) for i, m in metas.items()}
    facts.course_of = {
        aid: cid
        for aid, cid in db.execute(
            select(Assignment.id, Assignment.course_id).where(
                Assignment.institution_id == institution_id,
                Assignment.id.in_(assignments),
            )
        )
    }
    if students:
        for acc in db.scalars(
            select(VivaAccommodation).where(
                VivaAccommodation.institution_id == institution_id,
                VivaAccommodation.student_id.in_(students),
                VivaAccommodation.course_id.in_(set(facts.course_of.values())),
            )
        ):
            if accommodations.applied(acc) is not None:
                facts.accommodated_now.add((acc.course_id, acc.student_id))
    return facts


def groups_of(row: DecisionRow, facts: GroupFacts) -> dict[str, list[tuple[str, str]]]:
    """The (key, label) groups one decision falls in, per dimension."""
    viva = (
        facts.vivas.get(row.interview_id, VivaFacts())
        if row.interview_id is not None
        else VivaFacts()
    )
    sections = facts.sections.get(row.student_id) if row.student_id else None
    course = facts.course_of.get(row.assignment_id)
    accommodated = viva.accommodated or (
        course is not None
        and row.student_id is not None
        and (course, row.student_id) in facts.accommodated_now
    )
    acc_key = "yes" if accommodated else "no"
    return {
        "section": sorted(sections) if sections else [NO_SECTION],
        "viva_mode": [(viva.mode, MODE_LABELS[viva.mode])],
        "accommodation": [(acc_key, ACCOMMODATION_LABELS[acc_key])],
    }


def within_one_band(row: DecisionRow) -> bool:
    scheme = BUCKETS_BANDS if row.has_bands else BUCKETS_FIFTHS
    return (
        abs(
            bucket(row.ai_marks, row.max_marks, scheme)
            - bucket(row.final_marks, row.max_marks, scheme)
        )
        <= 1
    )


def _gap_percent(row: DecisionRow) -> float:
    return 100 * row.diff / row.max_marks if row.max_marks > 0 else 0.0


def gap_metrics(rows: list[DecisionRow]) -> dict[str, Any]:
    n = len(rows)
    if n == 0:
        return {
            "students": 0,
            "decisions": 0,
            "mean_gap_percent": None,
            "within_one_band_rate": None,
        }
    return {
        "students": len({r.student_id for r in rows}),
        "decisions": n,
        "mean_gap_percent": round(sum(_gap_percent(r) for r in rows) / n, 1),
        "within_one_band_rate": round(
            sum(1 for r in rows if within_one_band(r)) / n, 3
        ),
    }


def _hidden_keys(students: dict[str, set[uuid.UUID | None]]) -> dict[str, str]:
    """Which groups of one dimension to hide, and why, from each group's set of
    students. A student can be in several groups (sections, or vivas answered
    differently on two assessments), so the hidden groups are counted by
    distinct students across all of them, never by adding group sizes."""
    hidden = {k: HIDDEN_SMALL for k, s in students.items() if len(s) < MIN_STUDENTS}
    if not hidden:
        return hidden
    shown = sorted((len(s), k) for k, s in students.items() if k not in hidden)
    covered: set[uuid.UUID | None] = set().union(*(students[k] for k in hidden))
    while shown and len(covered) < MIN_STUDENTS:
        _, k = shown.pop(0)
        hidden[k] = HIDDEN_COMPLEMENT
        covered |= students[k]
    return hidden


def report(rows: list[DecisionRow], facts: GroupFacts) -> dict[str, Any]:
    tagged = [(r, groups_of(r, facts)) for r in rows]
    dimensions = []
    for dim, dim_label in DIMENSIONS:
        members: dict[str, list[DecisionRow]] = {}
        labels: dict[str, str] = {}
        for r, groups in tagged:
            for key, label in groups[dim]:
                members.setdefault(key, []).append(r)
                labels[key] = label
        students = {k: {r.student_id for r in rs} for k, rs in members.items()}
        hidden = _hidden_keys(students)
        order = _ORDER.get(dim)
        keys = (
            [k for k in order if k in members]
            if order
            else sorted(
                members, key=lambda k: (k == NO_SECTION[0], labels[k].lower(), k)
            )
        )
        shown: list[dict[str, Any]] = []
        for key in keys:
            if key in hidden:
                shown.append(
                    {
                        "key": key,
                        "label": labels[key],
                        "hidden": hidden[key],
                        "note": HIDDEN_NOTES[hidden[key]],
                        "students": None,
                        "decisions": None,
                        "mean_gap_percent": None,
                        "within_one_band_rate": None,
                        "rest_mean_gap_percent": None,
                        "gap_vs_rest_points": None,
                    }
                )
                continue
            in_group = {id(r) for r in members[key]}
            group = gap_metrics(members[key])
            rest = gap_metrics([r for r in rows if id(r) not in in_group])
            gap_vs_rest = (
                None
                if rest["mean_gap_percent"] is None
                else round(group["mean_gap_percent"] - rest["mean_gap_percent"], 1)
            )
            shown.append(
                {
                    "key": key,
                    "label": labels[key],
                    "hidden": None,
                    "note": None,
                    **group,
                    "rest_mean_gap_percent": rest["mean_gap_percent"],
                    "gap_vs_rest_points": gap_vs_rest,
                }
            )
        dimensions.append({"key": dim, "label": dim_label, "groups": shown})
    return {
        "min_students": MIN_STUDENTS,
        "overall": gap_metrics(rows),
        "dimensions": dimensions,
    }


CSV_COLUMNS = (
    "dimension",
    "group",
    "students",
    "decisions",
    "mean_gap_percent_of_max",
    "within_one_band_rate",
    "rest_mean_gap_percent_of_max",
    "gap_vs_rest_points",
    "note",
)


def _num(value: float | int | None) -> str:
    return "" if value is None else f"{value:g}"


def to_csv(gap: dict[str, Any]) -> str:
    """One row per group. Hidden groups carry the note and no figures. No
    student names or ids."""
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(CSV_COLUMNS)
    for dim in gap["dimensions"]:
        for g in dim["groups"]:
            writer.writerow(
                [
                    _cell(dim["label"]),
                    _cell(g["label"]),
                    _num(g["students"]),
                    _num(g["decisions"]),
                    _num(g["mean_gap_percent"]),
                    _num(g["within_one_band_rate"]),
                    _num(g["rest_mean_gap_percent"]),
                    _num(g["gap_vs_rest_points"]),
                    _cell(g["note"] or ""),
                ]
            )
    return out.getvalue()
