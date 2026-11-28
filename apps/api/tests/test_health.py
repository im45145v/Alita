import asyncio
from collections.abc import Callable, Iterator
from pathlib import Path
from uuid import UUID

import httpx
import pytest
from sqlalchemy import create_engine

from alita.database import get_engine
from alita.main import app


@pytest.fixture
def request_api() -> Iterator[Callable[[str], httpx.Response]]:
    test_engine = create_engine("sqlite+pysqlite:///:memory:")
    app.dependency_overrides[get_engine] = lambda: test_engine

    def request(path: str) -> httpx.Response:
        async def send_request() -> httpx.Response:
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport,
                base_url="http://test",
            ) as client:
                return await client.get(path)

        return asyncio.run(send_request())

    try:
        yield request
    finally:
        app.dependency_overrides.pop(get_engine, None)
        test_engine.dispose()


def test_liveness_does_not_require_database(
    request_api: Callable[[str], httpx.Response],
) -> None:
    response = request_api("/health/live")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": None}
    UUID(response.headers["X-Request-ID"])


def test_readiness_verifies_database_connection(
    request_api: Callable[[str], httpx.Response],
) -> None:
    response = request_api("/health/ready")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "available"}


def test_readiness_reports_database_failure(
    request_api: Callable[[str], httpx.Response],
    tmp_path: Path,
) -> None:
    missing_parent_db = create_engine(
        f"sqlite+pysqlite:///{tmp_path}/missing/database.sqlite"
    )
    app.dependency_overrides[get_engine] = lambda: missing_parent_db

    try:
        response = request_api("/health/ready")
    finally:
        missing_parent_db.dispose()

    assert response.status_code == 503
    assert response.json()["detail"] == {
        "status": "not_ready",
        "database": "unavailable",
    }
