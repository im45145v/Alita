"""A small job queue on the application's own PostgreSQL database.

No Redis or broker (ADR 0005). Jobs live in ``background_jobs``; workers
claim one at a time with ``SELECT ... FOR UPDATE SKIP LOCKED`` so any number
of worker processes can share the table without taking the same job. On
SQLite (tests) the claim falls back to a guarded ``UPDATE ... WHERE status =
'queued'``, which is enough for one process.

With PostgreSQL row-level security the worker connects as ``alita_app``
and sees no job until it knows the job's institution. On PostgreSQL the
claim and the search for abandoned jobs therefore go through two
``SECURITY DEFINER`` functions (migration 0010) that return only a job's id
and institution; the session is then scoped to that institution
(:func:`alita.rls.scope_to_institution`) before the job row is read.

Lifecycle: ``queued`` -> ``running`` -> ``done``; a handler error puts the job
back to ``queued`` with an exponential backoff until ``max_attempts`` is
reached, then ``failed``. A job left ``running`` longer than the stale
timeout (its worker died) is recovered the same way.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select, text, update
from sqlalchemy.orm import Session

from alita import rls
from alita.config import settings
from alita.models import BackgroundJob

QUEUED = "queued"
RUNNING = "running"
DONE = "done"
FAILED = "failed"
ACTIVE = (QUEUED, RUNNING)

BACKOFF_BASE_SECONDS = 5.0
BACKOFF_MAX_SECONDS = 300.0
MAX_ERROR_CHARS = 2000


def utcnow() -> datetime:
    return datetime.now(UTC)


def backoff(attempts: int) -> timedelta:
    """Delay before retry number ``attempts`` (1-based): 5 s, 10 s, 20 s..."""
    seconds = BACKOFF_BASE_SECONDS * 2 ** max(0, attempts - 1)
    return timedelta(seconds=min(seconds, BACKOFF_MAX_SECONDS))


def enqueue(
    db: Session,
    institution_id: uuid.UUID,
    kind: str,
    payload: dict[str, Any],
    *,
    max_attempts: int | None = None,
    run_after: datetime | None = None,
) -> BackgroundJob:
    """Add a job in the caller's transaction (it becomes visible on commit,
    together with whatever state change asked for it)."""
    job = BackgroundJob(
        institution_id=institution_id,
        kind=kind,
        payload=payload,
        status=QUEUED,
        attempts=0,
        max_attempts=max_attempts or settings.job_max_attempts,
        run_after=run_after or utcnow(),
    )
    db.add(job)
    db.flush()
    return job


_CLAIM = text(
    "SELECT job_id, job_institution_id "
    "FROM alita_claim_job(:worker, CAST(:kinds AS text[]), :at)"
)
_STALE = text("SELECT job_id, job_institution_id FROM alita_stale_jobs(:cutoff)")


def _is_postgres(db: Session) -> bool:
    return db.get_bind().dialect.name == "postgresql"


def claim(
    db: Session,
    worker_id: str,
    *,
    kinds: tuple[str, ...] | None = None,
    now: datetime | None = None,
) -> BackgroundJob | None:
    """Take the oldest due job and mark it running. Commits the claim so
    other workers see it at once; returns ``None`` when nothing is due.
    Leaves ``db`` scoped to the job's institution."""
    moment = now or utcnow()
    if _is_postgres(db):
        # SKIP LOCKED inside alita_claim_job: concurrent workers never wait
        # for or share a job, and alita_app needs no cross-tenant SELECT.
        row = db.execute(
            _CLAIM,
            {
                "worker": worker_id[:120],
                "kinds": list(kinds) if kinds else None,
                "at": moment,
            },
        ).first()
        db.commit()
        if row is None:
            return None
        job_id, institution_id = row
    else:
        query = (
            select(BackgroundJob.id, BackgroundJob.institution_id)
            .where(BackgroundJob.status == QUEUED, BackgroundJob.run_after <= moment)
            .order_by(BackgroundJob.run_after, BackgroundJob.created_at)
            .limit(1)
        )
        if kinds:
            query = query.where(BackgroundJob.kind.in_(kinds))
        found = db.execute(query).first()
        if found is None:
            db.commit()  # end the read transaction
            return None
        job_id, institution_id = found
        claimed = db.execute(
            update(BackgroundJob)
            .where(BackgroundJob.id == job_id, BackgroundJob.status == QUEUED)
            .values(
                status=RUNNING,
                attempts=BackgroundJob.attempts + 1,
                locked_at=moment,
                locked_by=worker_id[:120],
                updated_at=moment,
            )
            .execution_options(synchronize_session=False)
        )
        db.commit()
        if getattr(claimed, "rowcount", 0) != 1:
            return None  # another process won the race
    rls.scope_to_institution(db, institution_id)
    job = db.get(BackgroundJob, job_id, populate_existing=True)
    if job is None:
        # Claimed but unreadable: never carry on as if the queue were empty.
        raise RuntimeError(
            f"claimed job {job_id} but cannot read it as institution "
            f"{institution_id}; check the role's grants on background_jobs"
        )
    return job


