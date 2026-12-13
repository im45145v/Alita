"""Background worker for slow per-answer work (ADR 0005).

Run ``python -m alita.worker`` next to the API with ``JOB_MODE=queue``. It
polls the ``background_jobs`` table, runs one job at a time, retries failures
with exponential backoff and recovers jobs whose worker died. Run several
copies to process more answers at once; ``SKIP LOCKED`` keeps them apart.

``python -m alita.worker --once`` processes everything that is due and exits
(for tests, cron or a one-off drain).

With PostgreSQL row-level security the worker connects as ``alita_app``,
like the API, with ``DB_RLS=true``. It finds work only through the claim
and stale-job functions of migration 0010, which return a job's id and
institution, and scopes every session that touches a job to that job's
institution first (``alita.rls.scope_to_institution``), so the handler's
queries see one institution's rows only.
"""

from __future__ import annotations

import argparse
import logging
import os
import signal
import socket
import threading
import uuid
from collections.abc import Sequence
from datetime import datetime, timedelta
from types import FrameType

from sqlalchemy import update
from sqlalchemy.orm import Session, sessionmaker

from alita import jobs, rls
from alita.config import settings
from alita.models import BackgroundJob

log = logging.getLogger("alita.worker")


def worker_name() -> str:
    return f"{socket.gethostname()}:{os.getpid()}"


def _default_factory() -> sessionmaker[Session]:
    from alita.database import SessionLocal

    return SessionLocal


def _record_failure(
    factory: sessionmaker[Session],
    job_id: uuid.UUID,
    institution_id: uuid.UUID,
    error: str,
    *,
    permanent: bool = False,
) -> str:
    """Store the error in a fresh transaction; run the failure hook if the
    job is out of attempts. Returns the job's new status."""
    with factory() as db:
        rls.scope_to_institution(db, institution_id)
        job = db.get(BackgroundJob, job_id)
        if job is None:
            return jobs.FAILED
        if permanent:
            job.attempts = max(job.attempts, job.max_attempts)
        final = jobs.fail(db, job, error)
        handler = jobs.handler_for(job.kind)
        if final and handler is not None and handler.on_failure is not None:
            try:
                with db.begin_nested():
                    handler.on_failure(db, job, error)
            except Exception:
                log.exception("failure hook for job %s raised", job_id)
        status = job.status
        db.commit()
    return status


def heartbeat_seconds() -> float:
    """How often a running job's lock is refreshed: well inside the stale
    timeout, so a job that is merely slow is never taken for abandoned."""
    return max(1.0, settings.job_stale_seconds / 4)


def _heartbeat(
    factory: sessionmaker[Session],
    job_id: uuid.UUID,
    institution_id: uuid.UUID,
    worker_id: str,
    stop: threading.Event,
    every: float,
) -> None:
    """Keep ``locked_at`` fresh while this worker still holds the job.

    Without it a job running longer than the stale timeout (a long answer
    on a slow CPU, a slow evaluation at the end of the viva) would be put
    back in the queue while it is still running, and a second worker would
    remux and transcribe the same recording at the same time."""
    while not stop.wait(every):
        try:
            with factory() as db:
                # Under row-level security an unscoped UPDATE would match
                # nothing and the job would silently go stale.
                rls.scope_to_institution(db, institution_id)
                result = db.execute(
                    update(BackgroundJob)
                    .where(
                        BackgroundJob.id == job_id,
                        BackgroundJob.status == jobs.RUNNING,
                        BackgroundJob.locked_by == worker_id,
                    )
                    .values(locked_at=jobs.utcnow())
                    .execution_options(synchronize_session=False)
                )
                db.commit()
            if getattr(result, "rowcount", 1) != 1 and not stop.is_set():
                log.warning("heartbeat for job %s matched no running job", job_id)
        except Exception:
            log.warning("heartbeat for job %s failed", job_id, exc_info=True)


def execute(factory: sessionmaker[Session], db: Session, job: BackgroundJob) -> str:
    """Run one claimed job. Its effects and its completion commit together."""
    job_id, kind, institution_id = job.id, job.kind, job.institution_id
    handler = jobs.handler_for(kind)
    if handler is None:
        db.rollback()
        log.error("job %s has unknown kind %r", job_id, kind)
        return _record_failure(
            factory,
            job_id,
            institution_id,
            f"no handler for job kind {kind!r}",
            permanent=True,
        )
    beat_stop = threading.Event()
    beat = threading.Thread(
        target=_heartbeat,
        args=(
            factory,
            job_id,
            institution_id,
            job.locked_by or "",
            beat_stop,
            heartbeat_seconds(),
        ),
        name=f"heartbeat-{job_id}",
        daemon=True,
    )
    beat.start()
    try:
        handler.run(db, job)
        jobs.complete(db, job)
        db.commit()
    except Exception as exc:
        db.rollback()
        log.exception("job %s (%s) failed", job_id, kind)
        return _record_failure(
            factory, job_id, institution_id, f"{type(exc).__name__}: {exc}"
        )
    finally:
        beat_stop.set()
        beat.join(timeout=30)
    log.info("job %s (%s) done", job_id, kind)
    return jobs.DONE


