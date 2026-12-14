"""Authentication service for the Marketing Operations POC."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import (
    AuthenticationError,
    ConflictError,
    ForbiddenError,
    UnauthorizedError,
)
from app.core.security import (
    create_access_token,
    hash_password,
    hash_refresh_token,
    new_refresh_token,
    verify_password,
)
from app.models.auth import RefreshToken, User
from app.models.enums import Role
from app.repositories.auth_repo import RefreshTokenRepository, UserRepository
from app.schemas.auth import LoginRequest, RegisterRequest


class AuthService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.users = UserRepository(session)
        self.refresh_tokens = RefreshTokenRepository(session)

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
    ) -> tuple[User, str, int, str]:
        """Authenticate a user and return an access token and a refresh token."""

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
        refresh_token, _ = await self._issue_refresh_token(user)

        user.last_login_at = datetime.now(UTC)
        await self.session.commit()

        return user, access_token, expires_in, refresh_token

    async def refresh(self, presented: str) -> tuple[User, str, int, str]:
        """Rotate a refresh token. Reuse of a rotated token revokes the whole family."""

        now = datetime.now(UTC)
        row = await self.refresh_tokens.get_by_hash(hash_refresh_token(presented))

        if row is None:
            raise UnauthorizedError(
                "Refresh token is not valid.",
                code="INVALID_REFRESH_TOKEN",
            )

        if row.revoked_at is not None:
            if row.revoked_reason == "rotated":
                # The token was already used. Someone holds two copies, so we
                # cannot tell who is the attacker and sign everybody out.
                await self.refresh_tokens.revoke_all_for_user(
                    row.user_id, reason="reuse", revoked_at=now
                )
                await self.session.commit()
                raise UnauthorizedError(
                    "This refresh token was already used.",
                    code="REFRESH_REUSE",
                )
            raise UnauthorizedError(
                "Refresh token is not valid.",
                code="INVALID_REFRESH_TOKEN",
            )

        if row.expires_at <= now:
            raise UnauthorizedError(
                "Refresh token has expired.",
                code="INVALID_REFRESH_TOKEN",
            )

        user = await self.users.get(row.user_id)
        if user is None or not user.is_active:
            raise UnauthorizedError(
                "This account is not active.",
                code="ACCOUNT_INACTIVE",
            )

        new_token, new_row = await self._issue_refresh_token(user)
        row.revoked_at = now
        row.revoked_reason = "rotated"
        row.rotated_to = new_row.id
        await self.session.commit()

        access_token, expires_in = create_access_token(user.id, user.role)
        return user, access_token, expires_in, new_token

    async def logout(self, presented: str) -> None:
        """Revoke one refresh token. Idempotent."""

        row = await self.refresh_tokens.get_by_hash(hash_refresh_token(presented))
        if row is not None and row.revoked_at is None:
            row.revoked_at = datetime.now(UTC)
            row.revoked_reason = "logout"
            await self.session.commit()

    async def _issue_refresh_token(self, user: User) -> tuple[str, RefreshToken]:
        settings = get_settings()
        plain = new_refresh_token()
        token = RefreshToken(
            user_id=user.id,
            token_hash=hash_refresh_token(plain),
            expires_at=datetime.now(UTC) + timedelta(days=settings.refresh_token_ttl_days),
        )
        self.session.add(token)
        await self.session.flush()
        return plain, token
