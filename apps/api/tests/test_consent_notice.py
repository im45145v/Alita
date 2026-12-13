"""The recording notice at viva consent: what is recorded, who can watch it
and how long it is kept, from the student's own institution's retention
policy, and the notice the student agreed to stored with the consent."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from test_video_viva import _start

from alita import retention
from alita.models import AuditLog, Institution, Interview

KEEP = "Your institution keeps recordings until it deletes them."


def _consent(student: Any, interview_id: str, notice_id: str | None) -> Any:
    body: dict[str, Any] = {
        "camera": True,
        "microphone": True,
        "mic_level_ok": True,
        "consent": True,
    }
    if notice_id is not None:
        body["notice_id"] = notice_id
    return student.post(f"/api/v1/interviews/{interview_id}/device-check", json=body)


def _set_days(db: Session, slug: str, days: int | None) -> None:
    inst = db.scalars(select(Institution).where(Institution.slug == slug)).one()
    retention.set_recording_days(inst, days)
    db.commit()


def _audit_notices(db: Session, interview_id: str) -> list[Any]:
    rows = db.scalars(
        select(AuditLog).where(
            AuditLog.action == "interview.device_check",
            AuditLog.target_id == interview_id,
        )
    ).all()
    return sorted(str((r.details or {}).get("notice")) for r in rows)


def test_without_a_policy_the_notice_says_kept(
    login: Any, session_factory: sessionmaker[Session]
) -> None:
    # Another institution's policy must not reach this student's notice.
    with session_factory() as db:
        _set_days(db, "nbs", 90)
    _, student, ctx = _start(login)
    notice = ctx["interview"]["recording_notice"]
    assert notice["id"] == "keep"
    assert notice["recording_days"] is None
    assert notice["how_long"] == KEEP
    assert "recorded on video" in notice["what"]
    assert "faculty who teach this course" in notice["who"]
    assert "audit log" in notice["who"]
    assert ctx["interview"]["media"]["agreed_notice"] is None

    r = _consent(student, ctx["interview"]["id"], "keep")
    assert r.status_code == 200, r.text
    agreed = r.json()["media"]["agreed_notice"]
    assert agreed == {"id": "keep", "recording_days": None, "how_long": KEEP}
    with session_factory() as db:
        assert _audit_notices(db, ctx["interview"]["id"]) == ["keep"]


def test_notice_states_the_days_and_survives_a_policy_change(
    login: Any, session_factory: sessionmaker[Session]
) -> None:
    admin = login("admin@dim.edu")
    assert (
        admin.put("/api/v1/admin/retention", json={"recording_days": 365})
    ).status_code == 200
    faculty, student, ctx = _start(login)
    interview_id = ctx["interview"]["id"]
    notice = ctx["interview"]["recording_notice"]
    assert notice["id"] == "days:365"
    assert notice["how_long"].startswith(
        "Your recordings are deleted 365 days after your result is released."
    )

    r = _consent(student, interview_id, notice["id"])
    assert r.status_code == 200, r.text
    stored = {
        "id": "days:365",
        "recording_days": 365,
        "how_long": notice["how_long"],
    }
    assert r.json()["media"]["agreed_notice"] == stored

    # The institution shortens retention after the student consented.
    assert (
        admin.put("/api/v1/admin/retention", json={"recording_days": 30})
    ).status_code == 200
    # A later device check (for example after a reload) shows the new notice
    # but does not rewrite what was agreed.
    again = _consent(student, interview_id, "days:30")
    assert again.status_code == 200, again.text
    body = student.get(f"/api/v1/interviews/{interview_id}").json()
    assert body["recording_notice"]["id"] == "days:30"
    assert body["media"]["agreed_notice"] == stored

    # Faculty reviewing the submission see what the student agreed to.
    review = faculty.get(f"/api/v1/submissions/{ctx['sub']['id']}").json()
    assert review["interview"]["media"]["agreed_notice"] == stored
    with session_factory() as db:
        interview = db.get(Interview, uuid.UUID(interview_id))
        assert interview is not None
        assert interview.media["agreed_notice"]["recording_days"] == 365
        # The audit trail keeps the notice shown at each consenting check.
        assert _audit_notices(db, interview_id) == ["days:30", "days:365"]


def test_consent_to_an_outdated_notice_is_refused(
    login: Any, session_factory: sessionmaker[Session]
) -> None:
    _, student, ctx = _start(login)
    interview_id = ctx["interview"]["id"]
    assert ctx["interview"]["recording_notice"]["id"] == "keep"
    # The policy changes while the student has the consent step open.
    with session_factory() as db:
        _set_days(db, "dim", 180)
    r = _consent(student, interview_id, "keep")
    assert r.status_code == 409
    assert "notice has changed" in r.json()["detail"]
    body = student.get(f"/api/v1/interviews/{interview_id}").json()
    assert body["media"]["consented_at"] is None
    assert body["media"]["agreed_notice"] is None
    assert body["recording_notice"]["id"] == "days:180"

    # Consent that names no notice is refused too, so the server never
    # stores a notice the client may not have shown.
    for missing in (None, ""):
        r = _consent(student, interview_id, missing)
        assert r.status_code == 422, r.text
    body = student.get(f"/api/v1/interviews/{interview_id}").json()
    assert body["media"]["consented_at"] is None
    assert body["media"]["agreed_notice"] is None
    with session_factory() as db:
        assert _audit_notices(db, interview_id) == []

    r = _consent(student, interview_id, "days:180")
    assert r.status_code == 200, r.text
    assert r.json()["media"]["agreed_notice"]["recording_days"] == 180