def complete(db: Session, job: BackgroundJob, *, now: datetime | None = None) -> None:
    """Mark done in the caller's transaction, so the job's effects and its
    completion commit together (a crash before commit simply retries)."""
    moment = now or utcnow()
    job.status = DONE
    job.finished_at = moment
    job.locked_at = None
    job.locked_by = None
    job.updated_at = moment


def fail(
    db: Session, job: BackgroundJob, error: str, *, now: datetime | None = None
) -> bool:
    """Record an error. Returns ``True`` when the job is now permanently
    failed, ``False`` when it was rescheduled for another attempt."""
    moment = now or utcnow()
    job.last_error = error[:MAX_ERROR_CHARS]
    job.locked_at = None
    job.locked_by = None
    job.updated_at = moment
    if job.attempts >= job.max_attempts:
        job.status = FAILED
        job.finished_at = moment
        return True
    job.status = QUEUED
    job.run_after = moment + backoff(job.attempts)
    return False


def stale_job_refs(db: Session, cutoff: datetime) -> list[tuple[uuid.UUID, uuid.UUID]]:
    """(job id, institution id) of running jobs claimed before ``cutoff``.
    Only identifiers: each job is then locked and recovered in a session
    scoped to its own institution (:func:`lock_stale`)."""
    if _is_postgres(db):
        rows = db.execute(_STALE, {"cutoff": cutoff}).all()
    else:
        rows = db.execute(
            select(BackgroundJob.id, BackgroundJob.institution_id)
            .where(BackgroundJob.status == RUNNING, BackgroundJob.locked_at < cutoff)
            .order_by(BackgroundJob.locked_at)
        ).all()
    return [(row[0], row[1]) for row in rows]


def lock_stale(
    db: Session, job_id: uuid.UUID, cutoff: datetime
) -> BackgroundJob | None:
    """The job, locked for this transaction, if it is still running and
    stale; ``None`` if another worker recovered it or it finished meanwhile."""
    query = select(BackgroundJob).where(
        BackgroundJob.id == job_id,
        BackgroundJob.status == RUNNING,
        BackgroundJob.locked_at < cutoff,
    )
    if _is_postgres(db):
        query = query.with_for_update(skip_locked=True)
    return db.scalar(query.execution_options(populate_existing=True))


def pending(db: Session, institution_id: uuid.UUID, kind: str) -> list[BackgroundJob]:
    return list(
        db.scalars(
            select(BackgroundJob).where(
                BackgroundJob.institution_id == institution_id,
                BackgroundJob.kind == kind,
                BackgroundJob.status.in_(ACTIVE),
            )
        )
    )


# ---------------------------------------------------------------------------
# Handlers


@dataclass(frozen=True)
class Handler:
    """``run`` does the work in the given session and leaves its final writes
    uncommitted; the worker commits them together with the job's completion.
    It may commit earlier only to release locks before slow work. ``on_failure``
    runs once, in its own transaction, when the job fails for good, so the
    owning record can be put back into a usable state."""

    run: Callable[[Session, BackgroundJob], None]
    on_failure: Callable[[Session, BackgroundJob, str], None] | None = None


HANDLERS: dict[str, Handler] = {}


def register(kind: str, handler: Handler) -> None:
    HANDLERS[kind] = handler


def handler_for(kind: str) -> Handler | None:
    # Imported for the side effect of registering the built-in handlers.
    import alita.viva_answers  # noqa: F401

    return HANDLERS.get(kind)
