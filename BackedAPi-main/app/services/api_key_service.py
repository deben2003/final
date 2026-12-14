"""API keys for system-to-system calls. Only a hash is stored."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ForbiddenError, NotFoundError, UnauthorizedError
from app.core.security import hash_api_key, new_api_key, same_digest
from app.models.auth import ApiKey, User
from app.models.enums import Role
from app.repositories.auth_repo import ApiKeyRepository, UserRepository


class ApiKeyService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.keys = ApiKeyRepository(session)
        self.users = UserRepository(session)

    async def create(
        self, *, name: str, owner: User, expires_in_days: int | None
    ) -> tuple[ApiKey, str]:
        plain, prefix, digest = new_api_key()
        api_key = ApiKey(
            id=uuid.uuid4(),
            user_id=owner.id,
            name=name,
            prefix=prefix,
            key_hash=digest,
            expires_at=(
                datetime.now(UTC) + timedelta(days=expires_in_days) if expires_in_days else None
            ),
        )
        self.session.add(api_key)
        await self.session.commit()
        await self.session.refresh(api_key)
        return api_key, plain

    async def list(self, *, owner_id: uuid.UUID, role: str) -> list[ApiKey]:
        return await self.keys.list_for_user(None if role == Role.ADMIN.value else owner_id)

    async def revoke(self, key_id: uuid.UUID, *, owner_id: uuid.UUID, role: str) -> None:
        api_key = await self.keys.get(key_id)
        if api_key is None:
            raise NotFoundError("API key not found.", code="API_KEY_NOT_FOUND")
        if role != Role.ADMIN.value and api_key.user_id != owner_id:
            raise ForbiddenError("This API key belongs to another user.", code="NOT_KEY_OWNER")
        if api_key.revoked_at is None:
            api_key.revoked_at = datetime.now(UTC)
            await self.session.commit()

    async def authenticate(self, presented: str) -> tuple[ApiKey, User]:
        prefix = presented[:12]
        api_key = await self.keys.get_by_prefix(prefix)
        if api_key is None or not same_digest(api_key.key_hash, hash_api_key(presented)):
            raise UnauthorizedError("API key is not valid.", code="INVALID_API_KEY")
        if api_key.revoked_at is not None:
            raise UnauthorizedError("API key was revoked.", code="API_KEY_REVOKED")
        if api_key.expires_at is not None and api_key.expires_at <= datetime.now(UTC):
            raise UnauthorizedError("API key has expired.", code="API_KEY_EXPIRED")

        user = await self.users.get(api_key.user_id)
        if user is None or not user.is_active:
            raise UnauthorizedError("This account is not active.", code="ACCOUNT_INACTIVE")

        api_key.last_used_at = datetime.now(UTC)
        await self.session.commit()
        return api_key, user
