
"""Simple message model for the Marketing Operations POC."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


QUEUED = "queued"
SENDING = "sending"
SENT = "sent"
BOUNCED = "bounced"
FAILED = "failed"
DEAD = "dead"
CANCELLED = "cancelled"
SKIPPED = "skipped"

MESSAGE_STATUSES = (
    QUEUED,
    SENDING,
    SENT,
    BOUNCED,
    FAILED,
    DEAD,
    CANCELLED,
    SKIPPED,
)

# Delivery ladder. A webhook only advances a message, never regresses it.
# `bounced` and `unsubscribed` sit above the positive states so they are terminal.
DELIVERY_RANKS = {
    "queued": 0,
    "sent": 1,
    "delivered": 2,
    "opened": 3,
    "clicked": 4,
    "bounced": 90,
    "unsubscribed": 91,
}


class Message(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One message per customer in a campaign."""

    __tablename__ = "messages"

    campaign_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("campaigns.id", ondelete="CASCADE"),
        nullable=False,
    )

    customer_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("customers.id", ondelete="CASCADE"),
        nullable=False,
    )

    variant_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("campaign_variants.id", ondelete="SET NULL"),
        nullable=True,
    )

    channel: Mapped[str] = mapped_column(
        String(10),
        nullable=False,
        default="email",
    )

    recipient_address: Mapped[str] = mapped_column(
        String(320),
        nullable=False,
    )

    subject: Mapped[str | None] = mapped_column(
        String(200),
        nullable=True,
    )

    body: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )

    status: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default=QUEUED,
    )

    attempt_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
    )

    max_attempts: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=5,
    )

    next_attempt_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    locked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    worker_id: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
    )

    provider: Mapped[str | None] = mapped_column(
        String(40),
        nullable=True,
    )

    provider_message_id: Mapped[str | None] = mapped_column(
        String(100),
        nullable=True,
    )

    sent_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    error_message: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    last_error: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    delivery_status: Mapped[str | None] = mapped_column(
        String(16),
        nullable=True,
    )

    delivery_rank: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )

    delivered_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    opened_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    clicked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    __table_args__ = (
        UniqueConstraint(
            "campaign_id",
            "customer_id",
            name="uq_messages_campaign_customer",
        ),
        CheckConstraint(
            "channel IN ('email', 'sms', 'push')",
            name="channel_valid",
        ),
        CheckConstraint(
            "status IN ('queued', 'sending', 'sent', 'bounced', 'failed', "
            "'dead', 'cancelled', 'skipped')",
            name="status_valid",
        ),
        CheckConstraint(
            "delivery_status IS NULL OR delivery_status IN "
            "('queued', 'sent', 'delivered', 'opened', 'clicked', "
            "'bounced', 'unsubscribed')",
            name="delivery_status_valid",
        ),
        Index(
            "ix_messages_campaign_status",
            "campaign_id",
            "status",
        ),
    )


__all__ = [
    "BOUNCED",
    "CANCELLED",
    "DEAD",
    "DELIVERY_RANKS",
    "FAILED",
    "MESSAGE_STATUSES",
    "QUEUED",
    "SENDING",
    "SENT",
    "SKIPPED",
    "Message",
]
