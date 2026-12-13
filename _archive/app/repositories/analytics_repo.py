"""Analytics SQL: one statement per question, aggregation in the database."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import Row, func, literal, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.campaign import CampaignVariant
from app.models.message import Message

# The counter labels the queries return and the API reports. One list, two users.
COUNT_NAMES = (
    "audience",
    "sent",
    "delivered",
    "opened",
    "clicked",
    "bounced",
    "unsubscribed",
    "failed",
    "queued",
)


def _counters() -> list[Any]:
    """One FILTER (WHERE ...) per counter, shared by both queries."""
    return [
        func.count(Message.id).filter(Message.sent_at.is_not(None)).label("sent"),
        func.count(Message.id).filter(Message.delivery_rank >= 2).label("delivered"),
        func.count(Message.id).filter(Message.delivery_rank >= 3).label("opened"),
        func.count(Message.id).filter(Message.delivery_rank >= 4).label("clicked"),
        func.count(Message.id).filter(Message.delivery_status == "bounced").label("bounced"),
        func.count(Message.id)
        .filter(Message.delivery_status == "unsubscribed")
        .label("unsubscribed"),
        func.count(Message.id).filter(Message.status.in_(("failed", "dead"))).label("failed"),
        func.count(Message.id).filter(Message.status.in_(("queued", "sending"))).label("queued"),
    ]


def row_to_counts(row: Row[Any]) -> dict[str, int]:
    data = row._mapping
    return {name: int(data[name] or 0) for name in COUNT_NAMES}


class AnalyticsRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def campaign_metrics(self, campaign_id: uuid.UUID) -> dict[str, int]:
        row = (
            await self.session.execute(
                select(func.count(Message.id).label("audience"), *_counters()).where(
                    Message.campaign_id == campaign_id
                )
            )
        ).one()
        return row_to_counts(row)

    async def variant_metrics(self, campaign_id: uuid.UUID) -> list[dict[str, Any]]:
        """Counts per variant in one grouped statement."""
        stmt = (
            select(
                CampaignVariant.id.label("variant_id"),
                CampaignVariant.name.label("name"),
                func.count(Message.id).label("audience"),
                *_counters(),
            )
            .outerjoin(
                Message,
                (Message.variant_id == CampaignVariant.id) & (Message.campaign_id == campaign_id),
            )
            .where(CampaignVariant.campaign_id == campaign_id)
            .group_by(CampaignVariant.id, CampaignVariant.name)
            .order_by(CampaignVariant.name)
        )
        rows = (await self.session.execute(stmt)).all()
        return [
            {
                "variant_id": row._mapping["variant_id"],
                "name": row._mapping["name"],
                **row_to_counts(row),
            }
            for row in rows
        ]

    async def timeseries(self, campaign_id: uuid.UUID, interval: str) -> list[Row[Any]]:
        """One UNION ALL of four bucket counts, not four round trips."""
        parts = []
        for kind, column in (
            ("sent", Message.sent_at),
            ("delivered", Message.delivered_at),
            ("opened", Message.opened_at),
            ("clicked", Message.clicked_at),
        ):
            # Bucket in UTC, not the server's timezone, so a day is a UTC day.
            bucket = func.timezone("UTC", func.date_trunc(interval, func.timezone("UTC", column)))
            parts.append(
                select(
                    literal(kind).label("kind"),
                    bucket.label("bucket"),
                    func.count().label("total"),
                )
                .where(Message.campaign_id == campaign_id, column.is_not(None))
                .group_by(bucket)
            )
        combined = parts[0].union_all(*parts[1:])
        return list((await self.session.execute(combined.order_by("bucket"))).all())
