"""Password hashing and JWT access-token handling."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import uuid
from datetime import UTC, datetime, timedelta

import jwt
from anyio import to_thread
from argon2 import PasswordHasher
from argon2.exceptions import (
    InvalidHashError,
    VerificationError,
    VerifyMismatchError,
)

from app.core.config import get_settings
from app.core.errors import UnauthorizedError

_hasher = PasswordHasher()


async def hash_password(password: str) -> str:
    """Hash a password using Argon2 in a worker thread."""
    return await to_thread.run_sync(_hasher.hash, password)


async def verify_password(password: str, password_hash: str) -> bool:
    """Verify a password against its stored Argon2 hash."""

    def _verify() -> bool:
        try:
            return _hasher.verify(password_hash, password)
        except (VerifyMismatchError, VerificationError, InvalidHashError):
            return False

    return await to_thread.run_sync(_verify)


def create_access_token(
    user_id: uuid.UUID,
    role: str,
    *,
    ttl_minutes: int | None = None,
) -> tuple[str, int]:
    """Create a signed JWT access token."""
    settings = get_settings()

    ttl = ttl_minutes if ttl_minutes is not None else settings.access_token_ttl_minutes

    now = datetime.now(UTC)

    payload = {
        "sub": str(user_id),
        "role": role,
        "type": "access",
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=ttl)).timestamp()),
    }

    token = jwt.encode(
        payload,
        settings.jwt_secret,
        algorithm=settings.jwt_algorithm,
    )

    return token, ttl * 60


def decode_access_token(token: str) -> dict[str, object]:
    """Decode and validate a JWT access token."""
    settings = get_settings()

    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret,
            algorithms=[settings.jwt_algorithm],
            options={"require": ["exp", "sub"]},
        )
    except jwt.PyJWTError as exc:
        raise UnauthorizedError(
            "Access token is not valid.",
            code="INVALID_TOKEN",
        ) from exc

    if payload.get("type") != "access":
        raise UnauthorizedError(
            "Access token is not valid.",
            code="INVALID_TOKEN",
        )

    return payload


API_KEY_PREFIX = "mops_"
API_KEY_BYTES = 32


def hash_api_key(presented: str) -> str:
    """Hash a presented API key, pepper included. Stored, never the raw key."""
    settings = get_settings()
    return hashlib.sha256((settings.api_key_pepper + presented).encode()).hexdigest()


def same_digest(stored: str, computed: str) -> bool:
    """Constant-time comparison of two hex digests."""
    return hmac.compare_digest(stored, computed)


def new_api_key() -> tuple[str, str, str]:
    """Mint an API key. Returns (plain, prefix, hash). Only the plain is returned once."""
    plain = API_KEY_PREFIX + secrets.token_urlsafe(API_KEY_BYTES)
    return plain, plain[:12], hash_api_key(plain)


REFRESH_TOKEN_BYTES = 32


def new_refresh_token() -> str:
    """Mint an opaque refresh token. Only the hash is stored."""
    return secrets.token_urlsafe(REFRESH_TOKEN_BYTES)


def hash_refresh_token(presented: str) -> str:
    """Hash a refresh token for storage and lookup."""
    return hashlib.sha256(presented.encode()).hexdigest()
