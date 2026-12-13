"""Sign in with an institution's OpenID Connect provider.

Authorization Code flow with PKCE (S256), a nonce and a state value bound to
the browser that started the sign-in. Alita is a confidential client and
swaps the code for tokens directly with the provider's token endpoint over
verified HTTPS. The ID token's RSA signature (RS256/384/512) is checked
against the provider's published keys (JWKS), then its issuer, audience,
expiry and nonce. Stdlib only, so no new dependency: RSA signature checking
needs only the public key and modular exponentiation.

Sign-in never creates accounts. It links to a person who is already on the
institution's roster (by import or by hand) and whose verified email is in
one of the provider's domains. After the first sign-in the link is by the
provider's stable subject, so a later email change at the provider does not
move the account.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from alita import rls
from alita.config import settings
from alita.models import (
    AccountSetupToken,
    ExternalIdentity,
    IdentityProvider,
    Membership,
    OidcLoginState,
    User,
)
from alita.security import hash_token

STATE_TTL = timedelta(minutes=10)
CLOCK_SKEW = 120  # seconds
HTTP_TIMEOUT = 10  # seconds
MAX_RESPONSE_BYTES = 512 * 1024
DISCOVERY_TTL = 3600  # seconds
BROWSER_COOKIE = "alita_oidc"
COOKIE_PATH = "/api/v1/auth/oidc"


class SignInError(Exception):
    """A sign-in that can't go ahead. ``code`` is shown to the person (the
    web app turns it into a sentence); ``detail`` goes to the audit log."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(code)
        self.code = code
        self.detail = detail or code


# ---------------------------------------------------------------------------
# HTTP (the two functions tests replace)


def _check_url(url: str) -> None:
    scheme = urllib.parse.urlsplit(url).scheme
    if scheme == "https":
        return
    if scheme == "http" and settings.oidc_allow_http and not settings.is_production:
        return
    raise SignInError("provider_unavailable", f"refused non-HTTPS URL {url}")


def _read(request: urllib.request.Request) -> dict[str, Any]:
    _check_url(request.full_url)
    try:
        with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT) as response:  # noqa: S310
            body = response.read(MAX_RESPONSE_BYTES + 1)
    except urllib.error.HTTPError as exc:
        raise SignInError(
            "provider_rejected", f"HTTP {exc.code} from {request.full_url}"
        ) from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise SignInError("provider_unavailable", str(exc)) from exc
    if len(body) > MAX_RESPONSE_BYTES:
        raise SignInError("provider_unavailable", "response too large")
    try:
        data = json.loads(body)
    except ValueError as exc:
        raise SignInError("provider_unavailable", "response is not JSON") from exc
    if not isinstance(data, dict):
        raise SignInError("provider_unavailable", "response is not an object")
    return data


def http_get_json(url: str) -> dict[str, Any]:
    return _read(urllib.request.Request(url, headers={"Accept": "application/json"}))


def http_post_form(url: str, form: dict[str, str]) -> dict[str, Any]:
    return _read(
        urllib.request.Request(
            url,
            data=urllib.parse.urlencode(form).encode(),
            headers={
                "Accept": "application/json",
                "Content-Type": "application/x-www-form-urlencoded",
            },
            method="POST",
        )
    )


# ---------------------------------------------------------------------------
# Provider metadata


@dataclass(frozen=True)
class Endpoints:
    authorization: str
    token: str
    jwks: str


_discovery_cache: dict[str, tuple[float, Endpoints]] = {}


def endpoints(issuer: str) -> Endpoints:
    cached = _discovery_cache.get(issuer)
    if cached and cached[0] > time.monotonic():
        return cached[1]
    doc = http_get_json(issuer.rstrip("/") + "/.well-known/openid-configuration")
    if doc.get("issuer") != issuer:
        raise SignInError(
            "provider_misconfigured",
            f"discovery issuer {doc.get('issuer')!r} is not {issuer!r}",
        )
    authorization = doc.get("authorization_endpoint")
    token = doc.get("token_endpoint")
    jwks = doc.get("jwks_uri")
    if not all(isinstance(u, str) for u in (authorization, token, jwks)):
        raise SignInError("provider_misconfigured", "discovery lacks endpoints")
    assert isinstance(authorization, str)
    assert isinstance(token, str)
    assert isinstance(jwks, str)
    for url in (authorization, token, jwks):
        _check_url(url)
    result = Endpoints(authorization=authorization, token=token, jwks=jwks)
    _discovery_cache[issuer] = (time.monotonic() + DISCOVERY_TTL, result)
    return result


