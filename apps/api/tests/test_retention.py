"""Retention and deletion of viva recordings (alita.retention).

Runs on SQLite by default and, with ALITA_TEST_RLS_PG_URL, on PostgreSQL
with the purge acting as alita_app under row-level security (the append-only
triggers and grants are then real)."""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, event, func, select
from sqlalchemy.orm import Session, sessionmaker

from alita import database, retention, services
from alita.models import (
    Assignment,
    AuditLog,
    EvaluationRun,
    Institution,
    Interview,
    InterviewTurn,
    OrgUnit,
    RecordingDeletion,
    Result,
    Submission,
    SubmissionVersion,
    User,
)
from alita.seed import _principal
from alita.storage import get_store

NOW = datetime(2027, 6, 1, 12, 0, tzinfo=UTC)
EVIDENCE = (
    "interview_turns",
    "audit_logs",
    "score_decisions",
    "criterion_recommendations",
    "recording_deletions",
    "results",
)


@dataclass
class Viva:
    institution_id: uuid.UUID
    submission_id: uuid.UUID
    interview_id: uuid.UUID
    keys: dict[int, str]  # student turn sequence -> storage key


def _make_viva(
    db: Session,
    *,
    slug: str = "dim",
    student: str = "kabir@dim.edu",
    faculty: str = "ananya.rao@dim.edu",
    course: str = "SM-401",
    released_days_ago: float | None,
    key_owner: uuid.UUID | None = None,
    stored_key_prefix: str = "",
) -> Viva:
    """A completed recorded viva with two answers on disk, released
    ``released_days_ago`` before NOW (or not released)."""
    inst = db.scalars(select(Institution).where(Institution.slug == slug)).one()
    stu = db.scalars(select(User).where(User.email == student)).one()
    fac = db.scalars(select(User).where(User.email == faculty)).one()
    unit = db.scalars(
        select(OrgUnit).where(OrgUnit.institution_id == inst.id, OrgUnit.code == course)
    ).one()
    assignment = Assignment(
        institution_id=inst.id,
        course_id=unit.id,
        created_by=fac.id,
        title=f"Retention test {uuid.uuid4().hex[:6]}",
        kind="term_project",
        brief="Test",
        viva_required=True,
        viva_question_count=2,
        status="published",
        published_at=NOW - timedelta(days=500),
    )
    db.add(assignment)
    db.flush()
    rubric = services.write_rubric(
        db,
        _principal(db, fac, inst, "faculty"),
        assignment,
        services.template_criteria("mba_term_project"),
        "mba_term_project",
    )
    services.publish_rubric(db, rubric)
    released = released_days_ago is not None
    submission = Submission(
        institution_id=inst.id,
        assignment_id=assignment.id,
        student_id=stu.id,
        status="released" if released else "under_review",
    )
    db.add(submission)
    db.flush()
    version = SubmissionVersion(
        institution_id=inst.id, submission_id=submission.id, version=1
    )
    interview = Interview(
        institution_id=inst.id,
        submission_id=submission.id,
        student_id=stu.id,
        state="completed",
        max_questions=2,
        started_at=NOW - timedelta(days=480),
        completed_at=NOW - timedelta(days=480),
    )
    db.add_all([version, interview])
    db.flush()
    store = get_store()
    keys: dict[int, str] = {}
    for n in (1, 2):
        db.add(
            InterviewTurn(
                institution_id=inst.id,
                interview_id=interview.id,
                sequence=2 * n - 1,
                speaker="examiner",
                content=f"Question {n}",
            )
        )
        key = store.put(key_owner or inst.id, b"\x1a\x45\xdf\xa3" * 600, ".webm")
        keys[2 * n] = key
        db.add(
            InterviewTurn(
                institution_id=inst.id,
                interview_id=interview.id,
                sequence=2 * n,
                speaker="student",
                content=f"My answer {n} about the market entry.",
                meta={
                    "media": {
                        "mode": "video",
                        "storage_key": stored_key_prefix + key,
                        "content_type": "video/webm",
                    }
                },
            )
        )
    if released:
        run = EvaluationRun(
            institution_id=inst.id,
            submission_id=submission.id,
            submission_version_id=version.id,
            rubric_version_id=rubric.id,
            interview_id=interview.id,
            provider="heuristic",
            model="test",
        )
        db.add(run)
        db.flush()
        db.add(
            Result(
                institution_id=inst.id,
                submission_id=submission.id,
                evaluation_run_id=run.id,
                total_marks=70,
                max_marks=100,
                grade="B",
                released_by=fac.id,
                released_at=NOW - timedelta(days=released_days_ago or 0),
            )
        )
    db.commit()
    return Viva(inst.id, submission.id, interview.id, keys)


