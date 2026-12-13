"""Webhook routes: the provider callback and the processing step."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Header, Path, Query, Request, status

from app.api.deps import SessionDep
from app.api.security import Principal, PrincipalDep, require_role
from app.models.enums import MANAGER_ROLES
from app.schemas.webhook import (
    WebhookEventRead,
    WebhookProcessResult,
    WebhookReceipt,
)
from app.services.webhook_service import WebhookService

router = APIRouter(prefix="/webhooks", tags=["webhooks"])

ManagerDep = Annotated[Principal, Depends(require_role(*MANAGER_ROLES))]
ProviderPath = Annotated[str, Path(pattern="^[a-z0-9_-]{1,40}$")]


@router.post(
    "/process",
    response_model=WebhookProcessResult,
    summary="Apply stored callbacks in order of receipt. Roles: admin, manager.",
)
async def process_webhooks(
    session: SessionDep,
    principal: ManagerDep,
    limit: Annotated[int, Query(ge=1, le=1000)] = 100,
) -> WebhookProcessResult:
    result = await WebhookService(session).process_pending(limit=limit)
    return WebhookProcessResult(
        applied=result.applied,
        ignored=result.ignored,
        unknown=result.unknown,
        unsubscribed=result.unsubscribed,
    )


@router.get(
    "",
    response_model=list[WebhookEventRead],
    summary="Recently received callbacks and what happened to them",
)
async def list_webhooks(
    session: SessionDep,
    principal: PrincipalDep,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[WebhookEventRead]:
    rows = await WebhookService(session).list_events(limit=limit)
    return [WebhookEventRead.from_model(row) for row in rows]


@router.post(
    "/{provider}",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=WebhookReceipt,
    summary="Receive one provider callback. Signed with HMAC-SHA256.",
    responses={
        401: {"description": "Missing or wrong signature"},
        422: {"description": "The body is not a valid callback"},
    },
)
async def receive_webhook(
    provider: ProviderPath,
    request: Request,
    session: SessionDep,
    x_signature: Annotated[str | None, Header(alias="X-Signature")] = None,
) -> WebhookReceipt:
    body = await request.body()
    event_id, duplicate = await WebhookService(session).receive(
        provider=provider, body=body, signature=x_signature
    )
    return WebhookReceipt(received=True, event_id=event_id, duplicate=duplicate)
