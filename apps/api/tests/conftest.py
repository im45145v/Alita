import os
import tempfile
from collections.abc import Iterator

os.environ.setdefault("STORAGE_DIR", tempfile.mkdtemp(prefix="alita-test-store-"))
os.environ["AI_PROVIDER"] = "heuristic"
# Tests never load real speech models; individual tests inject fakes.
os.environ["STT_ENGINE"] = "none"
os.environ["TTS_ENGINE"] = "none"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import Session, sessionmaker  # noqa: E402

from alita.database import get_db  # noqa: E402
from alita.main import app  # noqa: E402
from alita.models import Base  # noqa: E402
from alita.routers import auth  # noqa: E402
from alita.seed import DEMO_PASSWORD, seed  # noqa: E402

CSRF = {"x-alita-csrf": "1"}


@pytest.fixture
def session_factory(tmp_path: object) -> Iterator[sessionmaker[Session]]:
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path}/alita.sqlite")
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
    auth._FAILURES.clear()
    try:
        yield factory
    finally:
        app.dependency_overrides.pop(get_db, None)
        engine.dispose()


@pytest.fixture
def login(session_factory: sessionmaker[Session]):  # type: ignore[no-untyped-def]
    def _login(email: str) -> TestClient:
        client = TestClient(app)
        response = client.post(
            "/api/v1/auth/login", json={"email": email, "password": DEMO_PASSWORD}
        )
        assert response.status_code == 200, response.text
        client.headers.update(CSRF)
        return client

    return _login
