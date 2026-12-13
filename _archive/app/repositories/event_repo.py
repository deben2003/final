"""SQL for the domain event outbox and the webhook inbox."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, cast

from sqlalchemy import CursorResult, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.event import DomainEvent, WebhookEvent


class EventRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def list_page(
        self, *, status: str | None = None, kind: str | None = None, limit: int = 100
    ) -> list[DomainEvent]:
        stmt = select(DomainEvent).order_by(DomainEvent.created_at.desc()).limit(limit)
        if status is not None:
            stmt = stmt.where(DomainEvent.status == status)
        if kind is not None:
            stmt = stmt.where(DomainEvent.kind == kind)
        return list((await self.session.scalars(stmt)).all())

    async def counts_by_status(self) -> dict[str, int]:
        rows = await self.session.execute(
            select(DomainEvent.status, func.count()).group_by(DomainEvent.status)
        )
        return {row[0]: int(row[1]) for row in rows}

    async def drain(self, *, limit: int, now: datetime) -> int:
        """Mark pending rows dispatched. A real consumer would run here."""
        ids = list(
            (
                await self.session.scalars(
                    select(DomainEvent.id)
                    .where(
                        DomainEvent.status == "pending",
                        DomainEvent.available_at <= now,
                    )
                    .order_by(DomainEvent.available_at, DomainEvent.created_at)
                    .limit(limit)
                    .with_for_update(skip_locked=True)
                )
            ).all()
        )
        if not ids:
            return 0
        result = cast(
            "CursorResult[Any]",
            await self.session.execute(
                update(DomainEvent)
                .where(DomainEvent.id.in_(ids))
                .values(
                    status="dispatched",
                    dispatched_at=now,
                    attempts=DomainEvent.attempts + 1,
                )
            ),
        )
        return int(result.rowcount or 0)


class WebhookRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def insert_event(
        self,
        *,
        provider: str,
        event_id: str,
        event_type: str,
        message_id: uuid.UUID | None,
        payload: dict[str, Any],
    ) -> bool:
        """Insert once. False means this `event_id` was already stored."""
        stmt = (
            pg_insert(WebhookEvent)
            .values(
                provider=provider,
                event_id=event_id,
                event_type=event_type,
                message_id=message_id,
                payload=payload,
            )
            .on_conflict_do_nothing(index_elements=["event_id"])
            .returning(WebhookEvent.id)
        )
        inserted = await self.session.scalar(stmt)
        return inserted is not None

    async def claim_pending(self, *, limit: int) -> list[WebhookEvent]:
        rows = await self.session.scalars(
            select(WebhookEvent)
            .where(WebhookEvent.processed_at.is_(None))
            .order_by(WebhookEvent.received_at, WebhookEvent.id)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        return list(rows.all())

    async def list_page(self, *, limit: int = 100) -> list[WebhookEvent]:
        rows = await self.session.scalars(
            select(WebhookEvent).order_by(WebhookEvent.received_at.desc()).limit(limit)
        )
        return list(rows.all())
