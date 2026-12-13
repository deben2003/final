"""Webhook request and response schemas."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from app.models.event import WebhookEvent


class WebhookPayload(BaseModel):
    event_id: str = Field(min_length=1, max_length=120)
    type: str = Field(min_length=1, max_length=60)
    message_id: uuid.UUID | None = None
    occurred_at: datetime | None = None
    data: dict[str, Any] = Field(default_factory=dict)


class WebhookReceipt(BaseModel):
    received: bool
    event_id: str
    duplicate: bool


class WebhookEventRead(BaseModel):
    id: uuid.UUID
    provider: str
    event_id: str
    event_type: str
    message_id: uuid.UUID | None
    outcome: str | None
    rank: int | None
    received_at: datetime
    processed_at: datetime | None

    @classmethod
    def from_model(cls, row: WebhookEvent) -> WebhookEventRead:
        return cls(
            id=row.id,
            provider=row.provider,
            event_id=row.event_id,
            event_type=row.event_type,
            message_id=row.message_id,
            outcome=row.outcome,
            rank=row.rank,
            received_at=row.received_at,
            processed_at=row.processed_at,
        )


class WebhookProcessResult(BaseModel):
    applied: int
    ignored: int
    unknown: int
    unsubscribed: int
