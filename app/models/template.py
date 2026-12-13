
"""Simple reusable message templates for the Marketing Operations POC."""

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
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


TEMPLATE_CHANNELS = ("email", "sms", "push")


class Template(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "templates"

    name: Mapped[str] = mapped_column(
        String(120),
        nullable=False,
        unique=True,
    )

    channel: Mapped[str] = mapped_column(
        String(10),
        nullable=False,
        default="email",
    )

    description: Mapped[str | None] = mapped_column(Text)

    subject: Mapped[str | None] = mapped_column(
        String(200),
    )

    body: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )

    current_version_id: Mapped[uuid.UUID | None] = mapped_column(nullable=True)

    created_by: Mapped[uuid.UUID | None] = mapped_column(nullable=True)

    versions: Mapped[list[TemplateVersion]] = relationship(
        back_populates="template",
        cascade="all, delete-orphan",
        lazy="selectin",
        order_by="TemplateVersion.version",
    )

    __table_args__ = (
        CheckConstraint(
            "channel IN ('email', 'sms', 'push')",
            name="channel_valid",
        ),
        Index("ix_templates_channel", "channel"),
    )


class TemplateVersion(Base):
    """An immutable snapshot of a template's subject and body."""

    __tablename__ = "template_versions"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)

    template_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("templates.id", ondelete="CASCADE"),
        nullable=False,
    )

    version: Mapped[int] = mapped_column(Integer, nullable=False)

    subject: Mapped[str | None] = mapped_column(Text)

    body: Mapped[str] = mapped_column(Text, nullable=False)

    created_by: Mapped[uuid.UUID | None] = mapped_column(nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )

    template: Mapped[Template] = relationship(back_populates="versions")

    __table_args__ = (
        UniqueConstraint("template_id", "version", name="uq_template_versions_template_id_version"),
        Index("ix_template_versions_template", "template_id"),
    )


__all__ = ["Template", "TemplateVersion", "TEMPLATE_CHANNELS"]
