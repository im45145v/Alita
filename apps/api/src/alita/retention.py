"""Retention and deletion of viva recordings (India DPDP Act 2023).

Video of a student's face and voice is the most sensitive thing Alita keeps.
An institution can set how long recordings are kept after the result is
released; ``python -m alita.retention purge`` then deletes the files that are
older than that. Run it daily from cron (or a Kubernetes CronJob).

The policy, per institution, in ``institutions.configuration``::

    {"retention": {"recording_days": 365}}

* No setting (the default) means keep: nothing is ever deleted automatically,
  so existing deployments behave exactly as before.
* ``recording_days`` must be between :data:`MIN_DAYS` and :data:`MAX_DAYS`.
  A stored value outside that range, or not a whole number, is treated as
  keep: a broken setting never deletes anything.

What is deleted, and when:

* Only recording files of student answers (``interview_turns.meta.media
  .storage_key``). Transcripts, analysis, AI recommendations, faculty
  decisions, results and the audit trail stay.
* The clock starts when the result is released (``results.released_at``).
  A recording whose submission has no released result is never deleted,
  however old, so faculty can still watch it while they decide. The same
  holds for superseded vivas of a submission that is still unreleased.
  Alita has no dispute or appeal state yet; when one is added it must also
  hold recordings back here.
* A file is deleted when ``released_at + days`` has passed, where ``days``
  is the shorter of the institution's current ``recording_days`` and the
  period in the notice the student agreed to at consent
  (``interviews.media.agreed_notice``, see :func:`effective_days`). A
  notice of "keep" sets no limit. So a policy that later grew, or was
  removed, never keeps a recording longer than the student was told; a
  policy that later shrank applies too. A viva from before notices were
  stored follows the current policy. A stored notice that does not parse
  is ignored, never used to delete sooner, and a valid notice is never
  below :data:`MIN_DAYS`. With neither setting a period, the file is kept.

How deletion is recorded: ``interview_turns`` is append-only (a trigger
refuses UPDATE and DELETE), so the turn keeps its storage key. Each deleted
file gets a row in ``recording_deletions`` (itself append-only, unique per
answer), which the API reads to show "Recording deleted on <date> under the
institution's retention policy" instead of a player. Every real run is
audited per institution that has a policy (or, without one, has recordings
under a notice that sets a period), with counts
(``recording.retention_purge``), also when nothing was due, so an admin can
see that the schedule is running. ``held_to_notice`` counts the recordings
deleted on the notice's shorter period (a part of ``deleted``; files that
were already missing are not counted). Dry runs are not audited.

Safety:

* Idempotent: an answer that already has a deletion row is skipped; a file
  that is already gone is recorded with ``file_found = false``.
* The deletion row is written (and checked for a duplicate) before the file
  is removed, and committed one answer at a time. If the process stops
  between the two, the next run finds the file gone and records it then.
* A storage key outside the institution's own folder is never deleted.
* ``--dry-run`` reports what would be deleted and writes nothing.

Row-level security: the command lists institutions from the global
``institutions`` directory (readable by every role, policy
``institution_directory`` of migration 0010; only ids, slugs and settings
are read) and then processes one institution at a time with that
institution bound (:func:`alita.rls.scope_to_institution`), so as
``alita_app`` it can only see and record that institution's rows.
"""

from __future__ import annotations

import argparse
import logging
import sys
import uuid
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, TypeGuard

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from alita import audit, rls
from alita.models import (
    AuditLog,
    Institution,
    Interview,
    InterviewTurn,
    RecordingDeletion,
    Result,
)
from alita.storage import ObjectStore, get_store

log = logging.getLogger("alita.retention")

MIN_DAYS = 30
MAX_DAYS = 3650
REASON = "retention_policy"
PURGE_ACTION = "recording.retention_purge"
POLICY_ACTION = "retention.policy_changed"


def utcnow() -> datetime:
    return datetime.now(UTC)


def _aware(value: datetime) -> datetime:
    # SQLite returns naive datetimes; every stored time is UTC.
    return value if value.tzinfo else value.replace(tzinfo=UTC)


# ---------------------------------------------------------------------------
# Policy


