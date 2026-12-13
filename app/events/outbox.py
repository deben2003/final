"""Writing domain events.

The outbox row joins the caller's transaction, so a rolled-back write leaves no
event and a committed write always has one. Nothing is sent from here.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.event import DomainEvent


def record_event(
    session: AsyncSession,
    *,
    kind: str,
    aggregate_type: str,
    aggregate_id: uuid.UUID,
    payload: dict[str, Any] | None = None,
) -> DomainEvent:
    """Add a pending outbox row. The caller commits."""
    event = DomainEvent(
        kind=kind,
        aggregate_type=aggregate_type,
        aggregate_id=aggregate_id,
        payload=payload or {},
    )
    session.add(event)
    return event


__all__ = ["record_event"]
