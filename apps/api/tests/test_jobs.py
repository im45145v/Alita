"""The PostgreSQL-backed job queue and the worker loop, on SQLite."""

import threading
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from alita import jobs, worker
from alita.models import BackgroundJob, Institution


def _institution(factory: sessionmaker[Session]) -> uuid.UUID:
    with factory() as db:
        inst = db.scalars(select(Institution).order_by(Institution.slug)).first()
        assert inst is not None
        return inst.id


def _add(factory: sessionmaker[Session], kind: str = "test.ok", **kw: Any) -> uuid.UUID:
    with factory() as db:
        job = jobs.enqueue(db, _institution(factory), kind, {"n": 1}, **kw)
        db.commit()
        return job.id


def _get(factory: sessionmaker[Session], job_id: uuid.UUID) -> BackgroundJob:
    with factory() as db:
        job = db.get(BackgroundJob, job_id)
        assert job is not None
        return job


class Calls:
    def __init__(self) -> None:
        self.ran: list[uuid.UUID] = []
        self.failed: list[tuple[uuid.UUID, str]] = []
        self.raise_times = 0

    def run(self, db: Session, job: BackgroundJob) -> None:
        self.ran.append(job.id)
        if self.raise_times > 0:
            self.raise_times -= 1
            raise RuntimeError("engine crashed")
        job.payload = {**job.payload, "handled": True}

    def on_failure(self, db: Session, job: BackgroundJob, error: str) -> None:
        self.failed.append((job.id, error))


@pytest.fixture
def calls() -> Iterator[Calls]:
    c = Calls()
    jobs.register("test.ok", jobs.Handler(run=c.run, on_failure=c.on_failure))
    yield c
    jobs.HANDLERS.pop("test.ok", None)


def later(seconds: float) -> datetime:
    return datetime.now(UTC) + timedelta(seconds=seconds)


def test_enqueue_claim_complete(
    session_factory: sessionmaker[Session], worker_factory: sessionmaker[Session]
) -> None:
    job_id = _add(session_factory)
    queued = _get(session_factory, job_id)
    assert queued.status == "queued" and queued.attempts == 0
    with worker_factory() as db:
        job = jobs.claim(db, "w1")
        assert job is not None and job.id == job_id
        assert job.status == "running" and job.attempts == 1
        assert job.locked_by == "w1" and job.locked_at is not None
        # A claimed job is not handed out again.
        with worker_factory() as other:
            assert jobs.claim(other, "w2") is None
        jobs.complete(db, job)
        db.commit()
    done = _get(session_factory, job_id)
    assert done.status == "done" and done.finished_at is not None
    assert done.locked_by is None


def test_claim_respects_run_after_and_order(
    session_factory: sessionmaker[Session],
    worker_factory: sessionmaker[Session],
) -> None:
    future = _add(session_factory, run_after=later(60))
    first = _add(session_factory)
    second = _add(session_factory)
    with worker_factory() as db:
        a = jobs.claim(db, "w")
        b = jobs.claim(db, "w")
        c = jobs.claim(db, "w")
    assert a is not None and b is not None
    assert [a.id, b.id] == [first, second]
    assert c is None  # not due yet
    with worker_factory() as db:
        d = jobs.claim(db, "w", now=later(120))
    assert d is not None and d.id == future


def test_fail_retries_with_backoff_then_fails(
    session_factory: sessionmaker[Session],
    worker_factory: sessionmaker[Session],
) -> None:
    job_id = _add(session_factory, max_attempts=2)
    with worker_factory() as db:
        job = jobs.claim(db, "w")
        assert job is not None
        assert jobs.fail(db, job, "boom") is False
        db.commit()
        assert job.status == "queued" and job.last_error == "boom"
        assert jobs.claim(db, "w") is None  # backing off
        retry = jobs.claim(db, "w", now=later(jobs.backoff(1).total_seconds() + 1))
        assert retry is not None and retry.attempts == 2
        assert jobs.fail(db, retry, "boom again") is True
        db.commit()
    failed = _get(session_factory, job_id)
    assert failed.status == "failed" and failed.finished_at is not None
    assert jobs.backoff(1) < jobs.backoff(2) < jobs.backoff(3)
    assert jobs.backoff(50) == timedelta(seconds=jobs.BACKOFF_MAX_SECONDS)


def test_worker_runs_handler_and_commits_with_completion(
    session_factory: sessionmaker[Session],
    worker_factory: sessionmaker[Session],
    calls: Calls,
) -> None:
    job_id = _add(session_factory)
    assert worker.run_once(worker_factory) == 1
    job = _get(session_factory, job_id)
    assert job.status == "done" and job.payload["handled"] is True
    assert calls.ran == [job_id]
    assert worker.run_once(worker_factory) == 0