def valid_days(value: object) -> TypeGuard[int]:
    return (
        isinstance(value, int)
        and not isinstance(value, bool)
        and MIN_DAYS <= value <= MAX_DAYS
    )


def recording_days(institution: Institution) -> int | None:
    """Days to keep recordings after release, or None to keep them."""
    stored = (institution.configuration or {}).get("retention") or {}
    if not isinstance(stored, dict):
        return None
    days = stored.get("recording_days")
    return days if valid_days(days) else None


# ---------------------------------------------------------------------------
# Notice at consent
#
# The viva consent step tells the student what is recorded, who can watch it
# and how long it is kept, from the policy of the student's own institution.
# The notice the student agreed to is stored with the consent
# (``interviews.media.agreed_notice``) and in the device check's audit row,
# and a later change of policy never rewrites it.

NOTICE_WHAT = "Your answers are recorded on video and transcribed to text."
NOTICE_WHO = (
    "Only you and the faculty who teach this course can watch your recordings. "
    "Each time faculty open one, it is recorded in your institution's audit log."
)


def notice_id(days: int | None) -> str:
    """A short stable id for the notice, sent back by the client at consent."""
    return "keep" if days is None else f"days:{days}"


def how_long_text(days: int | None) -> str:
    if days is None:
        return "Your institution keeps recordings until it deletes them."
    return (
        f"Your recordings are deleted {days} days after your result is released. "
        "The transcript of your answers is kept with your result."
    )


def consent_notice(institution: Institution | None) -> dict[str, Any]:
    """The recording notice to show at consent, for this institution now."""
    days = recording_days(institution) if institution else None
    return {
        "id": notice_id(days),
        "recording_days": days,
        "what": NOTICE_WHAT,
        "who": NOTICE_WHO,
        "how_long": how_long_text(days),
    }


def agreed_notice(notice: dict[str, Any]) -> dict[str, Any]:
    """What is stored with the consent: the retention part, as shown."""
    return {
        "id": notice["id"],
        "recording_days": notice["recording_days"],
        "how_long": notice["how_long"],
    }


def agreed_days(media: object) -> tuple[bool, int | None]:
    """The period in the notice stored with the consent, from
    ``interviews.media``: ``(True, days)``, ``(True, None)`` for "keep", or
    ``(False, None)`` when no notice was stored or the stored one is
    malformed (an id that does not match its days, days out of range)."""
    stored = media.get("agreed_notice") if isinstance(media, dict) else None
    if not isinstance(stored, dict):
        return False, None
    nid = stored.get("id")
    days = stored.get("recording_days")
    if nid == "keep" and days is None:
        return True, None
    if isinstance(nid, str) and valid_days(days) and nid == notice_id(days):
        return True, days
    return False, None


def effective_days(policy_days: int | None, media: object) -> int | None:
    """Days to keep this interview's recordings after release, or None to
    keep them: the shorter of the current policy and the agreed notice."""
    present, agreed = agreed_days(media)
    if not present or agreed is None:
        return policy_days
    return agreed if policy_days is None else min(policy_days, agreed)


def set_recording_days(institution: Institution, days: int | None) -> None:
    if days is not None and not valid_days(days):
        raise ValueError(f"recording_days must be {MIN_DAYS} to {MAX_DAYS}")
    # Assign a new dict so the JSON column is seen as changed.
    institution.configuration = {
        **(institution.configuration or {}),
        "retention": {"recording_days": days},
    }


def deletions(db: Session, interview: Interview) -> dict[int, RecordingDeletion]:
    """Deleted recordings of one interview, by turn sequence."""
    return {
        d.turn_sequence: d
        for d in db.scalars(
            select(RecordingDeletion).where(
                RecordingDeletion.institution_id == interview.institution_id,
                RecordingDeletion.interview_id == interview.id,
            )
        )
    }


def last_purge(db: Session, institution_id: uuid.UUID) -> dict[str, Any] | None:
    row = db.scalar(
        select(AuditLog)
        .where(
            AuditLog.institution_id == institution_id,
            AuditLog.action == PURGE_ACTION,
        )
        .order_by(AuditLog.occurred_at.desc())
        .limit(1)
    )
    if row is None:
        return None
    return {"ran_at": _aware(row.occurred_at).isoformat(), **(row.details or {})}


