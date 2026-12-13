"""Domain event reads and the drain that marks them handled."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.event import DomainEvent
from app.repositories.event_repo import EventRepository


class EventService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repo = EventRepository(session)

    async def list_events(
        self, *, status: str | None = None, kind: str | None = None, limit: int = 100
    ) -> tuple[list[DomainEvent], dict[str, int]]:
        rows = await self.repo.list_page(status=status, kind=kind, limit=limit)
        return rows, await self.repo.counts_by_status()

    async def drain(self, *, limit: int = 100) -> int:
        """Take pending rows and mark them dispatched, in one transaction."""
        drained = await self.repo.drain(limit=limit, now=datetime.now(UTC))
        await self.session.commit()
        return drained


__all__ = ["EventService"]