def _set_days(db: Session, slug: str, days: int | None) -> None:
    inst = db.scalars(select(Institution).where(Institution.slug == slug)).one()
    retention.set_recording_days(inst, days)
    db.commit()


def _exists(key: str) -> bool:
    return get_store().path(key).exists()


def _evidence_counts(db: Session) -> dict[str, Any]:
    turns = db.scalars(select(InterviewTurn).order_by(InterviewTurn.id)).all()
    return {
        "turns": [(t.id, t.content, t.meta) for t in turns],
        "results": db.scalar(select(func.count()).select_from(Result)),
    }


@pytest.fixture
def statements(worker_factory: sessionmaker[Session]) -> Iterator[list[str]]:
    """Every SQL statement the purge's sessions send."""
    engine = worker_factory.kw["bind"]
    assert isinstance(engine, Engine)
    seen: list[str] = []

    def capture(conn, cursor, statement, params, context, executemany):  # type: ignore[no-untyped-def]
        seen.append(statement)

    event.listen(engine, "before_cursor_execute", capture)
    try:
        yield seen
    finally:
        event.remove(engine, "before_cursor_execute", capture)


def _changes_evidence(statements: list[str]) -> list[str]:
    pattern = re.compile(
        r"^\s*(UPDATE|DELETE\s+FROM|TRUNCATE)\s+\"?(" + "|".join(EVIDENCE) + r")\b",
        re.IGNORECASE,
    )
    return [s for s in statements if pattern.search(s)]


# ---------------------------------------------------------------------------
# Policy


def test_default_policy_keeps_everything(
    session_factory: sessionmaker[Session], worker_factory: sessionmaker[Session]
) -> None:
    with session_factory() as db:
        viva = _make_viva(db, released_days_ago=3000)
    results = retention.purge(worker_factory, now=NOW)
    assert {r.institution for r in results} == {"dim", "nbs"}
    assert all(r.policy_days is None and r.recorded == 0 for r in results)
    assert all(_exists(k) for k in viva.keys.values())
    with session_factory() as db:
        assert db.scalar(select(func.count()).select_from(RecordingDeletion)) == 0
        assert not db.scalars(
            select(AuditLog).where(AuditLog.action == retention.PURGE_ACTION)
        ).all()


@pytest.mark.parametrize("stored", [5, 29, 3651, "365", True, None, 365.0])
def test_invalid_stored_policy_means_keep(
    session_factory: sessionmaker[Session], stored: object
) -> None:
    with session_factory() as db:
        inst = db.scalars(select(Institution).where(Institution.slug == "dim")).one()
        inst.configuration = {"retention": {"recording_days": stored}}
        assert retention.recording_days(inst) is None
        inst.configuration = {"retention": "365"}
        assert retention.recording_days(inst) is None
        inst.configuration = {"retention": {"recording_days": 30}}
        assert retention.recording_days(inst) == 30
        with pytest.raises(ValueError):
            retention.set_recording_days(inst, 29)