# ---------------------------------------------------------------------------
# Purge


@dataclass
class PurgeResult:
    institution: str
    policy_days: int | None
    dry_run: bool
    cutoff: str | None = None
    deleted: int = 0
    already_missing: int = 0
    not_yet_due: int = 0
    kept_unreleased: int = 0
    skipped_invalid_key: int = 0
    # Of deleted and already_missing: due on the shorter period of the notice
    # the student agreed to, not the current policy (none, or longer).
    held_to_notice: int = 0
    # Set when the run for this institution stopped on an error.
    error: str | None = None

    @property
    def recorded(self) -> int:
        return self.deleted + self.already_missing

    @property
    def counted(self) -> int:
        """Recordings that had a period to keep (deleted, due or held)."""
        return (
            self.recorded
            + self.not_yet_due
            + self.kept_unreleased
            + self.skipped_invalid_key
        )

    def counts(self) -> dict[str, Any]:
        data = asdict(self)
        data.pop("institution")
        data.pop("error")
        return data


def _storage_key(turn: InterviewTurn) -> str | None:
    media = (turn.meta or {}).get("media")
    if turn.speaker != "student" or not isinstance(media, dict):
        return None
    key = media.get("storage_key")
    return str(key) if key else None


def purge_institution(
    db: Session,
    institution: Institution,
    *,
    now: datetime | None = None,
    dry_run: bool = False,
    store: ObjectStore | None = None,
) -> PurgeResult:
    """Delete one institution's recordings that are past its policy.

    The caller has bound ``institution`` (rls.scope_to_institution, or a
    request principal). Every query here also filters by its id. Commits
    one deletion at a time unless ``dry_run``; a dry run writes nothing."""
    iid = institution.id
    days = recording_days(institution)
    result = PurgeResult(
        institution=institution.slug, policy_days=days, dry_run=dry_run
    )
    now = now or utcnow()
    if days is not None:
        result.cutoff = (now - timedelta(days=days)).isoformat()
    # Each viva's period: the shorter of the policy and the notice the
    # student agreed to (effective_days). None keeps its recordings.
    periods = {
        interview_id: period
        for interview_id, media in db.execute(
            select(Interview.id, Interview.media).where(Interview.institution_id == iid)
        )
        if (period := effective_days(days, media)) is not None
    }
    if days is None and not periods:
        return result
    store = store or get_store()

    released = {
        submission_id: _aware(at)
        for submission_id, at in db.execute(
            select(Result.submission_id, Result.released_at).where(
                Result.institution_id == iid
            )
        )
    }
    done = {
        (interview_id, sequence)
        for interview_id, sequence in db.execute(
            select(
                RecordingDeletion.interview_id, RecordingDeletion.turn_sequence
            ).where(RecordingDeletion.institution_id == iid)
        )
    }
    rows = db.execute(
        select(InterviewTurn, Interview.submission_id)
        .join(Interview, Interview.id == InterviewTurn.interview_id)
        .where(
            InterviewTurn.institution_id == iid,
            Interview.institution_id == iid,
            InterviewTurn.speaker == "student",
        )
        .order_by(InterviewTurn.interview_id, InterviewTurn.sequence)
    ).all()
    due: list[tuple[uuid.UUID, int, str, int]] = []
    for turn, submission_id in rows:
        key = _storage_key(turn)
        period = periods.get(turn.interview_id)
        if key is None or period is None or (turn.interview_id, turn.sequence) in done:
            continue
        released_at = released.get(submission_id)
        if released_at is None:
            result.kept_unreleased += 1
        elif released_at > now - timedelta(days=period):
            result.not_yet_due += 1
        elif not key.startswith(f"{iid}/"):
            result.skipped_invalid_key += 1
        else:
            due.append((turn.interview_id, turn.sequence, key, period))
    # Detach the turns: nothing below may change them (append-only).
    for turn, _ in rows:
        db.expunge(turn)

    for interview_id, sequence, key, period in due:
        sooner = days is None or period < days
        try:
            path = store.path(key)
            folder = store.path(str(iid))
        except ValueError:
            result.skipped_invalid_key += 1
            continue
        if folder not in path.parents:
            # The prefix check above is textual: "<iid>/../<other>/x" starts
            # with this institution's folder but resolves into another's.
            result.skipped_invalid_key += 1
            continue
        exists = path.exists()
        if dry_run:
            if exists:
                result.deleted += 1
                result.held_to_notice += sooner
            else:
                result.already_missing += 1
            continue
        db.add(
            RecordingDeletion(
                institution_id=iid,
                interview_id=interview_id,
                turn_sequence=sequence,
                reason=REASON,
                policy_days=period,
                file_found=exists,
                deleted_at=now,
            )
        )
        try:
            db.flush()
        except IntegrityError:
            # Another purge recorded this answer meanwhile. Earlier answers
            # are already committed, so only this one is rolled back.
            db.rollback()
            continue
        if exists:
            store.delete(key)
            result.deleted += 1
            result.held_to_notice += sooner
        else:
            result.already_missing += 1
        db.commit()

    if not dry_run:
        audit.record(
            db,
            institution_id=iid,
            actor_id=None,
            action=PURGE_ACTION,
            target_type="institution",
            target_id=iid,
            details=result.counts(),
        )
        db.commit()
    return result


