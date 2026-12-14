"""Customer routes. Thin: parse, call the service, serialise."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response, status

from app.api.deps import SessionDep
from app.api.security import Principal, PrincipalDep, require_role
from app.core.errors import ForbiddenError
from app.models.enums import MANAGER_ROLES, WRITE_ROLES, SortOrder
from app.schemas.customer import (
    ChannelLiteral,
    ConsentLiteral,
    CustomerCreate,
    CustomerPage,
    CustomerRead,
    CustomerUpdate,
)
from app.services.audit import Actor
from app.services.customer_service import CustomerService

router = APIRouter(prefix="/customers", tags=["customers"])

WriteDep = Annotated[Principal, Depends(require_role(*WRITE_ROLES))]
ManagerDep = Annotated[Principal, Depends(require_role(*MANAGER_ROLES))]


def _actor(principal: Principal) -> Actor:
    return Actor(id=principal.user_id, label=principal.label)


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=CustomerRead,
    summary="Create a customer. Roles: admin, manager, marketer.",
    responses={
        401: {"description": "Not authenticated"},
        403: {"description": "Role not allowed"},
        409: {"description": "Email already used by a live customer"},
    },
)
async def create_customer(
    payload: CustomerCreate, session: SessionDep, principal: WriteDep
) -> CustomerRead:
    customer = await CustomerService(session).create(payload, actor=_actor(principal))
    return CustomerRead.from_model(customer)


@router.get("", response_model=CustomerPage, summary="List customers with keyset pagination")
async def list_customers(
    session: SessionDep,
    principal: PrincipalDep,
    q: Annotated[str | None, Query(max_length=100, description="Search email and name")] = None,
    tag: Annotated[list[str] | None, Query(description="Repeat to require every tag")] = None,
    channel: Annotated[ChannelLiteral | None, Query()] = None,
    consent: Annotated[ConsentLiteral | None, Query()] = None,
    include_deleted: Annotated[bool, Query()] = False,
    sort: Annotated[SortOrder, Query()] = SortOrder.NEWEST,
    cursor: Annotated[str | None, Query(description="next_cursor from the previous page")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> CustomerPage:
    if include_deleted and principal.role not in MANAGER_ROLES:
        raise ForbiddenError(
            "Only an admin or manager can list deleted customers.", code="ROLE_REQUIRED"
        )
    items, next_cursor, has_more = await CustomerService(session).list(
        q=q,
        tags=tag,
        channel=channel,
        consent_status=consent,
        include_deleted=include_deleted,
        sort=sort,
        cursor=cursor,
        limit=limit,
    )
    return CustomerPage(
        items=[CustomerRead.from_model(item) for item in items],
        next_cursor=next_cursor,
        has_more=has_more,
    )


@router.get(
    "/{customer_id}",
    response_model=CustomerRead,
    summary="Get one customer",
    responses={404: {"description": "Not found or deleted"}},
)
async def get_customer(
    customer_id: uuid.UUID, session: SessionDep, principal: PrincipalDep
) -> CustomerRead:
    customer = await CustomerService(session).get(customer_id)
    return CustomerRead.from_model(customer)


@router.patch(
    "/{customer_id}",
    response_model=CustomerRead,
    summary="Update a customer. Roles: admin, manager, marketer.",
    responses={404: {"description": "Not found"}, 409: {"description": "Email conflict"}},
)
async def update_customer(
    customer_id: uuid.UUID, payload: CustomerUpdate, session: SessionDep, principal: WriteDep
) -> CustomerRead:
    customer = await CustomerService(session).update(customer_id, payload, actor=_actor(principal))
    return CustomerRead.from_model(customer)


@router.delete(
    "/{customer_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Soft delete a customer. Roles: admin, manager.",
    responses={404: {"description": "Not found"}},
)
async def delete_customer(
    customer_id: uuid.UUID, session: SessionDep, principal: ManagerDep
) -> Response:
    await CustomerService(session).soft_delete(customer_id, actor=_actor(principal))
    return Response(status_code=status.HTTP_204_NO_CONTENT)