def test_admin_sets_policy_with_minimum_and_audit(
    login: Any, session_factory: sessionmaker[Session]
) -> None:
    admin = login("admin@dim.edu")
    view = admin.get("/api/v1/admin/retention").json()
    assert view["recording_days"] is None
    assert view["minimum_days"] == retention.MIN_DAYS
    assert view["next_purge"] is None and view["last_purge"] is None
    for bad in (0, 29, 3651):
        r = admin.put("/api/v1/admin/retention", json={"recording_days": bad})
        assert r.status_code == 422, bad
    r = admin.put("/api/v1/admin/retention", json={"recording_days": 30})
    assert r.status_code == 200, r.text
    assert r.json()["recording_days"] == 30
    assert r.json()["next_purge"]["deleted"] == 0
    r = admin.put("/api/v1/admin/retention", json={"recording_days": None})
    assert r.json()["recording_days"] is None
    assert (
        admin.put("/api/v1/admin/retention", json={"recording_days": 30, "x": 1})
    ).status_code == 422

    faculty = login("ananya.rao@dim.edu")
    assert (
        faculty.put("/api/v1/admin/retention", json={"recording_days": 30})
    ).status_code == 403
    assert faculty.get("/api/v1/admin/retention").status_code == 403
    student = login("kabir@dim.edu")
    assert student.get("/api/v1/admin/retention").status_code == 403

    with session_factory() as db:
        changes = db.scalars(
            select(AuditLog)
            .where(AuditLog.action == retention.POLICY_ACTION)
            .order_by(AuditLog.occurred_at)
        ).all()
        assert [(a.details["from_days"], a.details["to_days"]) for a in changes] == [
            (None, 30),
            (30, None),
        ]
        dim, nbs = (
            db.scalars(select(Institution).where(Institution.slug == s)).one()
            for s in ("dim", "nbs")
        )
        assert dim.configuration["retention"] == {"recording_days": None}
        # Other settings stay; another institution is untouched.
        assert dim.configuration["programme_label"] == "PGP"
        assert "retention" not in (nbs.configuration or {})


# ---------------------------------------------------------------------------
# Purge


def test_purge_deletes_only_released_recordings_past_the_policy(
    session_factory: sessionmaker[Session],
    worker_factory: sessionmaker[Session],
    statements: list[str],
) -> None:
    with session_factory() as db:
        old = _make_viva(db, released_days_ago=400)
        recent = _make_viva(db, released_days_ago=10)
        unreleased = _make_viva(db, released_days_ago=None)
        _set_days(db, "dim", 365)
        before = _evidence_counts(db)
    statements.clear()

    [result] = retention.purge(worker_factory, slug="dim", now=NOW)
    assert (result.deleted, result.already_missing) == (2, 0)
    assert (result.not_yet_due, result.kept_unreleased) == (2, 2)
    assert not any(_exists(k) for k in old.keys.values())
    assert all(_exists(k) for k in recent.keys.values())
    assert all(_exists(k) for k in unreleased.keys.values())

    # Nothing evidence-like was updated or deleted (on PostgreSQL the
    # append-only triggers and alita_app's grants would also refuse it).
    assert _changes_evidence(statements) == []
    with session_factory() as db:
        assert _evidence_counts(db) == before
        rows = db.scalars(select(RecordingDeletion)).all()
        assert sorted((r.interview_id, r.turn_sequence) for r in rows) == sorted(
            (old.interview_id, s) for s in old.keys
        )
        assert all(
            r.file_found and r.policy_days == 365 and r.reason == "retention_policy"
            for r in rows
        )
        [entry] = db.scalars(
            select(AuditLog).where(AuditLog.action == retention.PURGE_ACTION)
        ).all()
        assert entry.institution_id == old.institution_id
        assert entry.actor_id is None
        assert entry.details["deleted"] == 2
        assert entry.details["kept_unreleased"] == 2
        assert entry.details["policy_days"] == 365


