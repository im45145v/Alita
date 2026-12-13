"""Time-based one-time passwords (RFC 6238 over RFC 4226), standard library
only.

Alita uses the settings every authenticator app understands: SHA-1, six
digits and a 30 second step. Verification accepts one step either side of
the server clock (phones drift) and refuses a step at or before the last one
used, so a code that has been accepted once can't be replayed, even within
its own 30 seconds.
"""

from __future__ import annotations

import base64
import hmac
import secrets
import struct
import time
from urllib.parse import quote, urlencode

STEP_SECONDS = 30
DIGITS = 6
DRIFT_STEPS = 1
SECRET_BYTES = 20  # 160 bits, the size RFC 4226 recommends for SHA-1
ISSUER = "Alita"


def new_secret() -> str:
    """A random secret as unpadded base32, ready to type into an app."""
    return base64.b32encode(secrets.token_bytes(SECRET_BYTES)).decode().rstrip("=")


def secret_bytes(secret: str) -> bytes:
    cleaned = secret.replace(" ", "").upper()
    return base64.b32decode(cleaned + "=" * (-len(cleaned) % 8))


def hotp(key: bytes, counter: int, digits: int = DIGITS, digest: str = "sha1") -> str:
    """RFC 4226 section 5.3: HMAC, dynamic truncation, modulo 10^digits."""
    mac = hmac.new(key, struct.pack(">Q", counter), digest).digest()
    offset = mac[-1] & 0x0F
    (number,) = struct.unpack(">I", mac[offset : offset + 4])
    return str((number & 0x7FFFFFFF) % 10**digits).zfill(digits)


def step_at(when: float) -> int:
    return int(when // STEP_SECONDS)


def code_at(secret: str, step: int) -> str:
    return hotp(secret_bytes(secret), step)


def normalise(code: str) -> str:
    return "".join(ch for ch in code if not ch.isspace())


def matching_step(
    secret: str,
    code: str,
    last_used_step: int | None,
    when: float | None = None,
) -> int | None:
    """The time step this code belongs to, or None if it is wrong, outside
    the drift window, or not newer than ``last_used_step``. Every candidate
    is compared in constant time."""
    code = normalise(code)
    if len(code) != DIGITS or not code.isdigit():
        return None
    now = step_at(time.time() if when is None else when)
    key = secret_bytes(secret)
    found: int | None = None
    for step in range(now - DRIFT_STEPS, now + DRIFT_STEPS + 1):
        if hmac.compare_digest(hotp(key, step), code) and found is None:
            found = step
    if found is None or (last_used_step is not None and found <= last_used_step):
        return None
    return found


def provisioning_uri(secret: str, account: str, issuer: str = ISSUER) -> str:
    """The otpauth:// address authenticator apps read from a QR code."""
    label = quote(f"{issuer}:{account}", safe="@:")
    query = urlencode(
        {
            "secret": secret,
            "issuer": issuer,
            "algorithm": "SHA1",
            "digits": DIGITS,
            "period": STEP_SECONDS,
        }
    )
    return f"otpauth://totp/{label}?{query}"
