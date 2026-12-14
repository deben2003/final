"""API key routes. Issue is limited to admin and manager."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, status

from app.api.deps import SessionDep
from app.api.security import Principal, PrincipalDep, require_role
from app.core.errors import UnauthorizedError
from app.models.enums import Role
from app.repositories.auth_repo import UserRepository
from app.schemas.auth import ApiKeyCreate, ApiKeyCreated, ApiKeyRead
from app.services.api_key_service import ApiKeyService

router = APIRouter(prefix="/api-keys", tags=["api-keys"])

IssuerDep = Annotated[Principal, Depends(require_role(Role.ADMIN, Role.MANAGER))]


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=ApiKeyCreated,
    summary="Create an API key. The key is shown only in this response.",
)
async def create_api_key(
    payload: ApiKeyCreate, session: SessionDep, principal: IssuerDep
) -> ApiKeyCreated:
    owner = await UserRepository(session).get(principal.user_id)
    if owner is None:
        raise UnauthorizedError("This account is not active.", code="ACCOUNT_INACTIVE")
    api_key, plain = await ApiKeyService(session).create(
        name=payload.name, owner=owner, expires_in_days=payload.expires_in_days
    )
    return ApiKeyCreated(
        id=api_key.id,
        name=api_key.name,
        prefix=api_key.prefix,
        key=plain,
        expires_at=api_key.expires_at,
    )


@router.get("", response_model=list[ApiKeyRead], summary="List API keys (no secrets)")
async def list_api_keys(session: SessionDep, principal: PrincipalDep) -> list[ApiKeyRead]:
    keys = await ApiKeyService(session).list(owner_id=principal.user_id, role=principal.role.value)
    return [ApiKeyRead.from_model(key) for key in keys]


@router.delete(
    "/{key_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Revoke an API key",
)
async def revoke_api_key(key_id: uuid.UUID, session: SessionDep, principal: PrincipalDep) -> None:
    await ApiKeyService(session).revoke(
        key_id, owner_id=principal.user_id, role=principal.role.value
    )
