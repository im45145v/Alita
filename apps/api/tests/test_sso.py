"""Institution sign-in (OpenID Connect) against a fake provider."""

import base64
import hashlib
import json
import time
from datetime import timedelta
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from alita import oidc
from alita.config import settings
from alita.main import app
from alita.models import (
    AccountSetupToken,
    AuditLog,
    ExternalIdentity,
    IdentityProvider,
    Institution,
    Membership,
    MfaChallenge,
    OidcLoginState,
    User,
)
from alita.seed import DEMO_PASSWORD
from alita.sso import ConfigError, add_provider, parse_domains, set_enabled

ISSUER = "https://idp.dim.example"
CLIENT_ID = "alita-dim"
SECRET_ENV = "OIDC_TEST_DIM_SECRET"
SECRET = "s3cret-value"
CSRF = {"x-alita-csrf": "1"}

# A throwaway 2048-bit RSA key made for these tests only.
TEST_N = int(
    "baa426c77c5d5aeb685ea0acc531dc719cb103577f552f3430314fe4693c0b82"
    "9b0a649186a7c18f4b307dfe9a103de2ac382d8e28098cfcfeb79d17c35c711c"
    "5e6ed9d7185da964c111abd5a3f5cb98963e58569db4f4082ddfd5068e21c147"
    "4f587911b54f47148b454b11d6a1c7837d389706df88301a4b5d8bc590e11e24"
    "a38577889f5b4282004d33d51bad013da43b703f2680405f60f4df6eee0a9cad"
    "1932196175bd196dc3304e225025675f7f7faa0b04e98d3b04b763759bd4746d"
    "5b88f2eac91638d93a20b869660983b9f6ecac4c7fc7a3dbf4be5c86deafead7"
    "d0e685fbdb26913270a38cca554e54cc9b30aa7406234471cf2033709f3ea56d",
    16,
)
TEST_D = int(
    "40f5f50ca7987420679c392f8010990bf8a5062246b93e9a7be9f61fb7d64894"
    "5419fb2891531a60e6476385eb61bbcc85385db66b8e57075b93792d97aa32ad"
    "b3a01c8de85cbe43533142f2f824dd0d66371ef113e5e0efbcc624adc0f1f195"
    "4fe7c376e31a6c88c08e292326911b4287f08644751fca2eb20c8e5e63361ebd"
    "4460d81f7dc9b13906427133893b0c0121f2ef32c474f3a10aa46dbc399a09b8"
    "1ff781bb717f835314f47b7afe8301218223464a5a4c6f84c869e95ea131dc2d"
    "85c6f0a5affb49ef343a805a8d51e63f48eb0c9caa62d6b0ace2df77ccba1ba7"
    "37004f9d765e37b86bc9fcb5d1c91d11d004ef28f867169088948ea428a98d",
    16,
)
TEST_E = 65537