def client_secret(provider: IdentityProvider) -> str:
    secret = os.getenv(provider.client_secret_env, "")
    if not secret:
        raise SignInError(
            "provider_misconfigured",
            f"environment variable {provider.client_secret_env} is not set",
        )
    return secret


def email_domain(email: str) -> str:
    return email.rsplit("@", 1)[-1].strip().lower() if "@" in email else ""


def provider_for_email(db: Session, email: str) -> IdentityProvider | None:
    domain = email_domain(email)
    if not domain:
        return None
    for provider in db.scalars(
        select(IdentityProvider)
        .where(IdentityProvider.enabled.is_(True))
        .order_by(IdentityProvider.created_at)
    ):
        if domain in provider.email_domains:
            return provider
    return None


def linked_users(db: Session, user_ids: list[uuid.UUID]) -> set[uuid.UUID]:
    """Which of these users have signed in with any institution provider."""
    if not user_ids:
        return set()
    return set(
        db.scalars(
            select(ExternalIdentity.user_id).where(
                ExternalIdentity.user_id.in_(user_ids)
            )
        )
    )


# ---------------------------------------------------------------------------
# Start


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def now() -> datetime:
    return datetime.now(UTC)


def start(
    db: Session, provider: IdentityProvider, login_hint: str | None
) -> tuple[str, str]:
    """Record a new attempt. Returns the provider URL to send the browser to
    and the secret for the browser-binding cookie."""
    # The attempt belongs to the provider's institution (row-level security).
    # Bound first so a failure below can still be audited there.
    rls.bind(db, institution_id=provider.institution_id)
    found = endpoints(provider.issuer)
    # Anyone can start a sign-in, so old attempts are cleared as we go
    # (under row-level security, this institution's old attempts).
    db.execute(
        delete(OidcLoginState).where(OidcLoginState.expires_at < now() - STATE_TTL)
    )
    state = secrets.token_urlsafe(32)
    browser = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)
    when = now()
    db.add(
        OidcLoginState(
            institution_id=provider.institution_id,
            provider_id=provider.id,
            state_hash=hash_token(state),
            browser_hash=hash_token(browser),
            nonce=nonce,
            code_verifier=verifier,
            created_at=when,
            expires_at=when + STATE_TTL,
        )
    )
    params = {
        "response_type": "code",
        "client_id": provider.client_id,
        "redirect_uri": settings.oidc_redirect_uri,
        "scope": "openid email profile",
        "state": state,
        "nonce": nonce,
        "code_challenge": _b64url(hashlib.sha256(verifier.encode()).digest()),
        "code_challenge_method": "S256",
    }
    if login_hint and email_domain(login_hint) in provider.email_domains:
        params["login_hint"] = login_hint
    separator = "&" if urllib.parse.urlsplit(found.authorization).query else "?"
    return found.authorization + separator + urllib.parse.urlencode(params), browser


# ---------------------------------------------------------------------------
# ID token signature (RSASSA-PKCS1-v1_5, RFC 8017 section 8.2.2)

# DER prefix of DigestInfo for each hash (RFC 8017 section 9.2, note 1).
_DIGEST_INFO = {
    "RS256": ("sha256", bytes.fromhex("3031300d060960864801650304020105000420")),
    "RS384": ("sha384", bytes.fromhex("3041300d060960864801650304020205000430")),
    "RS512": ("sha512", bytes.fromhex("3051300d060960864801650304020305000440")),
}
MIN_RSA_BITS = 2048

_jwks_cache: dict[str, tuple[float, dict[str, tuple[int, int]]]] = {}


