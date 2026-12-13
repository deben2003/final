"""Sequences and their enrollments. State lives in rows, not in a coroutine."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

ACTIVE = "active"
COMPLETED = "completed"
STOPPED = "stopped"
ENROLLMENT_STATUSES = (ACTIVE, COMPLETED, STOPPED)


def _now() -> datetime:
    return datetime.now(UTC)


class Sequence(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "sequences"

    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID | None] = mapped_column()

    steps: Mapped[list[SequenceStep]] = relationship(
        back_populates="sequence",
        cascade="all, delete-orphan",
        lazy="selectin",
        order_by="SequenceStep.position",
    )

    __table_args__ = (UniqueConstraint("name", name="uq_sequences_name"),)


class SequenceStep(Base):
    """One touch, `delay_days` after the previous step or the enrollment."""

    __tablename__ = "sequence_steps"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    sequence_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("sequences.id", ondelete="CASCADE"), nullable=False
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    channel: Mapped[str] = mapped_column(String(10), nullable=False)
    delay_days: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    template_version_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("template_versions.id", ondelete="SET NULL")
    )

    sequence: Mapped[Sequence] = relationship(back_populates="steps")

    __table_args__ = (
        UniqueConstraint("sequence_id", "position", name="uq_sequence_steps_sequence_id_position"),
        CheckConstraint("channel IN ('email', 'sms', 'push')", name="channel_valid"),
        CheckConstraint("delay_days >= 0 AND delay_days <= 365", name="delay_valid"),
    )


class SequenceEnrollment(UUIDPrimaryKeyMixin, Base):
    """The persisted cursor: which step is next and when it is due."""

    __tablename__ = "sequence_enrollments"

    sequence_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("sequences.id", ondelete="CASCADE"), nullable=False
    )
    customer_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("customers.id", ondelete="CASCADE"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False, default=ACTIVE)
    current_step: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    enrolled_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_now, server_default=func.now()
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    stopped_reason: Mapped[str | None] = mapped_column(String(200))

    __table_args__ = (
        UniqueConstraint(
            "sequence_id", "customer_id", name="uq_sequence_enrollments_sequence_id_customer_id"
        ),
        CheckConstraint("status IN ('active', 'completed', 'stopped')", name="status_valid"),
        Index("ix_sequence_enrollments_due", "status", "next_run_at"),
        Index("ix_sequence_enrollments_customer", "customer_id"),
    )


__all__ = [
    "ACTIVE",
    "COMPLETED",
    "ENROLLMENT_STATUSES",
    "STOPPED",
    "Sequence",
    "SequenceEnrollment",
    "SequenceStep",
]
