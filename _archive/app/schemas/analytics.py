"""Analytics response schemas."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel


class CampaignMetrics(BaseModel):
    campaign_id: uuid.UUID
    audience: int
    sent: int
    delivered: int
    opened: int
    clicked: int
    bounced: int
    unsubscribed: int
    failed: int
    queued: int
    delivery_rate: float
    open_rate: float
    click_rate: float
    bounce_rate: float
    unsubscribe_rate: float
    engagement_score: float


class VariantMetrics(BaseModel):
    variant_id: uuid.UUID
    name: str
    audience: int
    sent: int
    delivered: int
    opened: int
    clicked: int
    bounced: int
    unsubscribed: int
    failed: int
    queued: int
    delivery_rate: float
    open_rate: float
    click_rate: float
    bounce_rate: float
    unsubscribe_rate: float
    engagement_score: float


class AbWinner(BaseModel):
    metric: str
    min_sample: int
    significant: bool
    winner_variant_id: uuid.UUID | None
    winner_name: str | None
    z_score: float | None
    p_value: float | None
    reason: str


class CampaignCompare(BaseModel):
    campaign_id: uuid.UUID
    variants: list[VariantMetrics]
    winner: AbWinner


class TimeseriesBucket(BaseModel):
    bucket: datetime
    sent: int
    delivered: int
    opened: int
    clicked: int


class CampaignTimeseries(BaseModel):
    campaign_id: uuid.UUID
    interval: str
    buckets: list[TimeseriesBucket]
