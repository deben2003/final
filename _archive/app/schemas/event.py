"""Domain event read schemas."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel

from app.models.event import DomainEvent


class DomainEventRead(BaseModel):
    id: uuid.UUID
    kind: str
    aggregate_type: str
    aggregate_id: uuid.UUID
    payload: dict[str, Any]
    status: str
    attempts: int
    available_at: datetime
    dispatched_at: datetime | None
    last_error: str | None
    created_at: datetime

    @classmethod
    def from_model(cls, event: DomainEvent) -> DomainEventRead:
        return cls(
            id=event.id,
            kind=event.kind,
            aggregate_type=event.aggregate_type,
            aggregate_id=event.aggregate_id,
            payload=event.payload,
            status=event.status,
            attempts=event.attempts,
            available_at=event.available_at,
            dispatched_at=event.dispatched_at,
            last_error=event.last_error,
            created_at=event.created_at,
        )


class DomainEventList(BaseModel):
    items: list[DomainEventRead]
    counts: dict[str, int]


class DrainResult(BaseModel):
    drained: int
