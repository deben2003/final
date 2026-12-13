
"""Simple authentication routes: register, login, and me."""

from __future__ import annotations

from fastapi import APIRouter, status

from app.api.deps import SessionDep
from app.api.security import OptionalPrincipalDep, PrincipalDep
from app.core.errors import UnauthorizedError
from app.models.enums import Role
from app.repositories.auth_repo import UserRepository
from app.schemas.auth import (
    LoginRequest,
    MeRead,
    RegisterRequest,
    TokenResponse,
    UserRead,
)
from app.services.auth_service import AuthService

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post(
    "/register",
    status_code=status.HTTP_201_CREATED,
    response_model=UserRead,
)
async def register(
    payload: RegisterRequest,
    session: SessionDep,
    principal: OptionalPrincipalDep,
) -> UserRead:
    actor_role = principal.role.value if principal else None

    user = await AuthService(session).register(payload, actor_role)

    return UserRead.from_model(user)


@router.post(
    "/login",
    response_model=TokenResponse,
)
async def login(
    payload: LoginRequest,
    session: SessionDep,
) -> TokenResponse:
    _, access_token, expires_in = await AuthService(session).login(payload)

    return TokenResponse(
        access_token=access_token,
        token_type="bearer",
        expires_in=expires_in,
    )


@router.get("/me", response_model=MeRead)
async def me(
    session: SessionDep,
    principal: PrincipalDep,
) -> MeRead:
    user = await UserRepository(session).get(principal.user_id)

    if user is None:
        raise UnauthorizedError(
            "This account is not active.",
            code="ACCOUNT_INACTIVE",
        )

    return MeRead(
        id=user.id,
        email=user.email,
        full_name=user.full_name,
        role=Role(user.role),
    )
    