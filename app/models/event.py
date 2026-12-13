"""The domain event outbox and the webhook inbox."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, UUIDPrimaryKeyMixin

# Event names are dotted: subject.action. New names are cheap, so the outbox
# stores the string and readers switch on it.
CUSTOMER_SIGNED_UP = "customer.signed_up"
MESSAGE_DELIVERED = "message.delivered"
MESSAGE_OPENED = "message.opened"
MESSAGE_CLICKED = "message.clicked"
MESSAGE_BOUNCED = "message.bounced"
UNSUBSCRIBED = "unsubscribed"
SEQUENCE_STEP_DUE = "sequence.step_due"

PENDING = "pending"
DISPATCHED = "dispatched"
FAILED = "failed"
EVENT_STATUSES = (PENDING, DISPATCHED, FAILED)


def _now() -> datetime:
    return datetime.now(UTC)


class DomainEvent(UUIDPrimaryKeyMixin, Base):
    """One row per thing that happened. Written in the writer's transaction."""

    __tablename__ = "domain_events"

    kind: Mapped[str] = mapped_column(String(64), nullable=False)
    aggregate_type: Mapped[str] = mapped_column(String(40), nullable=False)
    aggregate_id: Mapped[uuid.UUID] = mapped_column(nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default=PENDING)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    available_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_now, server_default=func.now()
    )
    dispatched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_now, server_default=func.now()
    )

    __table_args__ = (
        CheckConstraint("status IN ('pending', 'dispatched', 'failed')", name="status_valid"),
        Index("ix_domain_events_pending", "status", "available_at"),
        Index("ix_domain_events_aggregate", "aggregate_type", "aggregate_id"),
        Index("ix_domain_events_created_at", "created_at"),
    )


class WebhookEvent(UUIDPrimaryKeyMixin, Base):
    """Raw provider callback. `event_id` makes a replay harmless."""

    __tablename__ = "webhook_events"

    provider: Mapped[str] = mapped_column(String(40), nullable=False)
    event_id: Mapped[str] = mapped_column(String(120), nullable=False)
    event_type: Mapped[str] = mapped_column(String(60), nullable=False)
    # No foreign key: a provider can name a message we no longer hold, and the
    # callback must still be stored and answered with 202.
    message_id: Mapped[uuid.UUID | None] = mapped_column()
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    outcome: Mapped[str | None] = mapped_column(String(32))
    rank: Mapped[int | None] = mapped_column(Integer)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_now, server_default=func.now()
    )
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        UniqueConstraint("event_id", name="uq_webhook_events_event_id"),
        Index("ix_webhook_events_pending", "processed_at"),
        Index("ix_webhook_events_message", "message_id"),
    )


__all__ = [
    "CUSTOMER_SIGNED_UP",
    "DISPATCHED",
    "DomainEvent",
    "EVENT_STATUSES",
    "FAILED",
    "MESSAGE_BOUNCED",
    "MESSAGE_CLICKED",
    "MESSAGE_DELIVERED",
    "MESSAGE_OPENED",
    "PENDING",
    "SEQUENCE_STEP_DUE",
    "UNSUBSCRIBED",
    "WebhookEvent",
]
