
"""Simple message read operations for the POC."""

from __future__ import annotations

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import NotFoundError
from app.models.message import Message
from app.repositories.campaign_repo import CampaignRepository
from app.repositories.message_repo import MessageRepository


class MessageService:
    def __init__(self, session: AsyncSession) -> None:
        self.repo = MessageRepository(session)
        self.campaigns = CampaignRepository(session)

    async def list_for_campaign(
        self,
        campaign_id: uuid.UUID,
        *,
        status: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Message], int, dict[str, int]]:
        # Check that the campaign exists.
        campaign = await self.campaigns.get(campaign_id)

        if campaign is None:
            raise NotFoundError(
                "Campaign not found.",
                code="CAMPAIGN_NOT_FOUND",
            )

        # Fetch paginated messages.
        items, total = await self.repo.list_page(
            campaign_id,
            status=status,
            limit=limit,
            offset=offset,
        )

        # Fetch message counts grouped by status.
        counts = await self.repo.counts_by_status(campaign_id)

        return items, total, counts

    async def get(self, message_id: uuid.UUID) -> Message:
        message = await self.repo.get(message_id)

        if message is None:
            raise NotFoundError(
                "Message not found.",
                code="MESSAGE_NOT_FOUND",
            )

        return message
