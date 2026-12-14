"""JWT authentication dependencies and role guards."""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends
from fastapi.security import APIKeyHeader, HTTPAuthorizationCredentials, HTTPBearer

from app.api.deps import SessionDep
from app.core.errors import ForbiddenError, UnauthorizedError
from app.core.security import decode_access_token
from app.models.enums import Role
from app.repositories.auth_repo import UserRepository
from app.services.api_key_service import ApiKeyService

bearer_scheme = HTTPBearer(
    auto_error=False,
    description="JWT access token",
)

api_key_scheme = APIKeyHeader(
    name="X-API-Key",
    auto_error=False,
    description="System-to-system API key",
)


@dataclass(frozen=True)
class Principal:
    user_id: uuid.UUID
    role: Role
    email: str
    label: str


async def get_principal(
    session: SessionDep,
    credentials: Annotated[
        HTTPAuthorizationCredentials | None,
        Depends(bearer_scheme),
    ] = None,
    api_key: Annotated[str | None, Depends(api_key_scheme)] = None,
) -> Principal:
    """Authenticate from an X-API-Key header, else from a JWT access token."""

    if api_key:
        key, owner = await ApiKeyService(session).authenticate(api_key)
        return Principal(
            user_id=owner.id,
            role=Role(owner.role),
            email=owner.email,
            label=f"api-key:{key.name}"[:100],
        )

    if credentials is None or credentials.scheme.lower() != "bearer":
        raise UnauthorizedError(
            "Authentication is required.",
            code="NOT_AUTHENTICATED",
        )

    payload = decode_access_token(credentials.credentials)

    try:
        user_id = uuid.UUID(str(payload["sub"]))
    except (ValueError, KeyError) as exc:
        raise UnauthorizedError(
            "Access token is not valid.",
            code="INVALID_TOKEN",
        ) from exc

    user = await UserRepository(session).get(user_id)

    if user is None or not user.is_active:
        raise UnauthorizedError(
            "This account is not active.",
            code="ACCOUNT_INACTIVE",
        )

    return Principal(
        user_id=user.id,
        role=Role(user.role),
        email=user.email,
        label=user.email[:100],
    )


async def get_optional_principal(
    session: SessionDep,
    credentials: Annotated[
        HTTPAuthorizationCredentials | None,
        Depends(bearer_scheme),
    ] = None,
) -> Principal | None:
    """Return the authenticated user, or None if no valid credentials exist."""

    if credentials is None or credentials.scheme.lower() != "bearer":
        return None

    try:
        return await get_principal(session, credentials)
    except UnauthorizedError:
        return None


PrincipalDep = Annotated[Principal, Depends(get_principal)]

OptionalPrincipalDep = Annotated[
    Principal | None,
    Depends(get_optional_principal),
]


def require_role(
    *roles: Role,
) -> Callable[..., Awaitable[Principal]]:
    """Create a dependency that checks the user's role."""

    async def guard(principal: PrincipalDep) -> Principal:
        if principal.role not in roles:
            allowed = ", ".join(role.value for role in roles)

            raise ForbiddenError(
                f"This action needs one of these roles: {allowed}.",
                code="ROLE_REQUIRED",
                details={
                    "required_roles": [role.value for role in roles],
                },
            )

        return principal

    return guard
