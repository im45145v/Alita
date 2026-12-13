"""Concurrent workers on real PostgreSQL never claim the same job.

Skipped unless ALITA_TEST_PG_URL points at an EMPTY PostgreSQL database with
pgvector available (the test migrates it to head and back to base), e.g.

    ALITA_TEST_PG_URL=postgresql+psycopg://alita@localhost:5432/alita_test \\
        pytest apps/api/tests/test_jobs_postgres.py
"""

import os
import threading
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import Engine, create_engine, select, text
from sqlalchemy.orm import Session, sessionmaker

from alita import jobs
from alita.models import BackgroundJob, Institution

PG_URL = os.getenv("ALITA_TEST_PG_URL")
pytestmark = pytest.mark.skipif(not PG_URL, reason="ALITA_TEST_PG_URL not set")

ALEMBIC_INI = Path(__file__).resolve().parents[1] / "alembic.ini"


def _alembic(direction: str, revision: str, monkeypatch: pytest.MonkeyPatch) -> None:
    from alembic.config import Config

    from alembic import command

    monkeypatch.setenv("DATABASE_URL", PG_URL or "")
    getattr(command, direction)(Config(str(ALEMBIC_INI)), revision)


@pytest.fixture
def pg(monkeypatch: pytest.MonkeyPatch) -> Iterator[Engine]:
    engine = create_engine(PG_URL or "", pool_size=10)
    _alembic("downgrade", "base", monkeypatch)
    _alembic("upgrade", "head", monkeypatch)
    try:
        yield engine
    finally:
        engine.dispose()
        _alembic("downgrade", "base", monkeypatch)


def _institution(factory: sessionmaker[Session]) -> uuid.UUID:
    with factory() as db:
        inst = Institution(name="Queue test", slug=f"q-{uuid.uuid4().hex[:8]}")
        db.add(inst)
        db.commit()
        return inst.id


def test_skip_locked_claim_skips_a_job_another_worker_holds(pg: Engine) -> None:
    factory = sessionmaker(bind=pg, expire_on_commit=False)
    inst = _institution(factory)
    with factory() as db:
        first = jobs.enqueue(db, inst, "test.pg", {"n": 1})
        second = jobs.enqueue(db, inst, "test.pg", {"n": 2})
        db.commit()
    first_id, second_id = first.id, second.id

    holder = factory()
    try:
        # Worker A has selected the oldest job FOR UPDATE and not committed.
        held = holder.scalar(
            select(BackgroundJob.id)
            .where(BackgroundJob.status == "queued")
            .order_by(BackgroundJob.run_after, BackgroundJob.created_at)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        assert held == first_id
        with factory() as other:
            # Fail fast instead of hanging if the claim ever waits on a lock.
            other.execute(text("SET lock_timeout = '2s'"))
            claimed = jobs.claim(other, "worker-b")
        assert claimed is not None and claimed.id == second_id
    finally:
        holder.rollback()
        holder.close()


def test_concurrent_claimers_never_share_a_job(pg: Engine) -> None:
    factory = sessionmaker(bind=pg, expire_on_commit=False)
    inst = _institution(factory)
    total = 60
    with factory() as db:
        for n in range(total):
            jobs.enqueue(db, inst, "test.pg", {"n": n})
        db.commit()

    workers = 6
    barrier = threading.Barrier(workers)
    claimed: dict[str, list[uuid.UUID]] = {}
    errors: list[BaseException] = []

    def run(name: str) -> None:
        mine: list[uuid.UUID] = []
        try:
            barrier.wait()
            with factory() as db:
                while (job := jobs.claim(db, name)) is not None:
                    mine.append(job.id)
        except BaseException as exc:  # surfaced below
            errors.append(exc)
        claimed[name] = mine

    threads = [threading.Thread(target=run, args=(f"w{i}",)) for i in range(workers)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    assert not errors
    every = [job_id for ids in claimed.values() for job_id in ids]
    assert len(every) == total
    assert len(set(every)) == total  # no job was claimed twice
    with factory() as db:
        rows = list(db.scalars(select(BackgroundJob)))
    assert all(r.status == "running" and r.attempts == 1 for r in rows)
    assert {r.locked_by for r in rows} <= set(claimed)
