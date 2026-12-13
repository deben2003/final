
"""Database operations for campaign messages."""

from __future__ import annotations

import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.message import Message


class MessageRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, message_id: uuid.UUID) -> Message | None:
        return await self.session.get(Message, message_id)

    async def list_page(
        self,
        campaign_id: uuid.UUID,
        *,
        status: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Message], int]:
        stmt = select(Message).where(
            Message.campaign_id == campaign_id
        )

        count_stmt = (
            select(func.count())
            .select_from(Message)
            .where(Message.campaign_id == campaign_id)
        )

        if status is not None:
            stmt = stmt.where(Message.status == status)
            count_stmt = count_stmt.where(Message.status == status)

        total = int(await self.session.scalar(count_stmt) or 0)

        result = await self.session.scalars(
            stmt.order_by(Message.created_at, Message.id)
            .limit(limit)
            .offset(offset)
        )

        return list(result.all()), total

    async def counts_by_status(
        self,
        campaign_id: uuid.UUID,
    ) -> dict[str, int]:
        result = await self.session.execute(
            select(Message.status, func.count())
            .where(Message.campaign_id == campaign_id)
            .group_by(Message.status)
        )

        return {
            status: int(count)
            for status, count in result.all()
        }

    async def count_for_campaign(
        self,
        campaign_id: uuid.UUID,
    ) -> int:
        count = await self.session.scalar(
            select(func.count())
            .select_from(Message)
            .where(Message.campaign_id == campaign_id)
        )

        return int(count or 0)

    async def create_many(
        self,
        messages: list[Message],
    ) -> list[Message]:
        if not messages:
            return []

        self.session.add_all(messages)
        await self.session.flush()

        return messages

    async def save(self, message: Message) -> Message:
        self.session.add(message)
        await self.session.commit()
        await self.session.refresh(message)

        return message
