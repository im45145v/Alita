"""A small job queue on the application's own PostgreSQL database.

No Redis or broker (ADR 0005). Jobs live in ``background_jobs``; workers
claim one at a time with ``SELECT ... FOR UPDATE SKIP LOCKED`` so any number
of worker processes can share the table without taking the same job. On
SQLite (tests) the claim falls back to a guarded ``UPDATE ... WHERE status =
'queued'``, which is enough for one process.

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

from sqlalchemy import select, update
from sqlalchemy.orm import Session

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


def claim(
    db: Session,
    worker_id: str,
    *,
    kinds: tuple[str, ...] | None = None,
    now: datetime | None = None,
) -> BackgroundJob | None:
    """Take the oldest due job and mark it running. Commits the claim so
    other workers see it at once; returns ``None`` when nothing is due."""
    moment = now or utcnow()
    query = (
        select(BackgroundJob.id)
        .where(BackgroundJob.status == QUEUED, BackgroundJob.run_after <= moment)
        .order_by(BackgroundJob.run_after, BackgroundJob.created_at)
        .limit(1)
    )
    if kinds:
        query = query.where(BackgroundJob.kind.in_(kinds))
    if db.get_bind().dialect.name == "postgresql":
        query = query.with_for_update(skip_locked=True)
    job_id = db.scalar(query)
    if job_id is None:
        db.commit()  # end the read transaction
        return None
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
        return None  # another process won the race (SQLite path only)
    return db.get(BackgroundJob, job_id, populate_existing=True)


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


def stale_jobs(
    db: Session, stale_after: timedelta, *, now: datetime | None = None
) -> list[BackgroundJob]:
    """Running jobs claimed longer ago than ``stale_after``, locked for this
    transaction so two workers don't recover the same one."""
    cutoff = (now or utcnow()) - stale_after
    query = select(BackgroundJob).where(
        BackgroundJob.status == RUNNING, BackgroundJob.locked_at < cutoff
    )
    if db.get_bind().dialect.name == "postgresql":
        query = query.with_for_update(skip_locked=True)
    return list(db.scalars(query))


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
