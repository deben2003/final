"""Analytics routes: campaign metrics, variant compare and a timeseries."""

from __future__ import annotations

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Query

from app.api.deps import SessionDep
from app.api.security import PrincipalDep
from app.schemas.analytics import (
    AbWinner,
    CampaignCompare,
    CampaignMetrics,
    CampaignTimeseries,
    TimeseriesBucket,
    VariantMetrics,
)
from app.services.analytics_service import AnalyticsService

router = APIRouter(prefix="/campaigns", tags=["analytics"])


@router.get(
    "/{campaign_id}/metrics",
    response_model=CampaignMetrics,
    summary="Counts and rates for one campaign, aggregated in SQL",
)
async def campaign_metrics(
    campaign_id: uuid.UUID, session: SessionDep, principal: PrincipalDep
) -> CampaignMetrics:
    return CampaignMetrics(**await AnalyticsService(session).metrics(campaign_id))


@router.get(
    "/{campaign_id}/compare",
    response_model=CampaignCompare,
    summary="Counts per variant and the A/B winner, or why there is none",
)
async def compare_variants(
    campaign_id: uuid.UUID, session: SessionDep, principal: PrincipalDep
) -> CampaignCompare:
    result = await AnalyticsService(session).compare(campaign_id)
    return CampaignCompare(
        campaign_id=result["campaign_id"],
        variants=[VariantMetrics(**row) for row in result["variants"]],
        winner=AbWinner(**result["winner"]),
    )


@router.get(
    "/{campaign_id}/timeseries",
    response_model=CampaignTimeseries,
    summary="Events per day or week. Empty days are not listed.",
)
async def campaign_timeseries(
    campaign_id: uuid.UUID,
    session: SessionDep,
    principal: PrincipalDep,
    interval: Annotated[Literal["day", "week"], Query()] = "day",
) -> CampaignTimeseries:
    buckets = await AnalyticsService(session).timeseries(campaign_id, interval)
    return CampaignTimeseries(
        campaign_id=campaign_id,
        interval=interval,
        buckets=[TimeseriesBucket(**row) for row in buckets],
    )
