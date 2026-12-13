"""Generated reports: a row per job, with the file path when it is done."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

QUEUED = "queued"
RUNNING = "running"
COMPLETED = "completed"
FAILED = "failed"

CAMPAIGN_SUMMARY = "campaign_summary"


class Report(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "reports"

    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    campaign_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("campaigns.id", ondelete="CASCADE")
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False, default=QUEUED)
    file_path: Mapped[str | None] = mapped_column(String(500))
    row_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_message: Mapped[str | None] = mapped_column(Text)
    requested_by: Mapped[uuid.UUID | None] = mapped_column()
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint(
            "status IN ('queued', 'running', 'completed', 'failed')", name="status_valid"
        ),
        CheckConstraint("kind IN ('campaign_summary')", name="kind_valid"),
        Index("ix_reports_campaign", "campaign_id"),
        Index("ix_reports_status", "status"),
    )


__all__ = [
    "CAMPAIGN_SUMMARY",
    "COMPLETED",
    "FAILED",
    "QUEUED",
    "RUNNING",
    "Report",
]
