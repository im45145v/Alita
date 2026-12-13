"""Bulk roster import: CSV in, people enrolled, setup links out.

An institution admin pastes or uploads a CSV of students and faculty. The
import is planned first (nothing is written) so the admin sees exactly what
will happen, row by row, and then applied in one transaction. If any row has
an error, nothing is applied.

Columns (header row required, names are case-insensitive):

* ``email`` (required)
* ``name`` (required for people who don't have an account yet)
* ``role``: ``student`` or ``faculty`` (required). Admin roles are never
  granted by import; they stay a deliberate, one-by-one decision.
* ``courses``: course or section codes in this institution, separated by
  ``;`` (optional). Alias: ``course``.
* ``roll_number``: the institution's own identifier (optional). Aliases:
  ``roll``, ``external_ref``.

New people get an account with no password and a one-time setup link,
unless the institution allows only its own sign-in for their email domain
(``alita.sign_in_policy``): they sign in with the institution account. An
email that already has an account at another institution is refused: emails
are global in Alita and login picks one institution, so linking accounts
across tenants needs SSO (next priority), not a CSV.
"""

from __future__ import annotations

import csv
import io
import re
import secrets
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from alita import oidc, rls, sign_in_policy
from alita.config import settings
from alita.models import (
    AccountSetupToken,
    Institution,
    Membership,
    OrgUnit,
    UnitMembership,
    User,
)
from alita.security import hash_token

MAX_ROWS = 2000
MAX_CSV_CHARS = 512_000
IMPORTABLE_ROLES = ("student", "faculty")
ENROLLABLE_KINDS = ("course", "section")
_EMAIL = re.compile(r"^[^@\s,;<>\"]+@[^@\s,;<>\"]+\.[A-Za-z]{2,}$")
_ALIASES = {
    "email": "email",
    "e-mail": "email",
    "name": "name",
    "full name": "name",
    "display name": "name",
    "role": "role",
    "courses": "courses",
    "course": "courses",
    "roll_number": "roll_number",
    "roll number": "roll_number",
    "roll": "roll_number",
    "external_ref": "roll_number",
}


class RosterFormatError(ValueError):
    """The file as a whole can't be read (as opposed to one bad row)."""


@dataclass
class RowPlan:
    line: int
    email: str
    name: str
    role: str
    courses: list[str]
    roll_number: str
    action: str = "unchanged"  # create | update | unchanged | error
    errors: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    user_id: uuid.UUID | None = None
    new_courses: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "line": self.line,
            "email": self.email,
            "name": self.name,
            "role": self.role,
            "courses": self.courses,
            "roll_number": self.roll_number,
            "action": self.action,
            "errors": self.errors,
            "notes": self.notes,
        }


def now() -> datetime:
    return datetime.now(UTC)


def parse(text: str) -> list[RowPlan]:
    if len(text) > MAX_CSV_CHARS:
        raise RosterFormatError(
            f"The file is too large. Split it into files under "
            f"{MAX_CSV_CHARS // 1000} KB."
        )
    text = text.lstrip("﻿")
    if not text.strip():
        raise RosterFormatError("The file is empty.")
    reader = csv.reader(io.StringIO(text))
    try:
        header = next(reader)
    except (StopIteration, csv.Error) as exc:
        raise RosterFormatError("The header row could not be read.") from exc
    columns: list[str | None] = [_ALIASES.get(h.strip().lower()) for h in header]
    missing = [c for c in ("email", "role") if c not in columns]
    if missing:
        raise RosterFormatError(
            "The header row needs these columns: " + ", ".join(missing) + "."
        )
    rows: list[RowPlan] = []
    try:
        for record in reader:
            if not any(cell.strip() for cell in record):
                continue
            if len(rows) >= MAX_ROWS:
                raise RosterFormatError(
                    f"The file has more than {MAX_ROWS} people. Split it into "
                    "smaller files."
                )
            values: dict[str, str] = {}
            for col, cell in zip(columns, record, strict=False):
                if col and col not in values:
                    values[col] = cell.strip()
            courses = [
                c.strip().upper()
                for c in re.split(r"[;|]", values.get("courses", ""))
                if c.strip()
            ]
            rows.append(
                RowPlan(
                    line=reader.line_num,
                    email=values.get("email", "").lower(),
                    name=" ".join(values.get("name", "").split()),
                    role=values.get("role", "").lower(),
                    courses=list(dict.fromkeys(courses)),
                    roll_number=values.get("roll_number", ""),
                )
            )
    except csv.Error as exc:
        raise RosterFormatError(
            f"Line {reader.line_num} could not be read: {exc}."
        ) from exc
    if not rows:
        raise RosterFormatError("The file has a header row but no people.")
    return rows


