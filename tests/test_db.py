from __future__ import annotations

from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_session


async def test_session_can_query(db_session: AsyncSession) -> None:
    result = await db_session.execute(text("SELECT 1"))
    assert result.scalar_one() == 1


async def test_ready_endpoint_reports_database(db_client: AsyncClient) -> None:
    response = await db_client.get("/health/ready")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "ok"}


async def test_ready_endpoint_returns_503_when_database_is_down(app) -> None:
    from sqlalchemy.exc import OperationalError

    class BrokenSession:
        async def execute(self, *args, **kwargs):
            raise OperationalError("SELECT 1", {}, ConnectionRefusedError(61, "refused"))

    async def broken_session():
        yield BrokenSession()

    app.dependency_overrides[get_session] = broken_session
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as http_client:
        response = await http_client.get("/health/ready")

    assert response.status_code == 503
    assert response.json()["database"] == "unavailable"
