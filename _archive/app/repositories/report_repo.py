"""SQL for report rows."""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.report import Report


class ReportRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, report_id: uuid.UUID) -> Report | None:
        return await self.session.scalar(select(Report).where(Report.id == report_id))

    async def list_all(self, *, limit: int = 50) -> list[Report]:
        rows = await self.session.scalars(
            select(Report).order_by(Report.created_at.desc()).limit(limit)
        )
        return list(rows.all())
