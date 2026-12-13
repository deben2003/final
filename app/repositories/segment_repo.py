
"""Database operations for customer segments."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.customer import Customer
from app.models.segment import Segment
from app.segment_rules import compile_rules, consent_granted


class SegmentRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, segment_id: uuid.UUID) -> Segment | None:
        return await self.session.get(Segment, segment_id)

    async def get_by_name(self, name: str) -> Segment | None:
        return await self.session.scalar(
            select(Segment).where(
                func.lower(Segment.name) == name.strip().lower()
            )
        )

    async def list_all(self, limit: int = 100) -> list[Segment]:
        result = await self.session.scalars(
            select(Segment)
            .order_by(Segment.created_at.desc())
            .limit(limit)
        )
        return list(result.all())

    async def list_by_ids(
        self, segment_ids: list[uuid.UUID]
    ) -> list[Segment]:
        if not segment_ids:
            return []

        result = await self.session.scalars(
            select(Segment).where(Segment.id.in_(segment_ids))
        )
        return list(result.all())

    async def save(self, segment: Segment) -> Segment:
        self.session.add(segment)
        await self.session.commit()
        await self.session.refresh(segment)
        return segment

    async def delete(self, segment: Segment) -> None:
        await self.session.delete(segment)
        await self.session.commit()

    @staticmethod
    def member_query(
        rules: dict[str, Any],
        channel: str | None = None,
    ):
        stmt = (
            select(Customer)
            .where(Customer.deleted_at.is_(None))
            .where(compile_rules(rules))
            .order_by(Customer.created_at.desc())
        )

        if channel is not None:
            stmt = stmt.where(consent_granted(channel))

        return stmt

    async def count_members(
        self,
        rules: dict[str, Any],
        channel: str | None = None,
    ) -> int:
        stmt = self.member_query(rules, channel).with_only_columns(
            Customer.id
        )

        count = await self.session.scalar(
            select(func.count()).select_from(stmt.subquery())
        )
        return int(count or 0)

    async def sample_members(
        self,
        rules: dict[str, Any],
        channel: str | None = None,
        limit: int = 10,
    ) -> list[Customer]:
        result = await self.session.scalars(
            self.member_query(rules, channel).limit(limit)
        )
        return list(result.all())
