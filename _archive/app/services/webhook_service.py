"""Webhook receiver and processor.

The receiver verifies the HMAC over the raw body, stores the payload once and
returns. Nothing slow happens on that path. The processor applies the delivery
ladder and writes a domain event in the same transaction as the message change.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from dataclasses import dataclass
from datetime import UTC, datetime

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.errors import UnauthorizedError, ValidationFailedError
from app.events.outbox import record_event
from app.models.customer import CustomerConsent
from app.models.event import (
    MESSAGE_BOUNCED,
    MESSAGE_CLICKED,
    MESSAGE_DELIVERED,
    MESSAGE_OPENED,
    UNSUBSCRIBED,
    WebhookEvent,
)
from app.models.message import DELIVERY_RANKS, Message
from app.repositories.event_repo import WebhookRepository
from app.schemas.webhook import WebhookPayload

# Event name per applied delivery status.
DOMAIN_EVENT_FOR_STATUS = {
    "delivered": MESSAGE_DELIVERED,
    "opened": MESSAGE_OPENED,
    "clicked": MESSAGE_CLICKED,
    "bounced": MESSAGE_BOUNCED,
    "unsubscribed": UNSUBSCRIBED,
}


def sign_payload(secret: str, body: bytes) -> str:
    """The header value the provider sends: `sha256=<hex>`."""
    digest = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def signature_is_valid(secret: str, body: bytes, header: str | None) -> bool:
    if not header:
        return False
    presented = header.strip()
    if presented.lower().startswith("sha256="):
        presented = presented[len("sha256=") :]
    expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(presented.lower(), expected)


def normalise_kind(event_type: str) -> str:
    """`message.delivered` and `delivered` mean the same thing."""
    return event_type.rsplit(".", 1)[-1].strip().lower()


@dataclass
class ProcessResult:
    applied: int = 0
    ignored: int = 0
    unknown: int = 0
    unsubscribed: int = 0


class WebhookService:
    def __init__(self, session: AsyncSession, settings: Settings | None = None) -> None:
        self.session = session
        self.settings = settings or get_settings()
        self.repo = WebhookRepository(session)

    async def receive(
        self, *, provider: str, body: bytes, signature: str | None
    ) -> tuple[str, bool]:
        """Store one callback. Returns `(event_id, is_duplicate)`."""
        if not signature_is_valid(self.settings.webhook_secret, body, signature):
            raise UnauthorizedError(
                "The webhook signature is not valid.", code="WEBHOOK_SIGNATURE_INVALID"
            )
        payload = self._parse(body)
        inserted = await self.repo.insert_event(
            provider=provider,
            event_id=payload.event_id,
            event_type=payload.type,
            message_id=payload.message_id,
            payload=json.loads(body),
        )
        await self.session.commit()
        return payload.event_id, not inserted

    async def process_pending(self, *, limit: int = 100) -> ProcessResult:
        rows = await self.repo.claim_pending(limit=limit)
        result = ProcessResult()
        now = datetime.now(UTC)
        for row in rows:
            outcome, rank = await self._apply(row, now)
            row.outcome = outcome
            row.rank = rank
            row.processed_at = now
            if outcome == "applied":
                result.applied += 1
                if normalise_kind(row.event_type) == "unsubscribed":
                    result.unsubscribed += 1
            elif outcome == "ignored":
                result.ignored += 1
            else:
                result.unknown += 1
            await self.session.commit()
        return result

    async def list_events(self, *, limit: int = 100) -> list[WebhookEvent]:
        return await self.repo.list_page(limit=limit)

    async def _apply(self, row: WebhookEvent, now: datetime) -> tuple[str, int | None]:
        kind = normalise_kind(row.event_type)
        new_rank = DELIVERY_RANKS.get(kind)
        if new_rank is None:
            return "ignored", None
        if row.message_id is None:
            return "unknown_message", new_rank
        message = await self.session.scalar(
            select(Message).where(Message.id == row.message_id).with_for_update()
        )
        if message is None:
            return "unknown_message", new_rank

        current_rank = message.delivery_rank if message.delivery_rank is not None else -1
        if new_rank <= current_rank:
            # A late `delivered` after `opened` must not walk the ladder back.
            return "ignored", new_rank

        message.delivery_status = kind
        message.delivery_rank = new_rank
        if kind == "delivered":
            message.delivered_at = now
        elif kind == "opened":
            message.opened_at = now
        elif kind == "clicked":
            message.clicked_at = now

        if kind == "unsubscribed":
            await self._revoke_consent(message)

        record_event(
            self.session,
            kind=DOMAIN_EVENT_FOR_STATUS[kind],
            aggregate_type="message",
            aggregate_id=message.id,
            payload={
                "campaign_id": str(message.campaign_id),
                "customer_id": str(message.customer_id),
                "provider": row.provider,
                "provider_event_id": row.event_id,
            },
        )
        return "applied", new_rank

    async def _revoke_consent(self, message: Message) -> None:
        consent = await self.session.scalar(
            select(CustomerConsent).where(
                CustomerConsent.customer_id == message.customer_id,
                CustomerConsent.channel == message.channel,
            )
        )
        if consent is None:
            self.session.add(
                CustomerConsent(
                    customer_id=message.customer_id,
                    channel=message.channel,
                    status="revoked",
                    source="webhook",
                )
            )
        else:
            consent.status = "revoked"
            consent.source = "webhook"

    def _parse(self, body: bytes) -> WebhookPayload:
        try:
            raw = json.loads(body)
        except json.JSONDecodeError as exc:
            raise ValidationFailedError(
                "The webhook body must be JSON.", code="WEBHOOK_BAD_PAYLOAD"
            ) from exc
        try:
            return WebhookPayload.model_validate(raw)
        except ValidationError as exc:
            raise ValidationFailedError(
                "The webhook body is not valid.",
                code="WEBHOOK_BAD_PAYLOAD",
                details=[
                    {"field": ".".join(str(part) for part in err["loc"]), "message": err["msg"]}
                    for err in exc.errors()
                ],
            ) from exc


__all__ = [
    "ProcessResult",
    "WebhookService",
    "normalise_kind",
    "sign_payload",
    "signature_is_valid",
]
