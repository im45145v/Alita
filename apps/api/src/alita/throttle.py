"""Login throttling stored in the database.

Rules (all over a sliding 15-minute window, ignoring rows an admin cleared):

* same email + same client address: 8 failures -> that pair waits.
* same client address, any emails (password spraying): 100 failures -> that
  address waits, except for accounts it has signed in to before.
* same email, any addresses (distributed guessing): 20 failures -> new
  addresses wait, but addresses that signed in to this account successfully
  in the last 30 days still can. A known email therefore can't be locked out
  of its owner's usual network by an attacker elsewhere.

Every block expires on its own after the window. An institution admin can
clear an account's failures at once (POST /api/v1/admin/members/{id}/unlock-login).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from alita.models import LoginAttempt

WINDOW = timedelta(minutes=15)
KNOWN_FOR = timedelta(days=30)
PAIR_LIMIT = 8
CLIENT_LIMIT = 100
ACCOUNT_LIMIT = 20


def now() -> datetime:
    return datetime.now(UTC)


def _failures(db: Session, *conds: object) -> int:
    return int(
        db.scalar(
            select(func.count())
            .select_from(LoginAttempt)
            .where(
                LoginAttempt.succeeded.is_(False),
                LoginAttempt.cleared_at.is_(None),
                LoginAttempt.created_at >= now() - WINDOW,
                *conds,  # type: ignore[arg-type]
            )
        )
        or 0
    )


def pair_failures(db: Session, email: str, client: str) -> int:
    return _failures(db, LoginAttempt.email == email, LoginAttempt.client == client)


def recent_failures(db: Session, emails: list[str]) -> dict[str, int]:
    if not emails:
        return {}
    rows = db.execute(
        select(LoginAttempt.email, func.count())
        .where(
            LoginAttempt.email.in_(emails),
            LoginAttempt.succeeded.is_(False),
            LoginAttempt.cleared_at.is_(None),
            LoginAttempt.created_at >= now() - WINDOW,
        )
        .group_by(LoginAttempt.email)
    ).all()
    return {e: int(n) for e, n in rows}


def known_client(db: Session, email: str, client: str) -> bool:
    return (
        db.scalar(
            select(LoginAttempt.id)
            .where(
                LoginAttempt.email == email,
                LoginAttempt.client == client,
                LoginAttempt.succeeded.is_(True),
                LoginAttempt.created_at >= now() - KNOWN_FOR,
            )
            .limit(1)
        )
        is not None
    )


def blocked(db: Session, email: str, client: str) -> str | None:
    """Return which rule blocks this attempt, or None."""
    if _failures(db, LoginAttempt.email == email, LoginAttempt.client == client) >= (
        PAIR_LIMIT
    ):
        return "pair"
    if known_client(db, email, client):
        return None
    if _failures(db, LoginAttempt.client == client) >= CLIENT_LIMIT:
        return "client"
    if _failures(db, LoginAttempt.email == email) >= ACCOUNT_LIMIT:
        return "account"
    return None


def record(db: Session, email: str, client: str, succeeded: bool) -> None:
    db.add(
        LoginAttempt(
            email=email, client=client[:64], succeeded=succeeded, created_at=now()
        )
    )
    if succeeded:
        # The owner got in from here: forget this pair's earlier typos.
        db.execute(
            update(LoginAttempt)
            .where(
                LoginAttempt.email == email,
                LoginAttempt.client == client,
                LoginAttempt.succeeded.is_(False),
                LoginAttempt.cleared_at.is_(None),
            )
            .values(cleared_at=now())
        )
    # Throttle rows are only useful for KNOWN_FOR; drop older ones.
    db.execute(delete(LoginAttempt).where(LoginAttempt.created_at < now() - KNOWN_FOR))


def clear(db: Session, email: str) -> int:
    result = db.execute(
        update(LoginAttempt)
        .where(
            LoginAttempt.email == email,
            LoginAttempt.succeeded.is_(False),
            LoginAttempt.cleared_at.is_(None),
        )
        .values(cleared_at=now())
    )
    return int(result.rowcount or 0)  # type: ignore[attr-defined]