def institutions_to_purge(
    db: Session, slug: str | None = None
) -> list[tuple[uuid.UUID, str]]:
    """Ids and slugs from the global institutions directory, the only
    cross-institution read the purge makes (see the module docstring)."""
    query = select(Institution.id, Institution.slug).order_by(Institution.slug)
    if slug is not None:
        query = query.where(Institution.slug == slug)
    return [(i, s) for i, s in db.execute(query)]


def purge(
    factory: sessionmaker[Session],
    *,
    slug: str | None = None,
    dry_run: bool = False,
    now: datetime | None = None,
    store: ObjectStore | None = None,
) -> list[PurgeResult]:
    with factory() as db:
        refs = institutions_to_purge(db, slug)
        db.rollback()
    results = []
    for institution_id, institution_slug in refs:
        with factory() as db:
            rls.scope_to_institution(db, institution_id)
            try:
                institution = db.get(Institution, institution_id)
                if institution is None:
                    continue
                results.append(
                    purge_institution(
                        db, institution, now=now, dry_run=dry_run, store=store
                    )
                )
            except Exception as exc:
                # One institution's failure (storage, database) must not stop
                # the others; what was committed stays recorded.
                log.exception("retention purge failed for %s", institution_slug)
                results.append(
                    PurgeResult(
                        institution=institution_slug,
                        policy_days=None,
                        dry_run=dry_run,
                        error=type(exc).__name__,
                    )
                )
            finally:
                db.rollback()  # a dry run leaves nothing; a real run committed
    return results


def _describe(r: PurgeResult) -> str:
    if r.error:
        return f"{r.institution}: failed ({r.error}); see the log"
    if r.policy_days is None and r.cutoff is None and not r.counted:
        return f"{r.institution}: no retention policy, recordings kept"
    verb = "would delete" if r.dry_run else "deleted"
    policy = (
        f"keep {r.policy_days} days after release"
        if r.policy_days is not None
        else "no retention policy"
    )
    return (
        f"{r.institution}: {policy}; "
        f"{verb} {r.deleted} ({r.held_to_notice} on the shorter period the "
        f"student agreed to), already missing {r.already_missing}, "
        f"not yet due {r.not_yet_due}, kept (result not released) "
        f"{r.kept_unreleased}, invalid storage key {r.skipped_invalid_key}"
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m alita.retention",
        description="Delete viva recordings past each institution's retention policy.",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("purge", help="delete recordings past the policy")
    run.add_argument(
        "--dry-run", action="store_true", help="report only, change nothing"
    )
    run.add_argument("--institution", metavar="SLUG", help="one institution only")
    args = parser.parse_args(argv)

    from alita.database import SessionLocal
    from alita.logging_config import configure_logging

    configure_logging()
    results = purge(SessionLocal, slug=args.institution, dry_run=args.dry_run)
    if args.institution and not results:
        print(f"No institution with slug {args.institution!r}", file=sys.stderr)
        return 2
    for r in results:
        print(_describe(r))
    return 1 if any(r.error for r in results) else 0


if __name__ == "__main__":
    raise SystemExit(main())
