
"""Authentication service for the Marketing Operations POC."""

from __future__ import annotations

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import (
    AuthenticationError,
    ConflictError,
    ForbiddenError,
)
from app.core.security import (
    create_access_token,
    hash_password,
    verify_password,
)
from app.models.auth import User
from app.models.enums import Role
from app.repositories.auth_repo import UserRepository
from app.schemas.auth import LoginRequest, RegisterRequest


class AuthService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.users = UserRepository(session)

    async def register(
        self,
        payload: RegisterRequest,
        actor_role: str | None = None,
    ) -> User:
        """Register a user. The first user becomes admin."""

        is_first_user = await self.users.count() == 0

        if is_first_user:
            role = Role.ADMIN
        else:
            if actor_role != Role.ADMIN.value:
                raise ForbiddenError(
                    "Only an admin can create users.",
                    code="ADMIN_REQUIRED",
                )
            role = Role.MARKETER

        existing_user = await self.users.get_by_email(payload.email)

        if existing_user is not None:
            raise ConflictError(
                "This email is already registered.",
                code="EMAIL_CONFLICT",
            )

        user = User(
            email=payload.email,
            password_hash=await hash_password(payload.password),
            full_name=payload.full_name,
            role=role.value,
        )

        self.session.add(user)

        try:
            await self.session.commit()
        except IntegrityError as exc:
            await self.session.rollback()
            raise ConflictError(
                "This email is already registered.",
                code="EMAIL_CONFLICT",
            ) from exc

        await self.session.refresh(user)
        return user

    async def login(
        self,
        payload: LoginRequest,
    ) -> tuple[User, str, int]:
        """Authenticate a user and return an access token."""

        user = await self.users.get_by_email(payload.email)

        if (
            user is None
            or not user.is_active
            or not await verify_password(
                payload.password,
                user.password_hash,
            )
        ):
            raise AuthenticationError(
                "Email or password is not correct.",
                code="INVALID_CREDENTIALS",
            )

        access_token, expires_in = create_access_token(
            user.id,
            user.role,
        )

        return user, access_token, expires_in