def plan(db: Session, institution_id: uuid.UUID, rows: list[RowPlan]) -> None:
    """Fill in each row's action, errors and notes. Writes nothing."""
    units = {
        u.code.upper(): u
        for u in db.scalars(
            select(OrgUnit).where(
                OrgUnit.institution_id == institution_id,
                OrgUnit.kind.in_(ENROLLABLE_KINDS),
            )
        )
    }
    emails = [r.email for r in rows if r.email]
    users = {u.email: u for u in db.scalars(select(User).where(User.email.in_(emails)))}
    signs_in_with_sso = oidc.linked_users(db, [u.id for u in users.values()])
    institution_only = _institution_only(db, institution_id, emails)
    user_ids = [u.id for u in users.values()]
    memberships: dict[uuid.UUID, list[Membership]] = {}
    for m in db.scalars(
        select(Membership).where(
            Membership.institution_id == institution_id,
            Membership.user_id.in_(user_ids),
        )
    ):
        memberships.setdefault(m.user_id, []).append(m)
    enrolled = {
        (um.user_id, um.unit_id, um.role)
        for um in db.scalars(
            select(UnitMembership).where(
                UnitMembership.institution_id == institution_id,
                UnitMembership.user_id.in_(user_ids),
            )
        )
    }
    rolls: dict[str, uuid.UUID] = {
        ref.upper(): uid
        for uid, ref in db.execute(
            select(Membership.user_id, Membership.external_ref).where(
                Membership.institution_id == institution_id,
                Membership.external_ref.is_not(None),
            )
        ).all()
        if ref
    }
    seen_emails: dict[str, int] = {}
    seen_rolls: dict[str, int] = {}

    for row in rows:
        errors = row.errors
        if not row.email:
            errors.append("Email is missing.")
        elif len(row.email) > 254 or not _EMAIL.match(row.email):
            errors.append("Email doesn't look valid.")
        elif row.email in seen_emails:
            errors.append(f"Same email as line {seen_emails[row.email]}.")
        else:
            seen_emails[row.email] = row.line
        if row.role not in IMPORTABLE_ROLES:
            errors.append("Role must be student or faculty.")
        if len(row.name) > 200:
            errors.append("Name is longer than 200 characters.")
        if len(row.roll_number) > 80:
            errors.append("Roll number is longer than 80 characters.")
        roll_key = row.roll_number.upper()
        if roll_key:
            if roll_key in seen_rolls:
                errors.append(f"Same roll number as line {seen_rolls[roll_key]}.")
            else:
                seen_rolls[roll_key] = row.line
        unknown = [c for c in row.courses if c not in units]
        if unknown:
            errors.append("Unknown course or section code: " + ", ".join(unknown) + ".")

        user = users.get(row.email)
        if user is None:
            if not row.name:
                errors.append("Name is needed for a new account.")
            if roll_key and roll_key in rolls:
                errors.append("Roll number already belongs to someone else here.")
            row.action = "create"
            row.new_courses = list(row.courses)
            if row.email in institution_only:
                row.notes.append(INSTITUTION_ONLY_NOTE)
        else:
            row.user_id = user.id
            mine = memberships.get(user.id, [])
            if not mine:
                errors.append(
                    "This email already has an Alita account at another "
                    "institution, so it can't be imported here."
                )
            else:
                roles = {m.role_code for m in mine}
                active = {m.role_code for m in mine if m.status == "active"}
                if row.role in roles and row.role not in active:
                    errors.append("This person's membership here is inactive.")
                elif row.role not in roles:
                    errors.append(
                        "This person is already here with another role. Change "
                        "roles by hand, not by import."
                    )
                current = next((m for m in mine if m.role_code == row.role), None)
                if current is not None and roll_key:
                    owner = rolls.get(roll_key)
                    if owner is not None and owner != user.id:
                        errors.append(
                            "Roll number already belongs to someone else here."
                        )
                    elif current.external_ref and (
                        current.external_ref.upper() != roll_key
                    ):
                        errors.append(
                            f"Roll number differs from the one on file "
                            f"({current.external_ref})."
                        )
                if row.name and row.name != user.display_name:
                    row.notes.append(
                        f"Name on file is {user.display_name}; it stays as is."
                    )
                if row.email in institution_only:
                    row.notes.append(INSTITUTION_ONLY_NOTE)
                elif user.password_hash is None and user.id not in signs_in_with_sso:
                    row.notes.append("Account not set up yet.")
                row.new_courses = (
                    [
                        c
                        for c in row.courses
                        if (user.id, units[c].id, row.role) not in enrolled
                    ]
                    if not unknown
                    else []
                )
                needs_roll = bool(
                    current is not None and roll_key and not current.external_ref
                )
                row.action = "update" if row.new_courses or needs_roll else "unchanged"
        if errors:
            row.action = "error"