def test_dry_run_deletes_and_writes_nothing(
    session_factory: sessionmaker[Session],
    worker_factory: sessionmaker[Session],
    statements: list[str],
) -> None:
    with session_factory() as db:
        old = _make_viva(db, released_days_ago=400)
        _set_days(db, "dim", 365)
    statements.clear()
    [result] = retention.purge(worker_factory, slug="dim", now=NOW, dry_run=True)
    assert result.dry_run and result.deleted == 2
    assert all(_exists(k) for k in old.keys.values())
    assert not [s for s in statements if re.match(r"\s*(INSERT|UPDATE|DELETE)", s)]
    with session_factory() as db:
        assert db.scalar(select(func.count()).select_from(RecordingDeletion)) == 0
        assert not db.scalars(
            select(AuditLog).where(AuditLog.action == retention.PURGE_ACTION)
        ).all()


def test_purge_is_idempotent_and_handles_missing_files(
    session_factory: sessionmaker[Session], worker_factory: sessionmaker[Session]
) -> None:
    with session_factory() as db:
        old = _make_viva(db, released_days_ago=400)
        _set_days(db, "dim", 365)
    # Someone already removed one file by hand.
    get_store().delete(old.keys[2])

    [first] = retention.purge(worker_factory, slug="dim", now=NOW)
    assert (first.deleted, first.already_missing) == (1, 1)
    [second] = retention.purge(worker_factory, slug="dim", now=NOW + timedelta(days=1))
    assert (second.deleted, second.already_missing, second.not_yet_due) == (0, 0, 0)

    with session_factory() as db:
        rows = {
            r.turn_sequence: r
            for r in db.scalars(
                select(RecordingDeletion).where(
                    RecordingDeletion.interview_id == old.interview_id
                )
            )
        }
        assert set(rows) == {2, 4}
        assert rows[2].file_found is False and rows[4].file_found is True
        runs = db.scalars(
            select(AuditLog)
            .where(AuditLog.action == retention.PURGE_ACTION)
            .order_by(AuditLog.occurred_at)
        ).all()
        assert [r.details["deleted"] for r in runs] == [1, 0]


def test_faculty_and_student_see_deletion_and_keep_the_transcript(
    login: Any,
    session_factory: sessionmaker[Session],
    worker_factory: sessionmaker[Session],
) -> None:
    with session_factory() as db:
        old = _make_viva(db, released_days_ago=400)
        _set_days(db, "dim", 365)
    faculty = login("ananya.rao@dim.edu")
    seq = min(old.keys)
    url = f"/api/v1/interviews/{old.interview_id}/turns/{seq}/recording"
    assert faculty.get(url).status_code == 200

    retention.purge(worker_factory, slug="dim", now=NOW)

    r = faculty.get(url)
    assert r.status_code == 410
    assert "retention policy" in r.json()["detail"]
    for client in (faculty, login("kabir@dim.edu")):
        data = client.get(f"/api/v1/submissions/{old.submission_id}").json()
        interview = data["interview"]
        assert interview["id"] == str(old.interview_id)
        answers = [t for t in interview["turns"] if t["speaker"] == "student"]
        assert len(answers) == 2
        for t in answers:
            assert "recording_url" not in t["media"]
            assert t["media"]["recording_deleted_at"]
            assert t["content"].startswith("My answer")
        assert interview["recordings"]["deleted_count"] == 2
        assert interview["recordings"]["retention_days"] == 365

    admin = login("admin@dim.edu")
    view = admin.get("/api/v1/admin/retention").json()
    assert view["deleted_total"] == 2
    assert view["last_purge"]["deleted"] == 2
    assert view["next_purge"]["deleted"] == 0


