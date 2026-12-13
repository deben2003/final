"""Domain event routes: read the outbox, drain it."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.api.deps import SessionDep
from app.api.security import Principal, PrincipalDep, require_role
from app.models.enums import MANAGER_ROLES
from app.schemas.event import DomainEventList, DomainEventRead, DrainResult
from app.services.event_service import EventService

router = APIRouter(prefix="/events", tags=["events"])

ManagerDep = Annotated[Principal, Depends(require_role(*MANAGER_ROLES))]
StatusQuery = Annotated[str | None, Query(alias="status", pattern="^(pending|dispatched|failed)$")]


@router.get("", response_model=DomainEventList, summary="List domain events, newest first")
async def list_events(
    session: SessionDep,
    principal: PrincipalDep,
    status_filter: StatusQuery = None,
    kind: Annotated[str | None, Query(max_length=64)] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> DomainEventList:
    rows, counts = await EventService(session).list_events(
        status=status_filter, kind=kind, limit=limit
    )
    return DomainEventList(items=[DomainEventRead.from_model(row) for row in rows], counts=counts)


@router.post(
    "/drain",
    response_model=DrainResult,
    summary="Mark pending events dispatched. Roles: admin, manager.",
)
async def drain_events(
    session: SessionDep,
    principal: ManagerDep,
    limit: Annotated[int, Query(ge=1, le=1000)] = 100,
) -> DrainResult:
    drained = await EventService(session).drain(limit=limit)
    return DrainResult(drained=drained)
