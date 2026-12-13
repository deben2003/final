
"""Simple campaign model for the Marketing Operations POC."""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum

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
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class CampaignStatus(StrEnum):
    DRAFT = "draft"
    SCHEDULED = "scheduled"
    RUNNING = "running"
    PAUSED = "paused"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    FAILED = "failed"


class Campaign(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "campaigns"

    name: Mapped[str] = mapped_column(
        String(120),
        nullable=False,
        unique=True,
    )

    description: Mapped[str | None] = mapped_column(Text)

    channel: Mapped[str] = mapped_column(
        String(10),
        nullable=False,
        default="email",
    )

    status: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default=CampaignStatus.DRAFT.value,
    )

    segment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("segments.id", ondelete="RESTRICT"),
        nullable=False,
    )

    template_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("templates.id", ondelete="RESTRICT"),
        nullable=False,
    )

    scheduled_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    launched_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    segment = relationship("Segment")
    template = relationship("Template")

    __table_args__ = (
        CheckConstraint(
            "channel IN ('email', 'sms', 'push')",
            name="channel_valid",
        ),
        CheckConstraint(
            "status IN ('draft', 'scheduled', 'running', 'paused', "
            "'completed', 'cancelled', 'failed')",
            name="status_valid",
        ),
        Index("ix_campaigns_status", "status"),
    )


class CampaignVariant(Base):
    """A weighted arm of an A/B split, optionally bound to a template version."""

    __tablename__ = "campaign_variants"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)

    campaign_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("campaigns.id", ondelete="CASCADE"),
        nullable=False,
    )

    name: Mapped[str] = mapped_column(String(40), nullable=False)

    weight: Mapped[int] = mapped_column(Integer, nullable=False)

    template_version_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("template_versions.id", ondelete="SET NULL"),
        nullable=True,
    )

    __table_args__ = (
        UniqueConstraint("campaign_id", "name", name="uq_campaign_variants_campaign_id_name"),
        CheckConstraint("weight > 0 AND weight <= 100", name="weight_valid"),
        Index("ix_campaign_variants_campaign", "campaign_id"),
    )


__all__ = ["Campaign", "CampaignStatus", "CampaignVariant"]
