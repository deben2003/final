"""Campaign analytics and the A/B test.

Counts come from the database with `FILTER (WHERE ...)`. Only the z-test runs in
Python, because it needs maths, not rows.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from math import erfc, sqrt
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import NotFoundError
from app.repositories.analytics_repo import COUNT_NAMES, AnalyticsRepository
from app.repositories.campaign_repo import CampaignRepository


def rates(counts: dict[str, int]) -> dict[str, float]:
    """Rates over the nearest sensible base, to four decimals."""

    def ratio(top: int, base: int) -> float:
        return round(top / base, 4) if base else 0.0

    delivery = ratio(counts["delivered"], counts["sent"])
    # Opens and clicks are measured over deliveries, or over sends when
    # nothing has been delivered yet.
    base = counts["delivered"] or counts["sent"]
    opening = ratio(counts["opened"], base)
    clicking = ratio(counts["clicked"], base)
    return {
        "delivery_rate": delivery,
        "open_rate": opening,
        "click_rate": clicking,
        "bounce_rate": ratio(counts["bounced"], counts["sent"]),
        "unsubscribe_rate": ratio(counts["unsubscribed"], counts["delivered"]),
        "engagement_score": round(100 * (0.1 * delivery + 0.4 * opening + 0.5 * clicking), 2),
    }


def two_proportion_z(
    first_success: int, first_total: int, second_success: int, second_total: int
) -> tuple[float, float]:
    """Two-sided z and its p-value, pooled. Returns (0, 1) when it cannot run."""
    if first_total == 0 or second_total == 0:
        return 0.0, 1.0
    pooled = (first_success + second_success) / (first_total + second_total)
    if pooled in (0.0, 1.0):
        return 0.0, 1.0
    spread = sqrt(pooled * (1 - pooled) * (1 / first_total + 1 / second_total))
    if spread == 0:
        return 0.0, 1.0
    first_rate = first_success / first_total
    second_rate = second_success / second_total
    z_score = (first_rate - second_rate) / spread
    return z_score, erfc(abs(z_score) / sqrt(2))


def ab_winner(
    variants: list[dict[str, Any]],
    *,
    min_sample: int = 1000,
    threshold: float = 1.96,
) -> dict[str, Any]:
    """Pick a winner on open rate, only with enough sample and a real gap."""
    result: dict[str, Any] = {
        "metric": "open_rate",
        "min_sample": min_sample,
        "significant": False,
        "winner_variant_id": None,
        "winner_name": None,
        "z_score": None,
        "p_value": None,
        "reason": "needs_exactly_two_variants",
    }
    if len(variants) != 2:
        return result

    first, second = variants
    if min(first["sent"], second["sent"]) < min_sample:
        return {**result, "reason": "sample_too_small"}

    z_score, p_value = two_proportion_z(
        first["opened"], first["sent"], second["opened"], second["sent"]
    )
    result |= {"z_score": round(z_score, 4), "p_value": round(p_value, 6)}
    if abs(z_score) < threshold:
        return {**result, "reason": "no_significant_difference"}

    # Cross-multiplication compares rates without dividing by zero.
    better = first
    if first["opened"] * second["sent"] < second["opened"] * first["sent"]:
        better = second
    return {
        **result,
        "significant": True,
        "winner_variant_id": better["variant_id"],
        "winner_name": better["name"],
        "reason": "significant",
    }


class AnalyticsService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repo = AnalyticsRepository(session)
        self.campaigns = CampaignRepository(session)

    async def metrics(self, campaign_id: uuid.UUID) -> dict[str, Any]:
        await self._ensure_campaign(campaign_id)
        counts = await self.repo.campaign_metrics(campaign_id)
        return {"campaign_id": campaign_id, **counts, **rates(counts)}

    async def compare(self, campaign_id: uuid.UUID) -> dict[str, Any]:
        await self._ensure_campaign(campaign_id)
        variants = await self.repo.variant_metrics(campaign_id)
        settings = get_settings()
        decorated: list[dict[str, Any]] = []
        for row in variants:
            counts = {name: row[name] for name in COUNT_NAMES}
            decorated.append(
                {
                    "variant_id": row["variant_id"],
                    "name": row["name"],
                    **counts,
                    **rates(counts),
                }
            )
        return {
            "campaign_id": campaign_id,
            "variants": decorated,
            "winner": ab_winner(
                variants,
                min_sample=settings.ab_min_sample,
                threshold=settings.ab_z_threshold,
            ),
        }

    async def timeseries(self, campaign_id: uuid.UUID, interval: str) -> list[dict[str, Any]]:
        await self._ensure_campaign(campaign_id)
        rows = await self.repo.timeseries(campaign_id, interval)
        buckets: dict[datetime, dict[str, int]] = {}
        for row in rows:
            values = row._mapping
            kind = str(values["kind"])
            bucket: datetime = values["bucket"]
            entry = buckets.setdefault(
                bucket, {"sent": 0, "delivered": 0, "opened": 0, "clicked": 0}
            )
            entry[kind] = int(values["total"])
        return [{"bucket": bucket, **counts} for bucket, counts in sorted(buckets.items())]

    async def _ensure_campaign(self, campaign_id: uuid.UUID) -> None:
        if await self.campaigns.get(campaign_id) is None:
            raise NotFoundError("Campaign not found.", code="CAMPAIGN_NOT_FOUND")


__all__ = ["AnalyticsService", "ab_winner", "rates", "two_proportion_z"]