def recover_stale(
    factory: sessionmaker[Session],
    stale_after: timedelta,
    *,
    now: datetime | None = None,
) -> int:
    """Put jobs whose worker vanished back in the queue (or fail them for
    good if they are out of attempts). Returns how many were recovered.

    Each job is recovered in its own transaction scoped to its institution,
    so the failure hook writes under that institution only."""
    cutoff = (now or jobs.utcnow()) - stale_after
    with factory() as db:
        refs = jobs.stale_job_refs(db, cutoff)
        db.commit()
    recovered = 0
    for job_id, institution_id in refs:
        with factory() as db:
            rls.scope_to_institution(db, institution_id)
            job = jobs.lock_stale(db, job_id, cutoff)
            if job is None:
                db.commit()  # finished or taken by another worker meanwhile
                continue
            error = f"worker {job.locked_by or 'unknown'} stopped before finishing"
            log.warning("recovering stale job %s: %s", job.id, error)
            final = jobs.fail(db, job, error, now=now)
            handler = jobs.handler_for(job.kind)
            if final and handler is not None and handler.on_failure is not None:
                try:
                    with db.begin_nested():
                        handler.on_failure(db, job, error)
                except Exception:
                    log.exception("failure hook for job %s raised", job.id)
            db.commit()
            recovered += 1
    return recovered


def run_once(
    factory: sessionmaker[Session] | None = None,
    *,
    worker_id: str | None = None,
    max_jobs: int | None = None,
    stale_after: timedelta | None = None,
    now: datetime | None = None,
    stop: threading.Event | None = None,
) -> int:
    """Process every job that is due (up to ``max_jobs``); return the count."""
    factory = factory or _default_factory()
    worker_id = worker_id or worker_name()
    recover_stale(
        factory,
        stale_after or timedelta(seconds=settings.job_stale_seconds),
        now=now,
    )
    done = 0
    while max_jobs is None or done < max_jobs:
        if stop is not None and stop.is_set():
            break
        with factory() as db:
            job = jobs.claim(db, worker_id, now=now)
            if job is None:
                break
            execute(factory, db, job)
        done += 1
    return done


def run_forever(
    factory: sessionmaker[Session],
    stop: threading.Event,
    *,
    worker_id: str,
    poll_seconds: float,
    stale_after: timedelta,
) -> None:
    log.info("worker %s started (poll %.1fs)", worker_id, poll_seconds)
    while not stop.is_set():
        try:
            processed = run_once(
                factory, worker_id=worker_id, stale_after=stale_after, stop=stop
            )
        except Exception:
            # Database restarting and the like: keep the worker alive.
            log.exception("worker loop error; retrying")
            processed = 0
        if processed == 0:
            stop.wait(poll_seconds)
    log.info("worker %s stopped", worker_id)


def check_row_level_security(factory: sessionmaker[Session]) -> None:
    """Like the API's startup check: with DB_RLS on, log whether PostgreSQL
    enforces it for the role this worker connects as."""
    if not rls.enabled():
        return
    try:
        with factory() as db:
            problems = rls.enforcement_problems(db.connection())
    except Exception as exc:  # a check must not stop the worker
        log.error("rls_check_failed", extra={"error_type": type(exc).__name__})
        return
    if problems:
        log.error("rls_not_enforced", extra={"problems": problems})
    else:
        log.info("rls_enforced")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m alita.worker", description=__doc__.split("\n")[0]
    )
    parser.add_argument(
        "--once", action="store_true", help="process due jobs, then exit"
    )
    parser.add_argument(
        "--poll-interval",
        type=float,
        default=settings.worker_poll_seconds,
        help="seconds to wait when the queue is empty",
    )
    parser.add_argument(
        "--stale-after",
        type=int,
        default=settings.job_stale_seconds,
        help="seconds after which a running job counts as abandoned",
    )
    parser.add_argument("--max-jobs", type=int, default=None)
    args = parser.parse_args(argv)

    from alita.logging_config import configure_logging

    configure_logging()
    if not settings.queue_jobs:
        log.warning(
            "JOB_MODE is %r: the API processes answers inline and will not "
            "queue any; this worker only drains jobs already queued",
            settings.job_mode,
        )
    factory = _default_factory()
    check_row_level_security(factory)
    worker_id = worker_name()
    stale_after = timedelta(seconds=args.stale_after)
    if args.once:
        count = run_once(
            factory,
            worker_id=worker_id,
            max_jobs=args.max_jobs,
            stale_after=stale_after,
        )
        log.info("processed %d job(s)", count)
        return 0

    stop = threading.Event()

    def _stop(signum: int, _frame: FrameType | None) -> None:
        log.info("signal %d: finishing the current job, then stopping", signum)
        stop.set()

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    run_forever(
        factory,
        stop,
        worker_id=worker_id,
        poll_seconds=args.poll_interval,
        stale_after=stale_after,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
