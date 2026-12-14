"""Audit entries. Written in the service layer, in the same transaction."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.customer import AuditLog


@dataclass(frozen=True)
class Actor:
    """Who did the action. Kept free of HTTP types so services stay testable."""

    id: uuid.UUID | None
    label: str


SYSTEM_ACTOR = Actor(id=None, label="system")


def record_audit(
    session: AsyncSession,
    *,
    actor: Actor | None,
    action: str,
    target_type: str,
    target_id: uuid.UUID,
    changes: dict[str, Any] | None = None,
) -> None:
    who = actor or SYSTEM_ACTOR
    session.add(
        AuditLog(
            actor_id=who.id,
            actor_label=who.label,
            action=action,
            target_type=target_type,
            target_id=target_id,
            changes=changes,
        )
    )
