
"""Database operations for campaigns."""

from __future__ import annotations

import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.campaign import Campaign


class CampaignRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, campaign_id: uuid.UUID) -> Campaign | None:
        return await self.session.get(Campaign, campaign_id)

    async def get_for_update(
        self,
        campaign_id: uuid.UUID,
    ) -> Campaign | None:
        result = await self.session.scalar(
            select(Campaign)
            .where(Campaign.id == campaign_id)
            .with_for_update()
        )
        return result

    async def get_by_name(self, name: str) -> Campaign | None:
        return await self.session.scalar(
            select(Campaign).where(
                func.lower(Campaign.name) == name.strip().lower()
            )
        )

    async def list_all(
        self,
        *,
        status: str | None = None,
        limit: int = 100,
    ) -> list[Campaign]:
        stmt = (
            select(Campaign)
            .order_by(Campaign.created_at.desc())
            .limit(limit)
        )

        if status is not None:
            stmt = stmt.where(Campaign.status == status)

        result = await self.session.scalars(stmt)
        return list(result.all())

    async def count_all(self, status: str | None = None) -> int:
        stmt = select(func.count()).select_from(Campaign)

        if status is not None:
            stmt = stmt.where(Campaign.status == status)

        count = await self.session.scalar(stmt)
        return int(count or 0)

    async def save(self, campaign: Campaign) -> Campaign:
        self.session.add(campaign)
        await self.session.commit()
        await self.session.refresh(campaign)
        return campaign

    async def delete(self, campaign: Campaign) -> None:
        await self.session.delete(campaign)
        await self.session.commit()
