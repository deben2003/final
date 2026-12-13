
"""Simple message request and response schemas for the POC."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel

from app.models.message import Message


class MessageRead(BaseModel):
    id: uuid.UUID
    campaign_id: uuid.UUID
    customer_id: uuid.UUID
    channel: str
    recipient_address: str
    subject: str | None
    body: str
    status: str
    sent_at: datetime | None
    error_message: str | None
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_model(cls, message: Message) -> MessageRead:
        return cls(
            id=message.id,
            campaign_id=message.campaign_id,
            customer_id=message.customer_id,
            channel=message.channel,
            recipient_address=message.recipient_address,
            subject=message.subject,
            body=message.body,
            status=message.status,
            sent_at=message.sent_at,
            error_message=message.error_message,
            created_at=message.created_at,
            updated_at=message.updated_at,
        )


class MessageList(BaseModel):
    items: list[MessageRead]
    total: int
    limit: int
    offset: int
    counts: dict[str, int]


class MessageSummary(BaseModel):
    total: int
    queued: int
    sent: int
    failed: int
    skipped: int
