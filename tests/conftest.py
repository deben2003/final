"""Shared fixtures: app, HTTP client, database session and authenticated clients."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.core.config import get_settings
from app.core.errors import AppError, ValidationFailedError
from app.core.security import create_access_token
from app.db.base import Base
from app.db.session import get_session
from app.main import create_app
from app.models.auth import User


def _test_database_url() -> str:
    return os.getenv("TEST_DATABASE_URL") or get_settings().test_database_url


@pytest.fixture
async def db_session() -> AsyncIterator[AsyncSession]:
    """Session on the test database, wrapped in a transaction that rolls back.

    Service calls commit into a savepoint, so nothing survives the test.
    Skips the test when Postgres is not reachable.
    """
    engine = create_async_engine(_test_database_url())
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        connection = await engine.connect()
    except (OSError, SQLAlchemyError) as exc:
        await engine.dispose()
        pytest.skip(f"Test database is not reachable: {exc}")

    transaction = await connection.begin()
    session = AsyncSession(
        bind=connection, expire_on_commit=False, join_transaction_mode="create_savepoint"
    )
    try:
        yield session
    finally:
        await session.close()
        await transaction.rollback()
        await connection.close()
        await engine.dispose()


@pytest.fixture
def app():
    """App plus probe routes used to test the error envelope."""
    application = create_app()

    @application.get("/__probe__/app-error", include_in_schema=False)
    async def _app_error() -> None:
        raise AppError("Teapot is not implemented.", code="TEAPOT", status_code=418)

    @application.get("/__probe__/invalid", include_in_schema=False)
    async def _invalid() -> None:
        raise ValidationFailedError("Bad input.", details=[{"field": "email", "message": "bad"}])

    return application


@pytest.fixture
async def client(app) -> AsyncIterator[AsyncClient]:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as http_client:
        yield http_client


async def _make_user(db_session: AsyncSession, email: str, role: str) -> User:
    user = User(
        email=email,
        password_hash="not-used-by-token-auth",
        full_name=f"{role.title()} User",
        role=role,
    )
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    return user


@pytest.fixture
async def admin_user(db_session: AsyncSession) -> User:
    return await _make_user(db_session, "admin@test.local", "admin")


@pytest.fixture
async def viewer_user(db_session: AsyncSession) -> User:
    return await _make_user(db_session, "viewer@test.local", "viewer")


@pytest.fixture
async def marketer_user(db_session: AsyncSession) -> User:
    return await _make_user(db_session, "marketer@test.local", "marketer")


@pytest.fixture
async def manager_user(db_session: AsyncSession) -> User:
    return await _make_user(db_session, "manager@test.local", "manager")


def token_for(user: User) -> str:
    token, _ = create_access_token(user.id, user.role)
    return token


def _headers(user: User) -> dict[str, str]:
    return {"Authorization": f"Bearer {token_for(user)}"}


@pytest.fixture
async def anon_client(app, db_session: AsyncSession) -> AsyncIterator[AsyncClient]:
    """No auth header, on the rolled-back session. For login and API key calls."""

    async def override_get_session() -> AsyncIterator[AsyncSession]:
        yield db_session

    app.dependency_overrides[get_session] = override_get_session
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as http_client:
        yield http_client
    app.dependency_overrides.clear()


@pytest.fixture
async def db_client(app, db_session: AsyncSession, admin_user: User) -> AsyncIterator[AsyncClient]:
    """Authenticated as admin, on the rolled-back session."""

    async def override_get_session() -> AsyncIterator[AsyncSession]:
        yield db_session

    app.dependency_overrides[get_session] = override_get_session
    transport = ASGITransport(app=app)
    async with AsyncClient(
        transport=transport, base_url="http://test", headers=_headers(admin_user)
    ) as http_client:
        yield http_client
    app.dependency_overrides.clear()


@pytest.fixture
async def viewer_client(
    app, db_session: AsyncSession, viewer_user: User
) -> AsyncIterator[AsyncClient]:
    async def override_get_session() -> AsyncIterator[AsyncSession]:
        yield db_session

    app.dependency_overrides[get_session] = override_get_session
    transport = ASGITransport(app=app)
    async with AsyncClient(
        transport=transport, base_url="http://test", headers=_headers(viewer_user)
    ) as http_client:
        yield http_client
    app.dependency_overrides.clear()


@pytest.fixture
async def marketer_client(
    app, db_session: AsyncSession, marketer_user: User
) -> AsyncIterator[AsyncClient]:
    async def override_get_session() -> AsyncIterator[AsyncSession]:
        yield db_session

    app.dependency_overrides[get_session] = override_get_session
    transport = ASGITransport(app=app)
    async with AsyncClient(
        transport=transport, base_url="http://test", headers=_headers(marketer_user)
    ) as http_client:
        yield http_client
    app.dependency_overrides.clear()


@pytest.fixture
async def manager_client(
    app, db_session: AsyncSession, manager_user: User
) -> AsyncIterator[AsyncClient]:
    async def override_get_session() -> AsyncIterator[AsyncSession]:
        yield db_session

    app.dependency_overrides[get_session] = override_get_session
    transport = ASGITransport(app=app)
    async with AsyncClient(
        transport=transport, base_url="http://test", headers=_headers(manager_user)
    ) as http_client:
        yield http_client
    app.dependency_overrides.clear()
