
"""Simple campaign request and response schemas for the POC."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.models.campaign import Campaign


ChannelLiteral = Literal["email", "sms", "push"]


class CampaignCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    channel: ChannelLiteral = "email"
    description: str | None = Field(default=None, max_length=1000)
    segment_id: uuid.UUID
    template_id: uuid.UUID


class CampaignUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=1000)
    channel: ChannelLiteral | None = None
    segment_id: uuid.UUID | None = None
    template_id: uuid.UUID | None = None


class CampaignRead(BaseModel):
    id: uuid.UUID
    name: str
    description: str | None
    channel: str
    status: str
    segment_id: uuid.UUID
    template_id: uuid.UUID
    launched_at: datetime | None
    recipient_count: int = 0
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_model(
        cls,
        campaign: Campaign,
        *,
        recipient_count: int = 0,
    ) -> CampaignRead:
        return cls(
            id=campaign.id,
            name=campaign.name,
            description=campaign.description,
            channel=campaign.channel,
            status=campaign.status,
            segment_id=campaign.segment_id,
            template_id=campaign.template_id,
            launched_at=campaign.launched_at,
            recipient_count=recipient_count,
            created_at=campaign.created_at,
            updated_at=campaign.updated_at,
        )


class CampaignLaunchResult(BaseModel):
    campaign: CampaignRead
    audience_total: int
    messages_created: int