def test_worker_retries_a_failing_handler(
    session_factory: sessionmaker[Session],
    worker_factory: sessionmaker[Session],
    calls: Calls,
) -> None:
    calls.raise_times = 1
    job_id = _add(session_factory, max_attempts=3)
    assert worker.run_once(worker_factory) == 1
    job = _get(session_factory, job_id)
    assert job.status == "queued" and "engine crashed" in (job.last_error or "")
    # The handler's partial writes were rolled back.
    assert "handled" not in job.payload
    assert worker.run_once(worker_factory, now=later(60)) == 1
    job = _get(session_factory, job_id)
    assert job.status == "done" and job.attempts == 2
    assert calls.failed == []


def test_worker_gives_up_and_runs_failure_hook(
    session_factory: sessionmaker[Session],
    worker_factory: sessionmaker[Session],
    calls: Calls,
) -> None:
    calls.raise_times = 10
    job_id = _add(session_factory, max_attempts=2)
    worker.run_once(worker_factory)
    worker.run_once(worker_factory, now=later(3600))
    job = _get(session_factory, job_id)
    assert job.status == "failed" and job.attempts == 2
    assert calls.failed and calls.failed[0][0] == job_id
    assert worker.run_once(worker_factory, now=later(7200)) == 0


def test_unknown_kind_fails_at_once(
    session_factory: sessionmaker[Session], worker_factory: sessionmaker[Session]
) -> None:
    job_id = _add(session_factory, kind="test.nobody-handles-this")
    worker.run_once(worker_factory)
    job = _get(session_factory, job_id)
    assert job.status == "failed" and "no handler" in (job.last_error or "")


def test_stale_lock_is_recovered(
    session_factory: sessionmaker[Session],
    worker_factory: sessionmaker[Session],
    calls: Calls,
) -> None:
    job_id = _add(session_factory, max_attempts=3)
    with worker_factory() as db:
        assert jobs.claim(db, "dead-worker") is not None  # then it "crashes"
    stale = timedelta(seconds=600)
    # Not stale yet: left alone.
    assert worker.recover_stale(worker_factory, stale) == 0
    assert _get(session_factory, job_id).status == "running"
    assert worker.recover_stale(worker_factory, stale, now=later(601)) == 1
    job = _get(session_factory, job_id)
    assert job.status == "queued" and "dead-worker" in (job.last_error or "")
    assert job.locked_by is None
    assert worker.run_once(worker_factory, now=later(3600)) == 1
    assert _get(session_factory, job_id).status == "done"


def test_stale_job_out_of_attempts_fails_with_hook(
    session_factory: sessionmaker[Session],
    worker_factory: sessionmaker[Session],
    calls: Calls,
) -> None:
    job_id = _add(session_factory, max_attempts=1)
    with worker_factory() as db:
        assert jobs.claim(db, "dead-worker") is not None
    worker.recover_stale(worker_factory, timedelta(seconds=1), now=later(5))
    assert _get(session_factory, job_id).status == "failed"
    assert [j for j, _ in calls.failed] == [job_id]


def test_once_cli_and_graceful_stop(
    session_factory: sessionmaker[Session],
    worker_factory: sessionmaker[Session],
    calls: Calls,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(worker, "_default_factory", lambda: worker_factory)
    job_id = _add(session_factory)
    assert worker.main(["--once"]) == 0
    assert _get(session_factory, job_id).status == "done"

    # The loop drains work, then waits; setting stop (as SIGTERM does) ends
    # it after the current job.
    second = _add(session_factory)
    stop = threading.Event()
    thread = threading.Thread(
        target=worker.run_forever,
        args=(worker_factory, stop),
        kwargs={
            "worker_id": "t",
            "poll_seconds": 0.05,
            "stale_after": timedelta(seconds=600),
        },
    )
    thread.start()
    for _ in range(100):
        if _get(session_factory, second).status == "done":
            break
        threading.Event().wait(0.05)
    stop.set()
    thread.join(timeout=5)
    assert not thread.is_alive()
    assert _get(session_factory, second).status == "done"


def test_heartbeat_keeps_a_slow_job_from_going_stale(
    session_factory: sessionmaker[Session],
    worker_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(worker, "heartbeat_seconds", lambda: 0.05)
    seen: list[tuple[datetime | None, datetime | None]] = []

    def slow(db: Session, job: BackgroundJob) -> None:
        before = _get(session_factory, job.id).locked_at
        threading.Event().wait(0.5)
        seen.append((before, _get(session_factory, job.id).locked_at))

    jobs.register("test.slow", jobs.Handler(run=slow))
    try:
        job_id = _add(session_factory, kind="test.slow")
        assert worker.run_once(worker_factory, worker_id="slow-worker") == 1
    finally:
        jobs.HANDLERS.pop("test.slow", None)
    ((before, during),) = seen
    assert before is not None and during is not None and during > before
    job = _get(session_factory, job_id)
    assert job.status == "done" and job.locked_at is None
