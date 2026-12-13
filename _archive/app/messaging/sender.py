
"""Simple message sender for the POC."""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.messaging.providers import Provider, SendRequest, build_provider
from app.models.customer import Customer
from app.models.message import FAILED, QUEUED, SENT, SKIPPED, Message
from app.segment_rules import consent_granted

logger = logging.getLogger(__name__)


@dataclass
class BatchResult:
    claimed: int = 0
    sent: int = 0
    failed: int = 0
    skipped: int = 0


class SenderService:
    def __init__(
        self,
        session: AsyncSession,
        *,
        provider: Provider | None = None,
    ) -> None:
        self.session = session
        self.provider = provider or build_provider()

    async def run_batch(
        self,
        *,
        limit: int = 50,
        campaign_id: uuid.UUID | None = None,
    ) -> BatchResult:
        stmt = (
            select(Message)
            .where(Message.status == QUEUED)
            .order_by(Message.created_at)
            .limit(limit)
        )

        if campaign_id is not None:
            stmt = stmt.where(Message.campaign_id == campaign_id)

        messages = list((await self.session.scalars(stmt)).all())

        result = BatchResult(claimed=len(messages))

        for message in messages:
            await self._deliver(message, result)

        return result

    async def _deliver(
        self,
        message: Message,
        result: BatchResult,
    ) -> None:
        # Check customer consent immediately before sending.
        customer_id = await self.session.scalar(
            select(Customer.id)
            .where(Customer.id == message.customer_id)
            .where(Customer.deleted_at.is_(None))
            .where(consent_granted(message.channel))
        )

        if customer_id is None:
            message.status = SKIPPED
            message.error_message = "Customer consent is not granted."
            result.skipped += 1
            await self.session.commit()
            return

        try:
            await self.provider.send(
                SendRequest(
                    message_id=message.id,
                    customer_id=message.customer_id,
                    channel=message.channel,
                    email=message.recipient_address,
                    attempt=1,
                )
            )

            message.status = SENT
            result.sent += 1

        except Exception as exc:
            logger.exception(
                "Message delivery failed",
                extra={"message_id": str(message.id)},
            )

            message.status = FAILED
            message.error_message = str(exc)
            result.failed += 1

        await self.session.commit()


__all__ = ["BatchResult", "SenderService"]
