
"""Message routes: list campaign messages and retrieve message details."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Query

from app.api.deps import SessionDep
from app.api.security import PrincipalDep
from app.schemas.message import MessageList, MessageRead
from app.services.message_service import MessageService

router = APIRouter(tags=["messages"])


@router.get(
    "/campaigns/{campaign_id}/messages",
    response_model=MessageList,
    summary="List messages for a campaign",
)
async def list_campaign_messages(
    campaign_id: uuid.UUID,
    session: SessionDep,
    principal: PrincipalDep,
    status_filter: Annotated[
        str | None,
        Query(pattern="^(queued|sent|failed|skipped)$"),
    ] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> MessageList:
    items, total, counts = await MessageService(session).list_for_campaign(
        campaign_id,
        status=status_filter,
        limit=limit,
        offset=offset,
    )

    return MessageList(
        items=[MessageRead.from_model(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
        counts=counts,
    )


@router.get(
    "/messages/{message_id}",
    response_model=MessageRead,
    summary="Get one message",
)
async def get_message(
    message_id: uuid.UUID,
    session: SessionDep,
    principal: PrincipalDep,
) -> MessageRead:
    message = await MessageService(session).get(message_id)
    return MessageRead.from_model(message)
