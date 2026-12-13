"""Helpers for running the API against PostgreSQL as the row-level security
role alita_app. Used by test_rls_postgres.py and, with ALITA_TEST_RLS_PG_URL,
by conftest.py to run the whole suite that way."""

from __future__ import annotations

import os
from pathlib import Path

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from alita.rls import APP_ROLE

ALEMBIC_INI = Path(__file__).resolve().parents[1] / "alembic.ini"


def alembic(url: str, direction: str, revision: str) -> None:
    from alembic.config import Config

    from alembic import command

    previous = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = url
    try:
        getattr(command, direction)(Config(str(ALEMBIC_INI)), revision)
    finally:
        if previous is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = previous


def migrate_fresh(url: str) -> None:
    """Rebuild the schema with the real migrations and let the connecting
    (owner) role switch to alita_app."""
    alembic(url, "downgrade", "base")
    alembic(url, "upgrade", "head")
    engine = create_engine(url)
    with engine.begin() as conn:
        # A superuser needs nothing; a CREATEROLE owner needs membership.
        conn.execute(text(f"GRANT {APP_ROLE} TO CURRENT_USER"))
    engine.dispose()


def reset_data(owner: Engine) -> None:
    """Empty every table (TRUNCATE skips the append-only row triggers)."""
    with owner.begin() as conn:
        tables = conn.execute(
            text(
                "SELECT tablename FROM pg_tables WHERE schemaname = current_schema() "
                "AND tablename <> 'alembic_version'"
            )
        ).scalars()
        conn.execute(text(f"TRUNCATE {', '.join(tables)} CASCADE"))


def app_engine(url: str, pool_size: int = 5) -> Engine:
    """Connections that act as alita_app, as a production API would."""
    return create_engine(
        url,
        pool_size=pool_size,
        max_overflow=0,
        connect_args={"options": f"-c role={APP_ROLE}"},
    )


def app_sessions(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, expire_on_commit=False)
