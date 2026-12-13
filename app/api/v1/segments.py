"""Segment routes."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response, status

from app.api.deps import SessionDep
from app.api.security import Principal, PrincipalDep, require_role
from app.models.enums import MANAGER_ROLES, WRITE_ROLES
from app.schemas.segment import (
    SegmentCount,
    SegmentCreate,
    SegmentPreview,
    SegmentPreviewRequest,
    SegmentRead,
    SegmentUpdate,
)
from app.services.audit import Actor
from app.services.segment_service import SegmentService

router = APIRouter(prefix="/segments", tags=["segments"])

WriteDep = Annotated[Principal, Depends(require_role(*WRITE_ROLES))]
ManagerDep = Annotated[Principal, Depends(require_role(*MANAGER_ROLES))]
ChannelQuery = Annotated[str | None, Query(pattern="^(email|sms|push)$")]


def _actor(principal: Principal) -> Actor:
    return Actor(id=principal.user_id, label=principal.label)


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=SegmentRead,
    summary="Create a segment from filter rules",
    responses={422: {"description": "Rules are not valid"}},
)
async def create_segment(
    payload: SegmentCreate, session: SessionDep, principal: WriteDep
) -> SegmentRead:
    segment = await SegmentService(session).create(payload, _actor(principal))
    return SegmentRead.from_model(segment)


@router.get("", response_model=list[SegmentRead], summary="List segments")
async def list_segments(
    session: SessionDep,
    principal: PrincipalDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> list[SegmentRead]:
    segments = await SegmentService(session).list_segments(limit=limit)
    return [SegmentRead.from_model(segment) for segment in segments]


@router.post(
    "/preview",
    response_model=SegmentPreview,
    summary="Count and sample a rule set without saving it",
)
async def preview_segment(
    payload: SegmentPreviewRequest, session: SessionDep, principal: PrincipalDep
) -> SegmentPreview:
    count, sample = await SegmentService(session).preview(
        payload.rules.model_dump(), payload.channel, payload.sample_size
    )
    return SegmentPreview(channel=payload.channel, count=count, sample=sample)


@router.get("/{segment_id}", response_model=SegmentRead, summary="Get one segment")
async def get_segment(
    segment_id: uuid.UUID, session: SessionDep, principal: PrincipalDep
) -> SegmentRead:
    return SegmentRead.from_model(await SegmentService(session).get(segment_id))


@router.patch("/{segment_id}", response_model=SegmentRead, summary="Update a segment")
async def update_segment(
    segment_id: uuid.UUID, payload: SegmentUpdate, session: SessionDep, principal: WriteDep
) -> SegmentRead:
    segment = await SegmentService(session).update(segment_id, payload, _actor(principal))
    return SegmentRead.from_model(segment)


@router.delete(
    "/{segment_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a segment. Roles: admin, manager.",
)
async def delete_segment(
    segment_id: uuid.UUID, session: SessionDep, principal: ManagerDep
) -> Response:
    await SegmentService(session).delete(segment_id, _actor(principal))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/{segment_id}/count",
    response_model=SegmentCount,
    summary="Live member count. Optional channel counts only customers with granted consent.",
)
async def count_segment(
    segment_id: uuid.UUID,
    session: SessionDep,
    principal: PrincipalDep,
    channel: ChannelQuery = None,
) -> SegmentCount:
    count = await SegmentService(session).count(segment_id, channel)
    return SegmentCount(segment_id=segment_id, channel=channel, count=count)