def test_purge_stays_inside_each_institution(
    login: Any,
    session_factory: sessionmaker[Session],
    worker_factory: sessionmaker[Session],
    statements: list[str],
) -> None:
    with session_factory() as db:
        dim = _make_viva(db, released_days_ago=400)
        nbs = _make_viva(
            db,
            slug="nbs",
            student="student@northfield.edu",
            faculty="faculty@northfield.edu",
            course="ST-501",
            released_days_ago=400,
        )
        # A dim turn pointing into nbs's storage folder is never deleted.
        stray = _make_viva(db, released_days_ago=400, key_owner=nbs.institution_id)
        # Nor one that starts with dim's folder but climbs out into nbs's.
        climbing = _make_viva(
            db,
            released_days_ago=400,
            key_owner=nbs.institution_id,
            stored_key_prefix=f"{dim.institution_id}/../",
        )
        _set_days(db, "dim", 365)
    statements.clear()

    results = {r.institution: r for r in retention.purge(worker_factory, now=NOW)}
    assert results["dim"].deleted == 2
    assert results["dim"].skipped_invalid_key == 4
    assert results["nbs"].policy_days is None and results["nbs"].recorded == 0
    assert not any(_exists(k) for k in dim.keys.values())
    assert all(_exists(k) for k in nbs.keys.values())
    assert all(_exists(k) for k in stray.keys.values())
    assert all(_exists(k) for k in climbing.keys.values())

    # nbs gets a policy; a run for dim alone still leaves nbs alone.
    with session_factory() as db:
        _set_days(db, "nbs", 30)
    statements.clear()
    [only] = retention.purge(worker_factory, slug="dim", now=NOW)
    assert only.institution == "dim"
    assert all(_exists(k) for k in nbs.keys.values())
    assert retention.purge(worker_factory, slug="missing", now=NOW) == []
    assert _changes_evidence(statements) == []

    with session_factory() as db:
        nbs_audit = db.scalars(
            select(AuditLog).where(
                AuditLog.institution_id == nbs.institution_id,
                AuditLog.action == retention.PURGE_ACTION,
            )
        ).all()
        assert nbs_audit == []

    # Another institution's faculty cannot learn whether it was deleted.
    other = login("faculty@northfield.edu")
    seq = min(dim.keys)
    r = other.get(f"/api/v1/interviews/{dim.interview_id}/turns/{seq}/recording")
    assert r.status_code == 404
    # The dim admin's view counts only dim's deletions.
    view = login("admin@dim.edu").get("/api/v1/admin/retention").json()
    assert view["deleted_total"] == 2


