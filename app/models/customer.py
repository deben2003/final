
"""Customer, tags and communication consent models."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import (
    Base,
    SoftDeleteMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
)

CHANNELS = ("email", "sms", "push")
CONSENT_STATUSES = ("granted", "revoked")


class Customer(UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin, Base):
    __tablename__ = "customers"

    email: Mapped[str] = mapped_column(String(320), nullable=False)

    first_name: Mapped[str | None] = mapped_column(String(100))

    last_name: Mapped[str | None] = mapped_column(String(100))

    phone: Mapped[str | None] = mapped_column(String(32))

    custom_attributes: Mapped[dict] = mapped_column(
        JSONB,
        nullable=False,
        server_default=text("'{}'::jsonb"),
    )

    tags: Mapped[list[CustomerTag]] = relationship(
        back_populates="customer",
        cascade="all, delete-orphan",
        lazy="selectin",
    )

    consents: Mapped[list[CustomerConsent]] = relationship(
        back_populates="customer",
        cascade="all, delete-orphan",
        lazy="selectin",
    )

    __table_args__ = (
        Index(
            "uq_customers_live_email",
            text("lower(email)"),
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
        ),
    )

    def __repr__(self) -> str:
        return f"<Customer {self.id} {self.email}>"


class CustomerTag(Base):
    """Simple customer labels for segmentation."""

    __tablename__ = "customer_tags"

    customer_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("customers.id", ondelete="CASCADE"),
        primary_key=True,
    )

    tag: Mapped[str] = mapped_column(
        String(50),
        primary_key=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )

    customer: Mapped[Customer] = relationship(
        back_populates="tags"
    )


class CustomerConsent(Base):
    """Customer communication preferences."""

    __tablename__ = "customer_consents"

    customer_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("customers.id", ondelete="CASCADE"),
        primary_key=True,
    )

    channel: Mapped[str] = mapped_column(
        String(10),
        primary_key=True,
    )

    status: Mapped[str] = mapped_column(
        String(10),
        nullable=False,
        default="revoked",
    )

    source: Mapped[str | None] = mapped_column(
        String(100),
        nullable=True,
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    customer: Mapped[Customer] = relationship(
        back_populates="consents"
    )

    __table_args__ = (
        CheckConstraint(
            "channel IN ('email', 'sms', 'push')",
            name="channel_valid",
        ),
        CheckConstraint(
            "status IN ('granted', 'revoked')",
            name="status_valid",
        ),
    )


class AuditLog(Base):
    """Append-only record of who changed which customer-facing object."""

    __tablename__ = "audit_logs"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)

    actor_id: Mapped[uuid.UUID | None] = mapped_column(nullable=True)

    actor_label: Mapped[str] = mapped_column(String(100), nullable=False)

    action: Mapped[str] = mapped_column(String(20), nullable=False)

    target_type: Mapped[str] = mapped_column(String(50), nullable=False)

    target_id: Mapped[uuid.UUID] = mapped_column(nullable=False)

    changes: Mapped[dict | None] = mapped_column(JSONB, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )

    __table_args__ = (
        Index("ix_audit_logs_target", "target_type", "target_id"),
        Index("ix_audit_logs_created_at", "created_at"),
    )


__all__ = [
    "CHANNELS",
    "CONSENT_STATUSES",
    "AuditLog",
    "Customer",
    "CustomerConsent",
    "CustomerTag",
]
