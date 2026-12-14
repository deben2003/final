"""Authentication routes: register, login, refresh, logout, me."""

from __future__ import annotations

from fastapi import APIRouter, Request, Response, status

from app.api.deps import SessionDep
from app.api.security import OptionalPrincipalDep, PrincipalDep
from app.core.config import get_settings
from app.core.errors import RateLimitedError, UnauthorizedError
from app.models.enums import Role
from app.repositories.auth_repo import UserRepository
from app.repositories.rate_limit_repo import RateLimiter
from app.schemas.auth import (
    LoginRequest,
    LogoutRequest,
    MeRead,
    RefreshRequest,
    RegisterRequest,
    TokenResponse,
    UserRead,
)
from app.services.auth_service import AuthService

router = APIRouter(prefix="/auth", tags=["auth"])


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


async def _enforce_rate_limit(session: SessionDep, bucket_key: str) -> None:
    settings = get_settings()
    count, retry_after = await RateLimiter(session).hit(
        bucket_key, window_seconds=settings.login_rate_window_seconds
    )
    if count > settings.login_rate_limit:
        raise RateLimitedError(
            "Too many attempts. Try again later.",
            code="RATE_LIMITED",
            details={"retry_after_seconds": max(retry_after, 0)},
        )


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
    request: Request,
) -> TokenResponse:
    await _enforce_rate_limit(session, f"login:{_client_ip(request)}:{payload.email}")

    _, access_token, expires_in, refresh_token = await AuthService(session).login(payload)

    return TokenResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        token_type="bearer",
        expires_in=expires_in,
    )


@router.post(
    "/refresh",
    response_model=TokenResponse,
)
async def refresh(
    payload: RefreshRequest,
    session: SessionDep,
    request: Request,
) -> TokenResponse:
    await _enforce_rate_limit(session, f"refresh:{_client_ip(request)}")

    _, access_token, expires_in, refresh_token = await AuthService(session).refresh(
        payload.refresh_token
    )

    return TokenResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        token_type="bearer",
        expires_in=expires_in,
    )


@router.post(
    "/logout",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def logout(payload: LogoutRequest, session: SessionDep) -> Response:
    await AuthService(session).logout(payload.refresh_token)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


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
