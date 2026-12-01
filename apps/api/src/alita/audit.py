import uuid
from typing import Any

from sqlalchemy.orm import Session

from alita.models import AuditLog

_REDACT = {"password", "token", "content", "answer", "text"}


def record(
    db: Session,
    *,
    institution_id: uuid.UUID | None,
    actor_id: uuid.UUID | None,
    action: str,
    target_type: str | None = None,
    target_id: uuid.UUID | str | None = None,
    outcome: str = "success",
    request_id: str | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    """Append an audit event. Free-text and secret fields are never stored."""
    safe = {k: v for k, v in (details or {}).items() if k not in _REDACT}
    db.add(
        AuditLog(
            institution_id=institution_id,
            actor_id=actor_id,
            action=action,
            target_type=target_type,
            target_id=str(target_id) if target_id else None,
            outcome=outcome,
            request_id=request_id,
            details=safe,
        )
    )
