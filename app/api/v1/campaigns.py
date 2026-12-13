
"""Campaign routes for the Marketing Operations POC."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status

from app.api.deps import SessionDep
from app.api.security import Principal, PrincipalDep, require_role
from app.models.enums import WRITE_ROLES
from app.schemas.campaign import (
    CampaignCreate,
    CampaignLaunchResult,
    CampaignRead,
    CampaignUpdate,
)
from app.services.campaign_service import CampaignService

router = APIRouter(prefix="/campaigns", tags=["campaigns"])

WriteDep = Annotated[
    Principal,
    Depends(require_role(*WRITE_ROLES)),
]


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=CampaignRead,
    summary="Create a draft campaign",
)
async def create_campaign(
    payload: CampaignCreate,
    session: SessionDep,
    principal: WriteDep,
) -> CampaignRead:
    campaign = await CampaignService(session).create(
        payload,
        created_by=principal.user_id,
    )

    return CampaignRead.from_model(campaign)


@router.get(
    "",
    response_model=list[CampaignRead],
    summary="List campaigns with message counts",
)
async def list_campaigns(
    session: SessionDep,
    principal: PrincipalDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 100,
) -> list[CampaignRead]:
    return await CampaignService(session).list_with_counts(
        limit=limit,
    )


@router.get(
    "/{campaign_id}",
    response_model=CampaignRead,
    summary="Get a campaign",
)
async def get_campaign(
    campaign_id: uuid.UUID,
    session: SessionDep,
    principal: PrincipalDep,
) -> CampaignRead:
    return await CampaignService(session).get_with_count(
        campaign_id,
    )


@router.patch(
    "/{campaign_id}",
    response_model=CampaignRead,
    summary="Update a draft campaign",
)
async def update_campaign(
    campaign_id: uuid.UUID,
    payload: CampaignUpdate,
    session: SessionDep,
    principal: WriteDep,
) -> CampaignRead:
    campaign = await CampaignService(session).update(
        campaign_id,
        payload,
    )

    return CampaignRead.from_model(campaign)


@router.post(
    "/{campaign_id}/launch",
    response_model=CampaignLaunchResult,
    summary="Launch a draft campaign and create messages",
)
async def launch_campaign(
    campaign_id: uuid.UUID,
    session: SessionDep,
    principal: WriteDep,
) -> CampaignLaunchResult:
    return await CampaignService(session).launch(
        campaign_id,
    )
