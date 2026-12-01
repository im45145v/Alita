from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from alita.main import app


def test_login_rejects_bad_password(session_factory: sessionmaker[Session]) -> None:
    client = TestClient(app)
    response = client.post(
        "/api/v1/auth/login", json={"email": "aarav@dim.edu", "password": "nope"}
    )
    assert response.status_code == 401
    assert "alita_session" not in response.cookies


def test_login_sets_httponly_cookie_and_me(
    session_factory: sessionmaker[Session],
) -> None:
    client = TestClient(app)
    response = client.post(
        "/api/v1/auth/login",
        json={"email": "ANANYA.RAO@dim.edu", "password": "alita-demo"},
    )
    assert response.status_code == 200
    cookie = response.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie
    me = client.get("/api/v1/auth/me").json()
    assert me["roles"] == ["faculty"]
    assert "assignment.manage" in me["permissions"]
    assert me["institution"]["slug"] == "dim"
    assert client.get("/api/v1/auth/me").headers["cache-control"] == "no-store"


def test_mutations_require_csrf_header(login) -> None:  # type: ignore[no-untyped-def]
    client = login("ananya.rao@dim.edu")
    del client.headers["x-alita-csrf"]
    assert client.post("/api/v1/auth/logout").status_code == 403


def test_logout_revokes_session(login) -> None:  # type: ignore[no-untyped-def]
    client = login("aarav@dim.edu")
    cookie = client.cookies.get("alita_session")
    assert client.post("/api/v1/auth/logout").status_code == 200
    replay = TestClient(app)
    replay.cookies.set("alita_session", cookie or "")
    assert replay.get("/api/v1/auth/me").status_code == 401


def test_unauthenticated_requests_are_rejected(
    session_factory: sessionmaker[Session],
) -> None:
    client = TestClient(app)
    assert client.get("/api/v1/assignments").status_code == 401


def test_login_throttles_repeated_failures(
    session_factory: sessionmaker[Session],
) -> None:
    client = TestClient(app)
    codes = [
        client.post(
            "/api/v1/auth/login", json={"email": "diya@dim.edu", "password": "x"}
        ).status_code
        for _ in range(9)
    ]
    assert codes[-1] == 429