def _b64(data: dict[str, Any] | bytes) -> str:
    raw = data if isinstance(data, bytes) else json.dumps(data).encode()
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _int_b64(value: int) -> str:
    return _b64(value.to_bytes((value.bit_length() + 7) // 8, "big"))


def sign_rs256(signing_input: bytes, d: int = TEST_D, n: int = TEST_N) -> str:
    size = (n.bit_length() + 7) // 8
    digest_info = (
        bytes.fromhex("3031300d060960864801650304020105000420")
        + hashlib.sha256(signing_input).digest()
    )
    block = b"\x00\x01" + b"\xff" * (size - len(digest_info) - 3) + b"\x00"
    m = int.from_bytes(block + digest_info, "big")
    return _b64(pow(m, d, n).to_bytes(size, "big"))


class FakeProvider:
    """Stands in for the provider's discovery and token endpoints."""

    def __init__(self) -> None:
        self.claims: dict[str, Any] = {}
        self.header: dict[str, Any] = {"alg": "RS256", "kid": "k1"}
        self.pending: dict[str, dict[str, str]] = {}  # code -> auth params
        self.token_calls: list[dict[str, str]] = []
        self.jwks_fetches = 0
        self.keys: list[dict[str, Any]] = [
            {
                "kty": "RSA",
                "use": "sig",
                "kid": "k1",
                "n": _int_b64(TEST_N),
                "e": "AQAB",
            }
        ]
        self.sign = True

    def get_json(self, url: str) -> dict[str, Any]:
        if url == ISSUER + "/jwks":
            self.jwks_fetches += 1
            return {"keys": self.keys}
        assert url == ISSUER + "/.well-known/openid-configuration"
        return {
            "issuer": ISSUER,
            "authorization_endpoint": ISSUER + "/authorize",
            "token_endpoint": ISSUER + "/token",
            "jwks_uri": ISSUER + "/jwks",
        }

    def authorize(self, location: str, code: str = "code-1") -> str:
        """What the provider does after the person signs in there."""
        params = {k: v[0] for k, v in parse_qs(urlsplit(location).query).items()}
        self.pending[code] = params
        return f"/api/v1/auth/oidc/callback?state={params['state']}&code={code}"

    def post_form(self, url: str, form: dict[str, str]) -> dict[str, Any]:
        assert url == ISSUER + "/token"
        self.token_calls.append(form)
        params = self.pending.pop(form["code"])
        verifier_hash = hashlib.sha256(form["code_verifier"].encode()).digest()
        challenge = base64.urlsafe_b64encode(verifier_hash).rstrip(b"=").decode()
        assert challenge == params["code_challenge"]
        assert form["client_secret"] == SECRET
        assert form["redirect_uri"] == params["redirect_uri"]
        now = int(time.time())
        claims = {
            "iss": ISSUER,
            "aud": CLIENT_ID,
            "sub": "sub-isha",
            "email": "isha@dim.edu",
            "email_verified": True,
            "iat": now,
            "exp": now + 300,
            "nonce": params["nonce"],
        } | self.claims
        claims = {k: v for k, v in claims.items() if v is not None}
        signing_input = f"{_b64(self.header)}.{_b64(claims)}"
        # sign=False: a real signature over different claims (a tampered token).
        signed = signing_input if self.sign else signing_input + "tampered"
        signature = sign_rs256(signed.encode())
        return {"id_token": f"{signing_input}.{signature}"}


@pytest.fixture
def idp(
    monkeypatch: pytest.MonkeyPatch, session_factory: sessionmaker[Session]
) -> FakeProvider:
    fake = FakeProvider()
    monkeypatch.setattr(oidc, "http_get_json", fake.get_json)
    monkeypatch.setattr(oidc, "http_post_form", fake.post_form)
    monkeypatch.setattr(oidc, "_discovery_cache", {})
    monkeypatch.setattr(oidc, "_jwks_cache", {})
    monkeypatch.setenv(SECRET_ENV, SECRET)
    with session_factory() as db:
        add_provider(
            db,
            institution_slug="dim",
            slug="dim-sso",
            name="DIM single sign-on",
            issuer=ISSUER,
            client_id=CLIENT_ID,
            secret_env=SECRET_ENV,
            domains=["dim.edu", "northfield.edu"],
        )
        db.commit()
    return fake


def _rostered(session_factory: sessionmaker[Session], admin: TestClient) -> None:
    csv = "email,name,role,courses\nisha@dim.edu,Isha Kapoor,student,SM-401\n"
    response = admin.post("/api/v1/admin/roster/import", json={"csv": csv})
    assert response.status_code == 200, response.text


def _sign_in(idp: FakeProvider, client: TestClient | None = None) -> Any:
    client = client or TestClient(app)
    start = client.get(
        "/api/v1/auth/oidc/dim-sso/start",
        params={"login_hint": "isha@dim.edu"},
        follow_redirects=False,
    )
    assert start.status_code == 303, start.text
    location = start.headers["location"]
    assert location.startswith(ISSUER + "/authorize?")
    callback = idp.authorize(location)
    response = client.get(callback, follow_redirects=False)
    return client, response


def _sso_code(response: Any) -> str | None:
    location = response.headers["location"]
    if "sso=" not in location:
        return None
    return location.rsplit("sso=", 1)[-1]


def test_discover_finds_provider_by_email_domain(idp: FakeProvider) -> None:
    client = TestClient(app)
    found = client.post("/api/v1/auth/oidc/discover", json={"email": "x@DIM.edu"})
    assert found.json() == {
        "available": True,
        "provider": "dim-sso",
        "display_name": "DIM single sign-on",
    }
    other = client.post("/api/v1/auth/oidc/discover", json={"email": "x@gmail.com"})
    assert other.json() == {"available": False}


def test_start_sends_pkce_state_nonce_and_binds_browser(idp: FakeProvider) -> None:
    client = TestClient(app)
    start = client.get(
        "/api/v1/auth/oidc/dim-sso/start",
        params={"login_hint": "isha@dim.edu"},
        follow_redirects=False,
    )
    params = parse_qs(urlsplit(start.headers["location"]).query)
    assert params["response_type"] == ["code"]
    assert params["client_id"] == [CLIENT_ID]
    assert params["code_challenge_method"] == ["S256"]
    assert params["redirect_uri"] == [settings.oidc_redirect_uri]
    assert params["login_hint"] == ["isha@dim.edu"]
    assert "openid" in params["scope"][0].split()
    assert len(params["state"][0]) >= 40 and len(params["nonce"][0]) >= 40
    cookie = start.headers["set-cookie"]
    assert oidc.BROWSER_COOKIE in cookie and "HttpOnly" in cookie
    assert f"Path={oidc.COOKIE_PATH}" in cookie


def test_first_sign_in_links_rostered_person_and_opens_session(
    login, idp: FakeProvider, session_factory: sessionmaker[Session]
) -> None:  # type: ignore[no-untyped-def]
    admin = login("admin@dim.edu")
    _rostered(session_factory, admin)
    client, response = _sign_in(idp)
    assert response.status_code == 303
    assert response.headers["location"] == f"{settings.web_base_url}/#/"
    me = client.get("/api/v1/auth/me")
    assert me.status_code == 200, me.text
    assert me.json()["user"]["email"] == "isha@dim.edu"
    assert me.json()["institution"]["slug"] == "dim"

    with session_factory() as db:
        isha = db.scalar(select(User).where(User.email == "isha@dim.edu"))
        assert isha is not None
        link = db.scalar(
            select(ExternalIdentity).where(ExternalIdentity.user_id == isha.id)
        )
        assert link is not None and link.subject == "sub-isha"
        # The import's setup link stops working once the account is in use.
        tokens = db.scalars(
            select(AccountSetupToken).where(AccountSetupToken.user_id == isha.id)
        ).all()
        assert tokens and all(t.revoked_at is not None for t in tokens)
        actions = set(
            db.scalars(select(AuditLog.action).where(AuditLog.actor_id == isha.id))
        )
        assert {"auth.sso_linked", "auth.sso_login"} <= actions

    members = {m["email"]: m for m in admin.get("/api/v1/admin/members").json()}
    assert members["isha@dim.edu"]["sso"] is True
    assert members["isha@dim.edu"]["account"] == "active"
    reissue = admin.post(
        f"/api/v1/admin/members/{members['isha@dim.edu']['id']}/setup-link"
    )
    assert reissue.status_code == 409


def test_later_sign_in_follows_subject_not_email(
    login, idp: FakeProvider, session_factory: sessionmaker[Session]
) -> None:  # type: ignore[no-untyped-def]
    _rostered(session_factory, login("admin@dim.edu"))
    _, first = _sign_in(idp)
    assert _sso_code(first) is None
    # The provider now reports another email for the same person.
    idp.claims = {"email": "aarav@dim.edu"}
    client, second = _sign_in(idp)
    assert _sso_code(second) is None
    assert client.get("/api/v1/auth/me").json()["user"]["email"] == "isha@dim.edu"
    with session_factory() as db:
        assert len(db.scalars(select(ExternalIdentity)).all()) == 1


def test_existing_password_account_can_also_use_sso(
    idp: FakeProvider, session_factory: sessionmaker[Session]
) -> None:
    idp.claims = {"sub": "sub-aarav", "email": "aarav@dim.edu"}
    client, response = _sign_in(idp)
    assert _sso_code(response) is None
    assert client.get("/api/v1/auth/me").json()["user"]["email"] == "aarav@dim.edu"


def test_admin_signing_in_with_the_institution_skips_two_step(
    idp: FakeProvider, session_factory: sessionmaker[Session]
) -> None:
    # The institution's provider decides on extra factors for its people;
    # Alita's own two-step sign-in is for password sign-in only.
    idp.claims = {"sub": "sub-admin", "email": "admin@dim.edu"}
    client, response = _sign_in(idp)
    assert _sso_code(response) is None
    me = client.get("/api/v1/auth/me").json()
    assert me["user"]["email"] == "admin@dim.edu"
    assert "members.manage" in me["permissions"]
    assert me["two_step"]["required"] is True and me["two_step"]["enabled"] is False
    assert client.get("/api/v1/admin/audit").status_code == 200
    with session_factory() as db:
        assert db.scalars(select(MfaChallenge)).all() == []
    # A password sign-in by the same admin still has to enrol.
    password = TestClient(app).post(
        "/api/v1/auth/login",
        json={"email": "admin@dim.edu", "password": DEMO_PASSWORD},
    )
    assert password.json() == {"ok": False, "next": "mfa_enrol"}


@pytest.mark.parametrize(
    ("claims", "code"),
    [
        ({"email": "nobody@dim.edu"}, "not_on_roster"),
        ({"email": "aarav@gmail.com"}, "not_on_roster"),
        ({"email": None}, "not_on_roster"),
        ({"email": "aarav@dim.edu", "email_verified": False}, "email_unverified"),
        ({"email": "aarav@dim.edu", "email_verified": None}, "email_unverified"),
        # On the provider's domain list, but not a member of this institution.
        ({"email": "student@northfield.edu"}, "not_on_roster"),
        ({"aud": "someone-else"}, "provider_rejected"),
        ({"aud": [CLIENT_ID, "other"]}, "provider_rejected"),
        ({"iss": "https://evil.example"}, "provider_rejected"),
        ({"nonce": "replayed"}, "provider_rejected"),
        ({"exp": int(time.time()) - 3600}, "provider_rejected"),
        ({"iat": int(time.time()) + 3600}, "provider_rejected"),
        ({"sub": ""}, "provider_rejected"),
    ],
)
def test_refused_sign_ins_open_no_session(
    idp: FakeProvider,
    session_factory: sessionmaker[Session],
    claims: dict[str, Any],
    code: str,
) -> None:
    idp.claims = claims
    client, response = _sign_in(idp)
    assert _sso_code(response) == code
    assert client.get("/api/v1/auth/me").status_code == 401
    with session_factory() as db:
        assert db.scalars(select(ExternalIdentity)).all() == []
        failure = db.scalar(
            select(AuditLog).where(
                AuditLog.action == "auth.sso_login", AuditLog.outcome == "failure"
            )
        )
        assert failure is not None and failure.details["provider"] == "dim-sso"


@pytest.mark.parametrize(
    "header", [{"alg": "none"}, {"alg": "HS256", "kid": "k1"}, {"kid": "k1"}]
)
def test_unsigned_or_unsupported_token_is_refused(
    idp: FakeProvider, header: dict[str, Any]
) -> None:
    idp.header = header
    idp.claims = {"email": "aarav@dim.edu"}
    _, response = _sign_in(idp)
    assert _sso_code(response) == "provider_rejected"


def test_bad_signature_is_refused(idp: FakeProvider) -> None:
    idp.sign = False
    idp.claims = {"email": "aarav@dim.edu"}
    client, response = _sign_in(idp)
    assert _sso_code(response) == "provider_rejected"
    assert client.get("/api/v1/auth/me").status_code == 401


def test_token_signed_by_another_key_is_refused(idp: FakeProvider) -> None:
    """Same kid, different modulus: a forged token must not pass."""
    other_n = TEST_N + 2  # odd, same length, not the signer's key
    idp.keys = [{"kty": "RSA", "kid": "k1", "n": _int_b64(other_n), "e": "AQAB"}]
    idp.claims = {"email": "aarav@dim.edu"}
    _, response = _sign_in(idp)
    assert _sso_code(response) == "provider_rejected"


def test_small_rsa_keys_are_ignored(idp: FakeProvider) -> None:
    small = 0xC5F1 * 0xC5F7  # tiny modulus
    idp.keys.append({"kty": "RSA", "kid": "weak", "n": _int_b64(small), "e": "AQAB"})
    assert set(oidc.signing_keys(ISSUER)) == {"k1"}


def test_unknown_kid_refetches_keys_once(idp: FakeProvider) -> None:
    """Key rotation: a token with a new kid triggers one fresh key fetch."""
    idp.claims = {"email": "aarav@dim.edu"}
    _, first = _sign_in(idp)
    assert _sso_code(first) is None and idp.jwks_fetches == 1
    idp.header = {"alg": "RS256", "kid": "k2"}
    idp.keys = [dict(idp.keys[0], kid="k2")]
    _, second = _sign_in(idp)
    assert _sso_code(second) is None and idp.jwks_fetches == 2


def test_trust_email_accepts_issuer_without_email_verified(
    idp: FakeProvider, session_factory: sessionmaker[Session]
) -> None:
    with session_factory() as db:
        provider = db.scalar(select(IdentityProvider))
        assert provider is not None
        provider.trust_email = True
        db.commit()
    idp.claims = {"email": "aarav@dim.edu", "email_verified": None}
    _, response = _sign_in(idp)
    assert _sso_code(response) is None


def test_callback_in_another_browser_is_refused(idp: FakeProvider) -> None:
    """Someone can't send their own callback link to another person and sign
    them in to the sender's account."""
    attacker = TestClient(app)
    start = attacker.get("/api/v1/auth/oidc/dim-sso/start", follow_redirects=False)
    idp.claims = {"email": "aarav@dim.edu"}
    callback = idp.authorize(start.headers["location"])
    victim = TestClient(app)
    response = victim.get(callback, follow_redirects=False)
    assert _sso_code(response) == "expired"
    assert victim.get("/api/v1/auth/me").status_code == 401
    assert idp.token_calls == []


def test_state_is_single_use(idp: FakeProvider) -> None:
    idp.claims = {"email": "aarav@dim.edu"}
    client = TestClient(app)
    start = client.get("/api/v1/auth/oidc/dim-sso/start", follow_redirects=False)
    callback = idp.authorize(start.headers["location"], code="c1")
    first = client.get(callback, follow_redirects=False)
    assert _sso_code(first) is None
    client.cookies.set(oidc.BROWSER_COOKIE, "anything", path=oidc.COOKIE_PATH)
    again = client.get(callback, follow_redirects=False)
    assert _sso_code(again) == "expired"


def test_provider_error_and_missing_code(idp: FakeProvider) -> None:
    client = TestClient(app)
    start = client.get("/api/v1/auth/oidc/dim-sso/start", follow_redirects=False)
    state = parse_qs(urlsplit(start.headers["location"]).query)["state"][0]
    response = client.get(
        "/api/v1/auth/oidc/callback",
        params={"state": state, "error": "access_denied"},
        follow_redirects=False,
    )
    assert _sso_code(response) == "cancelled"
    assert idp.token_calls == []


def test_missing_secret_and_disabled_provider(
    idp: FakeProvider,
    monkeypatch: pytest.MonkeyPatch,
    session_factory: sessionmaker[Session],
) -> None:
    monkeypatch.delenv(SECRET_ENV)
    idp.claims = {"email": "aarav@dim.edu"}
    _, response = _sign_in(idp)
    assert _sso_code(response) == "provider_misconfigured"

    with session_factory() as db:
        set_enabled(db, "dim-sso", False)
        db.commit()
    client = TestClient(app)
    start = client.get("/api/v1/auth/oidc/dim-sso/start", follow_redirects=False)
    assert _sso_code(start) == "unknown_provider"
    found = client.post("/api/v1/auth/oidc/discover", json={"email": "a@dim.edu"})
    assert found.json() == {"available": False}


def test_plain_http_provider_is_refused(
    idp: FakeProvider, monkeypatch: pytest.MonkeyPatch
) -> None:
    def http_discovery(url: str) -> dict[str, Any]:
        return {
            "issuer": ISSUER,
            "authorization_endpoint": "http://idp.dim.example/authorize",
            "token_endpoint": ISSUER + "/token",
            "jwks_uri": ISSUER + "/jwks",
        }

    monkeypatch.setattr(oidc, "http_get_json", http_discovery)
    client = TestClient(app)
    start = client.get("/api/v1/auth/oidc/dim-sso/start", follow_redirects=False)
    assert _sso_code(start) == "provider_unavailable"


def test_setup_link_issued_before_sso_stops_working(
    login, idp: FakeProvider, session_factory: sessionmaker[Session]
) -> None:  # type: ignore[no-untyped-def]
    admin = login("admin@dim.edu")
    csv = "email,name,role,courses\nisha@dim.edu,Isha Kapoor,student,SM-401\n"
    links = admin.post("/api/v1/admin/roster/import", json={"csv": csv}).json()
    token = links["setup_links"][0]["link"].rsplit("/", 1)[-1]
    _sign_in(idp)
    response = TestClient(app).post(
        "/api/v1/auth/setup-password",
        json={"token": token, "password": "a long password"},
    )
    assert response.status_code == 410


def test_operator_command_checks_its_input(
    session_factory: sessionmaker[Session],
) -> None:
    base = {
        "institution_slug": "dim",
        "slug": "dim-google",
        "name": "DIM Google",
        "issuer": "https://accounts.google.com",
        "client_id": "123.apps.googleusercontent.com",
        "secret_env": "OIDC_DIM_GOOGLE_SECRET",
        "domains": ["dim.edu"],
    }
    with session_factory() as db:
        bad: list[dict[str, Any]] = [
            {"institution_slug": "nope"},
            {"slug": "Has Spaces"},
            {"issuer": "http://accounts.google.com"},
            {"issuer": "https://accounts.google.com/?x=1"},
            {"secret_env": "the-actual-secret-value"},
            {"client_id": " "},
        ]
        for change in bad:
            with pytest.raises(ConfigError):
                add_provider(db, **(base | change))
        add_provider(db, **base)
        db.commit()
        with pytest.raises(ConfigError, match="already belongs"):
            add_provider(
                db,
                **base
                | {
                    "slug": "nbs-google",
                    "institution_slug": "nbs",
                    "domains": ["dim.edu"],
                },
            )
        institution = db.scalar(select(Institution).where(Institution.slug == "dim"))
        provider = db.scalar(select(IdentityProvider))
        assert provider is not None and institution is not None
        assert provider.institution_id == institution.id
        assert db.scalar(
            select(AuditLog).where(AuditLog.action == "sso.provider_added")
        )
    with pytest.raises(ConfigError):
        parse_domains("dim.edu, not a domain")
    assert parse_domains("DIM.edu, dim.edu,b.ac.in") == ["b.ac.in", "dim.edu"]


def test_sso_does_not_cross_institutions(
    idp: FakeProvider, session_factory: sessionmaker[Session]
) -> None:
    """A person with memberships at two institutions gets a session only at
    the provider's institution."""
    with session_factory() as db:
        nbs = db.scalar(select(Institution).where(Institution.slug == "nbs"))
        aarav = db.scalar(select(User).where(User.email == "aarav@dim.edu"))
        assert nbs is not None and aarav is not None
        db.add(Membership(institution_id=nbs.id, user_id=aarav.id, role_code="student"))
        db.commit()
    idp.claims = {"email": "aarav@dim.edu"}
    client, response = _sign_in(idp)
    assert _sso_code(response) is None
    assert client.get("/api/v1/auth/me").json()["institution"]["slug"] == "dim"


def test_roster_note_treats_sso_account_as_set_up(
    login, idp: FakeProvider, session_factory: sessionmaker[Session]
) -> None:  # type: ignore[no-untyped-def]
    admin = login("admin@dim.edu")
    _rostered(session_factory, admin)
    _sign_in(idp)
    csv = "email,name,role,courses\nisha@dim.edu,Isha Kapoor,student,SM-401\n"
    row = admin.post("/api/v1/admin/roster/preview", json={"csv": csv}).json()["rows"][
        0
    ]
    assert "Account not set up yet." not in row["notes"]


def test_starting_clears_old_attempts(
    idp: FakeProvider, session_factory: sessionmaker[Session]
) -> None:
    client = TestClient(app)
    client.get("/api/v1/auth/oidc/dim-sso/start", follow_redirects=False)
    with session_factory() as db:
        row = db.scalar(select(OidcLoginState))
        assert row is not None
        row.expires_at = oidc.now() - timedelta(hours=1)
        db.commit()
    client.get("/api/v1/auth/oidc/dim-sso/start", follow_redirects=False)
    with session_factory() as db:
        assert len(db.scalars(select(OidcLoginState)).all()) == 1