def test_command_line(
    session_factory: sessionmaker[Session],
    worker_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    with session_factory() as db:
        old = _make_viva(db, released_days_ago=400 + (NOW - datetime.now(UTC)).days)
        _set_days(db, "dim", 365)
    monkeypatch.setattr(database, "SessionLocal", worker_factory)
    assert retention.main(["purge", "--dry-run", "--institution", "dim"]) == 0
    out = capsys.readouterr().out
    assert "dim: keep 365 days after release; would delete 2" in out
    assert all(_exists(k) for k in old.keys.values())
    assert retention.main(["purge", "--institution", "nope"]) == 2
    assert retention.main(["purge"]) == 0
    out = capsys.readouterr().out
    assert "dim: keep 365 days after release; deleted 2" in out
    assert "nbs: no retention policy, recordings kept" in out
    assert not any(_exists(k) for k in old.keys.values())


class _BrokenStore:
    """Deletes fail for one institution's files (a storage outage)."""

    def __init__(self, broken: uuid.UUID) -> None:
        self.inner = get_store()
        self.broken = broken

    def path(self, key: str) -> Any:
        return self.inner.path(key)

    def delete(self, key: str) -> None:
        if key.startswith(f"{self.broken}/"):
            raise OSError("storage unavailable")
        self.inner.delete(key)


def test_one_institution_failing_does_not_stop_the_others(
    session_factory: sessionmaker[Session], worker_factory: sessionmaker[Session]
) -> None:
    with session_factory() as db:
        dim = _make_viva(db, released_days_ago=400)
        nbs = _make_viva(
            db,
            slug="nbs",
            student="student@northfield.edu",
            faculty="faculty@northfield.edu",
            course="ST-501",
            released_days_ago=400,
        )
        _set_days(db, "dim", 365)
        _set_days(db, "nbs", 365)
    store = _BrokenStore(dim.institution_id)
    results = {
        r.institution: r
        for r in retention.purge(worker_factory, now=NOW, store=store)  # type: ignore[arg-type]
    }
    assert results["dim"].error == "OSError"
    assert results["nbs"].deleted == 2 and results["nbs"].error is None
    assert all(_exists(k) for k in dim.keys.values())
    assert not any(_exists(k) for k in nbs.keys.values())
    with session_factory() as db:
        # The failed deletion was rolled back, so a later run retries it.
        assert (
            db.scalar(
                select(func.count())
                .select_from(RecordingDeletion)
                .where(RecordingDeletion.institution_id == dim.institution_id)
            )
            == 0
        )
    [retry] = retention.purge(worker_factory, slug="dim", now=NOW)
    assert retry.deleted == 2


# ---------------------------------------------------------------------------
# The notice the student agreed to at consent caps the period


def _agree(db: Session, viva: Viva, notice: object) -> None:
    """Store a notice with the viva's consent, as the consent step does."""
    interview = db.get(Interview, viva.interview_id)
    assert interview is not None
    interview.media = {**(interview.media or {}), "agreed_notice": notice}
    db.commit()


def _notice(days: int | None) -> dict[str, Any]:
    return retention.agreed_notice(
        {
            "id": retention.notice_id(days),
            "recording_days": days,
            "how_long": retention.how_long_text(days),
        }
    )


def _deleted_days(db: Session, viva: Viva) -> set[int | None]:
    return {
        r.policy_days
        for r in db.scalars(
            select(RecordingDeletion).where(
                RecordingDeletion.interview_id == viva.interview_id
            )
        )
    }


def test_agreed_shorter_than_current_policy_deletes_at_agreed(
    session_factory: sessionmaker[Session], worker_factory: sessionmaker[Session]
) -> None:
    with session_factory() as db:
        agreed = _make_viva(db, released_days_ago=100)
        _agree(db, agreed, _notice(60))
        # Before notices were stored: the current policy, as before.
        older = _make_viva(db, released_days_ago=100)
        _set_days(db, "dim", 365)  # the policy grew after consent

    [dry] = retention.purge(worker_factory, slug="dim", now=NOW, dry_run=True)
    assert (dry.deleted, dry.held_to_notice, dry.not_yet_due) == (2, 2, 2)
    [result] = retention.purge(worker_factory, slug="dim", now=NOW)
    assert (result.deleted, result.held_to_notice) == (2, 2)
    assert result.not_yet_due == 2
    assert not any(_exists(k) for k in agreed.keys.values())
    assert all(_exists(k) for k in older.keys.values())
    with session_factory() as db:
        assert _deleted_days(db, agreed) == {60}
        [entry] = db.scalars(
            select(AuditLog).where(AuditLog.action == retention.PURGE_ACTION)
        ).all()
        assert entry.details["held_to_notice"] == 2
        assert entry.details["policy_days"] == 365


def test_held_to_notice_counts_only_deleted_files(
    session_factory: sessionmaker[Session], worker_factory: sessionmaker[Session]
) -> None:
    with session_factory() as db:
        agreed = _make_viva(db, released_days_ago=100)
        _agree(db, agreed, _notice(60))
        _set_days(db, "dim", 365)
    # Both files went missing before the purge: nothing is deleted, so no
    # deletion can be "on the shorter period".
    for key in agreed.keys.values():
        get_store().delete(key)

    [dry] = retention.purge(worker_factory, slug="dim", now=NOW, dry_run=True)
    assert (dry.deleted, dry.already_missing, dry.held_to_notice) == (0, 2, 0)
    [result] = retention.purge(worker_factory, slug="dim", now=NOW)
    assert (result.deleted, result.already_missing, result.held_to_notice) == (
        0,
        2,
        0,
    )
    with session_factory() as db:
        assert _deleted_days(db, agreed) == {60}


def test_agreed_longer_than_current_policy_deletes_at_current(
    session_factory: sessionmaker[Session], worker_factory: sessionmaker[Session]
) -> None:
    with session_factory() as db:
        agreed = _make_viva(db, released_days_ago=100)
        _agree(db, agreed, _notice(365))
        kept = _make_viva(db, released_days_ago=100)
        _agree(db, kept, _notice(None))  # told "keep": the policy applies
        recent = _make_viva(db, released_days_ago=10)
        _agree(db, recent, _notice(365))
        _set_days(db, "dim", 60)  # the policy shrank after consent

    [result] = retention.purge(worker_factory, slug="dim", now=NOW)
    assert (result.deleted, result.held_to_notice, result.not_yet_due) == (4, 0, 2)
    assert not any(_exists(k) for k in agreed.keys.values())
    assert not any(_exists(k) for k in kept.keys.values())
    assert all(_exists(k) for k in recent.keys.values())
    with session_factory() as db:
        assert _deleted_days(db, agreed) == {60}


def test_policy_removed_after_consent_still_deletes_at_agreed(
    login: Any,
    session_factory: sessionmaker[Session],
    worker_factory: sessionmaker[Session],
) -> None:
    with session_factory() as db:
        agreed = _make_viva(db, released_days_ago=100)
        _agree(db, agreed, _notice(60))
        recent = _make_viva(db, released_days_ago=10)
        _agree(db, recent, _notice(60))
        unreleased = _make_viva(db, released_days_ago=None)
        _agree(db, unreleased, _notice(60))
        no_notice = _make_viva(db, released_days_ago=3000)
        told_keep = _make_viva(db, released_days_ago=3000)
        _agree(db, told_keep, _notice(None))
        _set_days(db, "dim", None)  # the policy was removed

    view = login("admin@dim.edu").get("/api/v1/admin/retention").json()
    assert view["recording_days"] is None
    # The admin page previews the next run also without a policy (it runs
    # at today's date, before the test's NOW, so nothing is due yet).
    preview = view["next_purge"]
    assert preview["policy_days"] is None
    assert (preview["not_yet_due"], preview["kept_unreleased"]) == (4, 2)

    results = {r.institution: r for r in retention.purge(worker_factory, now=NOW)}
    dim = results["dim"]
    assert dim.policy_days is None
    assert (dim.deleted, dim.held_to_notice) == (2, 2)
    assert (dim.not_yet_due, dim.kept_unreleased) == (2, 2)
    assert not any(_exists(k) for k in agreed.keys.values())
    for viva in (recent, unreleased, no_notice, told_keep):
        assert all(_exists(k) for k in viva.keys.values())
    assert results["nbs"].recorded == 0
    with session_factory() as db:
        assert _deleted_days(db, agreed) == {60}
        [entry] = db.scalars(
            select(AuditLog).where(AuditLog.action == retention.PURGE_ACTION)
        ).all()
        assert entry.institution_id == agreed.institution_id
        assert entry.details["policy_days"] is None
        assert entry.details["deleted"] == 2

    # The student is told the period that applies to their own viva.
    student = login("kabir@dim.edu")
    r = student.get(f"/api/v1/interviews/{recent.interview_id}")
    assert r.status_code == 200, r.text
    assert r.json()["recordings"]["retention_days"] == 60
    r = student.get(f"/api/v1/interviews/{no_notice.interview_id}")
    assert r.json()["recordings"]["retention_days"] is None


MALFORMED: list[object] = [
    "days:30",
    {"id": "days:30"},
    {"id": "days:30", "recording_days": 31},
    {"id": "days:31", "recording_days": 30},
    {"id": "days:10", "recording_days": 10},  # below the minimum
    {"id": "days:30", "recording_days": "30"},
    {"id": "days:30", "recording_days": True},
    {"id": "days:30", "recording_days": 30.0},
    {"id": "keep", "recording_days": 30},
    {"id": "forever", "recording_days": None},
    {"id": None, "recording_days": 30},
]


@pytest.mark.parametrize("stored", MALFORMED)
def test_malformed_notice_is_ignored(
    session_factory: sessionmaker[Session],
    worker_factory: sessionmaker[Session],
    stored: object,
) -> None:
    assert retention.agreed_days({"agreed_notice": stored}) == (False, None)
    assert retention.effective_days(None, {"agreed_notice": stored}) is None
    assert retention.effective_days(365, {"agreed_notice": stored}) == 365
    with session_factory() as db:
        viva = _make_viva(db, released_days_ago=100)
        _agree(db, viva, stored)
    # No policy: a broken notice deletes nothing and is not audited.
    [none] = retention.purge(worker_factory, slug="dim", now=NOW)
    assert none.recorded == 0 and none.counted == 0
    with session_factory() as db:
        assert not db.scalars(
            select(AuditLog).where(AuditLog.action == retention.PURGE_ACTION)
        ).all()
        _set_days(db, "dim", 365)
    # With a policy it follows the policy, never a sooner date.
    [result] = retention.purge(worker_factory, slug="dim", now=NOW)
    assert (result.deleted, result.not_yet_due) == (0, 2)
    assert all(_exists(k) for k in viva.keys.values())


def test_valid_notices_parse() -> None:
    assert retention.agreed_days({}) == (False, None)
    assert retention.agreed_days(None) == (False, None)
    assert retention.agreed_days({"agreed_notice": _notice(None)}) == (True, None)
    assert retention.agreed_days({"agreed_notice": _notice(90)}) == (True, 90)
    floor = retention.MIN_DAYS
    assert retention.effective_days(None, {"agreed_notice": _notice(floor)}) == floor


def test_agreed_notice_purge_stays_inside_each_institution(
    login: Any,
    session_factory: sessionmaker[Session],
    worker_factory: sessionmaker[Session],
    statements: list[str],
) -> None:
    with session_factory() as db:
        dim = _make_viva(db, released_days_ago=100)
        _agree(db, dim, _notice(60))
        nbs = _make_viva(
            db,
            slug="nbs",
            student="student@northfield.edu",
            faculty="faculty@northfield.edu",
            course="ST-501",
            released_days_ago=100,
        )
        _agree(db, nbs, _notice(60))
        # A dim viva with a notice but a key into nbs's folder.
        stray = _make_viva(db, released_days_ago=100, key_owner=nbs.institution_id)
        _agree(db, stray, _notice(60))
    statements.clear()

    [only] = retention.purge(worker_factory, slug="dim", now=NOW)
    assert (only.deleted, only.skipped_invalid_key) == (2, 2)
    assert not any(_exists(k) for k in dim.keys.values())
    assert all(_exists(k) for k in nbs.keys.values())
    assert all(_exists(k) for k in stray.keys.values())
    assert _changes_evidence(statements) == []
    with session_factory() as db:
        assert not db.scalars(
            select(AuditLog).where(
                AuditLog.institution_id == nbs.institution_id,
                AuditLog.action == retention.PURGE_ACTION,
            )
        ).all()
    dim_view = login("admin@dim.edu").get("/api/v1/admin/retention").json()
    assert dim_view["deleted_total"] == 2
    # dim's dry run sees only dim's recordings, not nbs's due one.
    assert dim_view["next_purge"]["deleted"] == 0

    results = {r.institution: r for r in retention.purge(worker_factory, now=NOW)}
    assert results["nbs"].deleted == 2 and results["dim"].deleted == 0
    assert not any(_exists(k) for k in nbs.keys.values())
