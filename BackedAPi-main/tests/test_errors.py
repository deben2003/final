from __future__ import annotations

from httpx import AsyncClient
from pydantic import BaseModel


class Payload(BaseModel):
    email: str
    age: int


async def test_unknown_route_uses_error_envelope(client: AsyncClient) -> None:
    response = await client.get("/does-not-exist", headers={"X-Request-ID": "req-1"})

    assert response.status_code == 404
    error = response.json()["error"]
    assert error["code"] == "NOT_FOUND"
    assert error["request_id"] == "req-1"
    assert error["message"]


async def test_app_error_keeps_status_and_code(client: AsyncClient) -> None:
    response = await client.get("/__probe__/app-error")

    assert response.status_code == 418
    error = response.json()["error"]
    assert error["code"] == "TEAPOT"
    assert error["message"] == "Teapot is not implemented."
    assert error["request_id"] == response.headers["X-Request-ID"]


async def test_app_error_can_carry_details(client: AsyncClient) -> None:
    response = await client.get("/__probe__/invalid")

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "VALIDATION_ERROR"
    assert error["details"] == [{"field": "email", "message": "bad"}]


async def test_validation_error_reports_fields(app, client: AsyncClient) -> None:
    @app.post("/__probe__/body", include_in_schema=False)
    async def _body(payload: Payload) -> dict[str, str]:
        return {"email": payload.email}

    response = await client.post("/__probe__/body", json={"email": "a@b.c", "age": "old"})

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "VALIDATION_ERROR"
    assert error["details"][0]["field"] == "age"
