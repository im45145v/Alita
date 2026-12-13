import os
import tempfile
from collections.abc import Iterator

os.environ.setdefault("STORAGE_DIR", tempfile.mkdtemp(prefix="alita-test-store-"))
os.environ["AI_PROVIDER"] = "heuristic"
# Tests never load real speech models; individual tests inject fakes.
os.environ["STT_ENGINE"] = "none"
os.environ["TTS_ENGINE"] = "none"
# The suite checks that the demo admin must use two-step sign-in, as a real
# admin would; test_demo_two_step.py covers the demo exception.
os.environ["DEMO_REQUIRE_TWO_STEP"] = "true"
# Optional: run the whole API suite against PostgreSQL with row-level
# security, the API connecting as alita_app (see tests/rls_support.py). Point
# it at an EMPTY database; every table in it is dropped and recreated.
RLS_PG_URL = os.getenv("ALITA_TEST_RLS_PG_URL")
if RLS_PG_URL:
    os.environ["DB_RLS"] = "true"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from mfa_support import complete_login  # noqa: E402
from sqlalchemy import create_engine, event  # noqa: E402
from sqlalchemy.orm import Session, sessionmaker  # noqa: E402

from alita.database import get_db  # noqa: E402
from alita.main import app  # noqa: E402
from alita.models import Base  # noqa: E402
from alita.seed import DEMO_PASSWORD, seed  # noqa: E402

CSRF = {"x-alita-csrf": "1"}
# The sessions the API itself uses in the current test (alita_app under
# ALITA_TEST_RLS_PG_URL, the same SQLite sessions otherwise).
_APP_FACTORY: list[sessionmaker[Session]] = []


@pytest.fixture(scope="session")
def rls_schema() -> Iterator[str]:
    from rls_support import alembic, migrate_fresh

    assert RLS_PG_URL
    migrate_fresh(RLS_PG_URL)
    try:
        yield RLS_PG_URL
    finally:
        alembic(RLS_PG_URL, "downgrade", "base")


def _rls_session_factory(url: str) -> Iterator[sessionmaker[Session]]:
    """Tests read and seed as the owner; the API runs as alita_app."""
    from rls_support import app_engine, app_sessions, reset_data

    owner = create_engine(url)
    reset_data(owner)
    factory = sessionmaker(bind=owner, expire_on_commit=False)
    with factory() as db:
        seed(db)
    engine = app_engine(url)
    app_factory = app_sessions(engine)

    def override() -> Iterator[Session]:
        db = app_factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override
    _APP_FACTORY[:] = [app_factory]
    try:
        yield factory
    finally:
        _APP_FACTORY.clear()
        app.dependency_overrides.pop(get_db, None)
        engine.dispose()
        owner.dispose()


@pytest.fixture
def session_factory(
    tmp_path: object, request: pytest.FixtureRequest
) -> Iterator[sessionmaker[Session]]:
    if RLS_PG_URL:
        yield from _rls_session_factory(request.getfixturevalue("rls_schema"))
        return
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path}/alita.sqlite")

    # Enforce foreign keys (including the composite tenant keys) as
    # PostgreSQL does, so every API test also checks tenant consistency.
    @event.listens_for(engine, "connect")
    def _foreign_keys_on(conn, _record):  # type: ignore[no-untyped-def]
        conn.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as db:
        seed(db)

    def override() -> Iterator[Session]:
        db = factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override
    _APP_FACTORY[:] = [factory]
    try:
        yield factory
    finally:
        _APP_FACTORY.clear()
        app.dependency_overrides.pop(get_db, None)
        engine.dispose()


@pytest.fixture
def worker_factory(session_factory: sessionmaker[Session]) -> sessionmaker[Session]:
    """Sessions for the background worker: the API's own role, so that with
    ALITA_TEST_RLS_PG_URL the worker runs as alita_app under row-level
    security, as in production. ``session_factory`` stays the owner, for
    seeding and checking."""
    return _APP_FACTORY[0]


@pytest.fixture
def login(session_factory: sessionmaker[Session]):  # type: ignore[no-untyped-def]
    def _login(email: str) -> TestClient:
        client = TestClient(app)
        response = client.post(
            "/api/v1/auth/login", json={"email": email, "password": DEMO_PASSWORD}
        )
        assert response.status_code == 200, response.text
        # Admins finish the second step (enrolling on their first sign-in).
        complete_login(client, response.json(), email, session_factory)
        client.headers.update(CSRF)
        return client

    return _login