def _b64url_decode(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def _int(value: object) -> int:
    if not isinstance(value, str):
        raise ValueError("not a base64url string")
    return int.from_bytes(_b64url_decode(value), "big")


def signing_keys(issuer: str, refresh: bool = False) -> dict[str, tuple[int, int]]:
    """The provider's RSA signing keys as {kid: (n, e)}."""
    cached = _jwks_cache.get(issuer)
    if cached and cached[0] > time.monotonic() and not refresh:
        return cached[1]
    doc = http_get_json(endpoints(issuer).jwks)
    keys: dict[str, tuple[int, int]] = {}
    for key in doc.get("keys") or []:
        if not isinstance(key, dict) or key.get("kty") != "RSA":
            continue
        if key.get("use") not in (None, "sig"):
            continue
        try:
            n, e = _int(key.get("n")), _int(key.get("e"))
        except ValueError:
            continue
        if n.bit_length() < MIN_RSA_BITS or e < 3 or e % 2 == 0:
            continue
        keys[str(key.get("kid", ""))] = (n, e)
    _jwks_cache[issuer] = (time.monotonic() + DISCOVERY_TTL, keys)
    return keys


def rsa_signature_ok(
    signed: bytes, signature: bytes, alg: str, key: tuple[int, int]
) -> bool:
    if alg not in _DIGEST_INFO:
        return False
    n, e = key
    size = (n.bit_length() + 7) // 8
    if len(signature) != size:
        return False
    s = int.from_bytes(signature, "big")
    if s >= n:
        return False
    # Rebuild the whole expected encoding and compare it byte for byte,
    # rather than parsing the decrypted block (avoids padding-parsing flaws).
    name, prefix = _DIGEST_INFO[alg]
    digest_info = prefix + hashlib.new(name, signed).digest()
    padding = size - len(digest_info) - 3
    if padding < 8:
        return False
    expected = b"\x00\x01" + b"\xff" * padding + b"\x00" + digest_info
    return secrets.compare_digest(pow(s, e, n).to_bytes(size, "big"), expected)


def check_signature(id_token: str, header: dict[str, Any], issuer: str) -> None:
    alg = header.get("alg")
    if not isinstance(alg, str) or alg not in _DIGEST_INFO:
        raise SignInError("provider_rejected", f"unsupported ID token alg {alg!r}")
    head, body, sig = id_token.split(".")
    try:
        signature = _b64url_decode(sig)
    except ValueError as exc:
        raise SignInError("provider_rejected", "signature not readable") from exc
    kid = str(header.get("kid", ""))
    keys = signing_keys(issuer)
    if kid not in keys:
        # The provider may have rotated its keys since we cached them.
        keys = signing_keys(issuer, refresh=True)
    candidates = [keys[kid]] if kid in keys else ([] if kid else list(keys.values()))
    signed = f"{head}.{body}".encode()
    if not any(rsa_signature_ok(signed, signature, alg, k) for k in candidates):
        raise SignInError("provider_rejected", "ID token signature invalid")


# ---------------------------------------------------------------------------
# Callback


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def take_state(
    db: Session, state: str, browser: str | None
) -> tuple[OidcLoginState, IdentityProvider]:
    state_hash = hash_token(state)
    # Under row-level security only the attempt with this hash is visible.
    rls.bind(db, oidc_state_hash=state_hash)
    row = db.scalar(
        select(OidcLoginState).where(OidcLoginState.state_hash == state_hash)
    )
    if row is None:
        raise SignInError("expired", "unknown state")
    # From here the request acts within the attempt's institution.
    rls.bind(db, institution_id=row.institution_id)
    if row.used_at is not None or _aware(row.expires_at) <= now():
        raise SignInError("expired", "state used or expired")
    # The state must come back to the browser that started the sign-in, so a
    # link to someone else's callback can't sign a person into that account.
    if not browser or not secrets.compare_digest(hash_token(browser), row.browser_hash):
        raise SignInError("expired", "browser binding missing or different")
    row.used_at = now()
    provider = db.get(IdentityProvider, row.provider_id)
    if provider is None or not provider.enabled:
        raise SignInError("provider_misconfigured", "provider removed or disabled")
    return row, provider


def _claims(id_token: str) -> tuple[dict[str, Any], dict[str, Any]]:
    parts = id_token.split(".")
    if len(parts) != 3:
        raise SignInError("provider_rejected", "ID token is not a JWT")
    try:
        header = json.loads(_b64url_decode(parts[0]))
        claims = json.loads(_b64url_decode(parts[1]))
    except ValueError as exc:
        raise SignInError("provider_rejected", "ID token is not readable") from exc
    if not isinstance(header, dict) or not isinstance(claims, dict):
        raise SignInError("provider_rejected", "ID token is not readable")
    return header, claims


def check_id_token(
    id_token: str, provider: IdentityProvider, nonce: str
) -> dict[str, Any]:
    header, claims = _claims(id_token)
    check_signature(id_token, header, provider.issuer)
    if claims.get("iss") != provider.issuer:
        raise SignInError("provider_rejected", "issuer mismatch")
    audience = claims.get("aud")
    audiences = audience if isinstance(audience, list) else [audience]
    if provider.client_id not in audiences:
        raise SignInError("provider_rejected", "audience mismatch")
    if len(audiences) > 1 and claims.get("azp") != provider.client_id:
        raise SignInError("provider_rejected", "authorized party mismatch")
    moment = time.time()
    exp = claims.get("exp")
    iat = claims.get("iat")
    if not isinstance(exp, int | float) or exp + CLOCK_SKEW < moment:
        raise SignInError("provider_rejected", "ID token expired")
    if not isinstance(iat, int | float) or iat - CLOCK_SKEW > moment:
        raise SignInError("provider_rejected", "ID token issued in the future")
    if not isinstance(claims.get("nonce"), str) or not secrets.compare_digest(
        claims["nonce"], nonce
    ):
        raise SignInError("provider_rejected", "nonce mismatch")
    subject = claims.get("sub")
    if not isinstance(subject, str) or not subject or len(subject) > 255:
        raise SignInError("provider_rejected", "missing subject")
    return claims


def exchange(
    provider: IdentityProvider, row: OidcLoginState, code: str
) -> dict[str, Any]:
    tokens = http_post_form(
        endpoints(provider.issuer).token,
        {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": settings.oidc_redirect_uri,
            "client_id": provider.client_id,
            "client_secret": client_secret(provider),
            "code_verifier": row.code_verifier,
        },
    )
    id_token = tokens.get("id_token")
    if not isinstance(id_token, str):
        raise SignInError("provider_rejected", "token response has no ID token")
    return check_id_token(id_token, provider, row.nonce)


def resolve_user(
    db: Session, provider: IdentityProvider, claims: dict[str, Any]
) -> tuple[User, bool]:
    """Find the Alita account for these claims. Returns the user and whether
    the provider identity was linked just now."""
    subject = claims["sub"]
    email = str(claims.get("email") or "").strip().lower()
    linked = db.scalar(
        select(ExternalIdentity).where(
            ExternalIdentity.provider_id == provider.id,
            ExternalIdentity.subject == subject,
        )
    )
    new_link = False
    if linked is not None:
        user = db.get(User, linked.user_id)
    else:
        if not email or email_domain(email) not in provider.email_domains:
            raise SignInError("not_on_roster", "email missing or outside domains")
        verified = claims.get("email_verified")
        if verified not in (True, "true") and not provider.trust_email:
            raise SignInError("email_unverified", "provider did not verify email")
        user = db.scalar(select(User).where(User.email == email))
        if user is None:
            raise SignInError("not_on_roster", "no account with this email")
        # The provider vouched for this person: they may see their own
        # setup links in other institutions, to revoke them below.
        rls.bind(db, user_id=user.id)
        if db.scalar(
            select(ExternalIdentity.id).where(
                ExternalIdentity.provider_id == provider.id,
                ExternalIdentity.user_id == user.id,
            )
        ):
            # This account is already linked to a different subject at the
            # same provider. Refuse rather than silently re-linking.
            raise SignInError("already_linked", "account linked to another subject")
        linked = ExternalIdentity(
            institution_id=provider.institution_id,
            provider_id=provider.id,
            user_id=user.id,
            subject=subject,
            email=email,
        )
        db.add(linked)
        new_link = True
        # The account is now in use: unused setup links for it stop working,
        # so nobody holding one can set a password on it.
        for token in db.scalars(
            select(AccountSetupToken).where(
                AccountSetupToken.user_id == user.id,
                AccountSetupToken.used_at.is_(None),
                AccountSetupToken.revoked_at.is_(None),
            )
        ):
            token.revoked_at = now()
    if user is None or user.status != "active":
        raise SignInError("not_on_roster", "account missing or inactive")
    member = db.scalar(
        select(Membership.id).where(
            Membership.user_id == user.id,
            Membership.institution_id == provider.institution_id,
            Membership.status == "active",
        )
    )
    if member is None:
        raise SignInError("not_on_roster", "no active membership here")
    linked.last_login_at = now()
    return user, new_link
