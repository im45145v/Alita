"""Per-student viva accommodations, set by course staff.

Course faculty (for the courses they teach) and institution admins (for any
course in their institution) can read and set them. A course or student from
another institution or course is not found. Every change is audited; the
staff note's text is never written to the audit log.
"""

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from alita import accommodations, audit, services
from alita.deps import DbSession, Principal, not_found, require
from alita.models import OrgUnit, UnitMembership, User, VivaAccommodation
from alita.permissions import Perm

router = APIRouter(prefix="/api/v1", tags=["accommodations"])

Staff = Annotated[Principal, Depends(require(Perm.ACCOMMODATIONS_MANAGE))]


def _rid(request: Request) -> str | None:
    return getattr(request.state, "request_id", None)


def staff_course(db: DbSession, principal: Principal, course_id: uuid.UUID) -> OrgUnit:
    """The course, if this person is its faculty or an institution admin."""
    course = services.get_course(db, principal, course_id)
    if principal.can(Perm.MEMBERS_MANAGE):
        return course  # institution admin: any course in their institution
    if principal.can(Perm.ASSIGNMENT_MANAGE) and course.id in services.course_ids_for(
        db, principal, "faculty"
    ):
        return course
    raise not_found()


SELF_MESSAGE = (
    "You cannot set or remove your own accommodations. Ask another member "
    "of course staff or an institution admin."
)


def refuse_self(principal: Principal, student_id: uuid.UUID) -> None:
    """Staff who are also enrolled as a student never decide their own."""
    if student_id == principal.user_id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, SELF_MESSAGE)


def _enrolled_student(
    db: DbSession, course: OrgUnit, student_id: uuid.UUID
) -> User | None:
    return db.scalar(
        select(User)
        .join(UnitMembership, UnitMembership.user_id == User.id)
        .where(
            UnitMembership.institution_id == course.institution_id,
            UnitMembership.unit_id == course.id,
            UnitMembership.user_id == student_id,
            UnitMembership.role == "student",
        )
    )


@router.get("/courses/{course_id}/accommodations")
def list_accommodations(
    course_id: uuid.UUID, principal: Staff, db: DbSession
) -> dict[str, Any]:
    course = staff_course(db, principal, course_id)
    students = db.scalars(
        select(User)
        .join(UnitMembership, UnitMembership.user_id == User.id)
        .where(
            UnitMembership.institution_id == principal.institution_id,
            UnitMembership.unit_id == course.id,
            UnitMembership.role == "student",
        )
        .order_by(User.display_name)
    ).all()
    rows = {
        a.student_id: a
        for a in db.scalars(
            select(VivaAccommodation).where(
                VivaAccommodation.institution_id == principal.institution_id,
                VivaAccommodation.course_id == course.id,
            )
        )
    }
    return {
        "course": {"id": str(course.id), "code": course.code, "name": course.name},
        "time_multipliers": list(accommodations.TIME_MULTIPLIERS),
        "students": [
            {
                "student": {"id": str(s.id), "name": s.display_name, "email": s.email},
                "accommodation": accommodations.staff_view(rows.get(s.id)),
                # The person viewing is this student: they cannot change it.
                "is_self": s.id == principal.user_id,
            }
            for s in students
        ],
    }


class AccommodationBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    time_multiplier: float = 1.0
    typed_allowed: bool = False
    note: str = Field(default="", max_length=accommodations.NOTE_MAX_CHARS)

    @field_validator("time_multiplier")
    @classmethod
    def _offered(cls, value: float) -> float:
        if value not in accommodations.TIME_MULTIPLIERS:
            allowed = ", ".join(f"{m:g}" for m in accommodations.TIME_MULTIPLIERS)
            raise ValueError(f"must be one of {allowed}")
        return value


def _values(acc: VivaAccommodation | None) -> dict[str, Any]:
    if acc is None:
        return {"time_multiplier": 1.0, "typed_allowed": False}
    return {
        "time_multiplier": acc.time_multiplier,
        "typed_allowed": acc.typed_allowed,
    }


@router.put("/courses/{course_id}/accommodations/{student_id}")
def set_accommodation(
    course_id: uuid.UUID,
    student_id: uuid.UUID,
    body: AccommodationBody,
    request: Request,
    principal: Staff,
    db: DbSession,
) -> dict[str, Any]:
    course = staff_course(db, principal, course_id)
    if _enrolled_student(db, course, student_id) is None:
        raise not_found()
    refuse_self(principal, student_id)
    acc = accommodations.for_student(
        db, principal.institution_id, course.id, student_id
    )
    before = _values(acc)
    note = body.note.strip()
    note_changed = note != (acc.staff_note if acc else "")
    if acc is None:
        acc = VivaAccommodation(
            institution_id=principal.institution_id,
            course_id=course.id,
            student_id=student_id,
        )
        db.add(acc)
    acc.time_multiplier = body.time_multiplier
    acc.typed_allowed = body.typed_allowed
    acc.staff_note = note
    acc.updated_by = principal.user_id
    try:
        db.flush()
    except IntegrityError as exc:  # someone else saved it at the same moment
        db.rollback()
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Someone else changed this accommodation. Reload and try again.",
        ) from exc
    audit.record(
        db,
        institution_id=principal.institution_id,
        actor_id=principal.user_id,
        action="accommodation.set",
        target_type="user",
        target_id=student_id,
        request_id=_rid(request),
        details={
            "course_id": str(course.id),
            "before": before,
            "after": _values(acc),
            # The note may hold health details: record only that it changed.
            "note_changed": note_changed,
        },
    )
    db.commit()
    db.refresh(acc)
    return {
        "student_id": str(student_id),
        "accommodation": accommodations.staff_view(acc),
    }


@router.delete("/courses/{course_id}/accommodations/{student_id}")
def remove_accommodation(
    course_id: uuid.UUID,
    student_id: uuid.UUID,
    request: Request,
    principal: Staff,
    db: DbSession,
) -> dict[str, Any]:
    course = staff_course(db, principal, course_id)
    acc = accommodations.for_student(
        db, principal.institution_id, course.id, student_id
    )
    if acc is None:
        raise not_found()
    refuse_self(principal, student_id)
    before = _values(acc)
    db.delete(acc)
    audit.record(
        db,
        institution_id=principal.institution_id,
        actor_id=principal.user_id,
        action="accommodation.removed",
        target_type="user",
        target_id=student_id,
        request_id=_rid(request),
        details={"course_id": str(course.id), "before": before},
    )
    db.commit()
    return {"student_id": str(student_id), "accommodation": None}