INSTITUTION_ONLY_NOTE = (
    "Signs in with the institution account only, so no setup link is issued."
)


def _institution_only(
    db: Session, institution_id: uuid.UUID, emails: list[str]
) -> set[str]:
    institution = db.get(Institution, institution_id)
    if institution is None:
        return set()
    return sign_in_policy.covered_emails(db, institution, emails)


def summary(rows: list[RowPlan]) -> dict[str, int]:
    counts = {"rows": len(rows), "create": 0, "update": 0, "unchanged": 0, "error": 0}
    for r in rows:
        counts[r.action] += 1
    return counts


def issue_setup_token(
    db: Session,
    *,
    institution_id: uuid.UUID,
    user_id: uuid.UUID,
    created_by: uuid.UUID | None,
) -> tuple[str, datetime]:
    """Revoke the person's earlier links and issue a fresh one."""
    db.execute(
        update(AccountSetupToken)
        .where(
            AccountSetupToken.user_id == user_id,
            AccountSetupToken.used_at.is_(None),
            AccountSetupToken.revoked_at.is_(None),
        )
        .values(revoked_at=now())
    )
    token = secrets.token_urlsafe(32)
    expires = now() + timedelta(hours=settings.setup_link_ttl_hours)
    db.add(
        AccountSetupToken(
            institution_id=institution_id,
            user_id=user_id,
            token_hash=hash_token(token),
            created_by=created_by,
            expires_at=expires,
        )
    )
    return token, expires


def setup_link(token: str) -> str:
    # The token sits in the URL fragment, which browsers never send to a
    # server or put in a Referer header.
    return f"{settings.web_base_url}/#/setup-password/{token}"


def apply(
    db: Session,
    institution_id: uuid.UUID,
    rows: list[RowPlan],
    actor_id: uuid.UUID,
) -> list[dict[str, Any]]:
    """Apply planned rows (all must be error-free). Returns setup links for
    accounts created now. The caller commits."""
    assert all(r.action != "error" for r in rows)
    units = {
        u.code.upper(): u
        for u in db.scalars(
            select(OrgUnit).where(
                OrgUnit.institution_id == institution_id,
                OrgUnit.kind.in_(ENROLLABLE_KINDS),
            )
        )
    }
    links: list[dict[str, Any]] = []
    # People who may only use institution sign-in get no setup link.
    institution_only = _institution_only(db, institution_id, [r.email for r in rows])
    for row in rows:
        if row.action == "unchanged":
            continue
        if row.action == "create":
            user = User(email=row.email, display_name=row.name, password_hash=None)
            db.add(user)
            db.flush()
            db.add(
                Membership(
                    institution_id=institution_id,
                    user_id=user.id,
                    role_code=row.role,
                    external_ref=row.roll_number or None,
                )
            )
            row.user_id = user.id
            if row.email not in institution_only:
                token, expires = issue_setup_token(
                    db,
                    institution_id=institution_id,
                    user_id=user.id,
                    created_by=actor_id,
                )
                links.append(
                    {
                        "user_id": str(user.id),
                        "email": row.email,
                        "name": row.name,
                        "role": row.role,
                        "link": setup_link(token),
                        "expires_at": expires.isoformat(),
                    }
                )
        else:
            assert row.user_id is not None
            membership = db.scalar(
                select(Membership).where(
                    Membership.institution_id == institution_id,
                    Membership.user_id == row.user_id,
                    Membership.role_code == row.role,
                )
            )
            if (
                membership is not None
                and row.roll_number
                and not (membership.external_ref)
            ):
                membership.external_ref = row.roll_number
        for code in row.new_courses:
            db.add(
                UnitMembership(
                    institution_id=institution_id,
                    unit_id=units[code].id,
                    user_id=row.user_id,
                    role=row.role,
                )
            )
    db.flush()
    return links


def find_token(db: Session, token: str) -> AccountSetupToken | None:
    """A usable (unused, unrevoked, unexpired) setup token, else None."""
    if not token or len(token) > 200:
        return None
    token_hash = hash_token(token)
    # Under row-level security only the row with this hash is visible.
    rls.bind(db, setup_token_hash=token_hash)
    row = db.scalar(
        select(AccountSetupToken).where(AccountSetupToken.token_hash == token_hash)
    )
    if row is None or row.used_at is not None or row.revoked_at is not None:
        return None
    expires = row.expires_at
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=UTC)
    return row if expires > now() else None
