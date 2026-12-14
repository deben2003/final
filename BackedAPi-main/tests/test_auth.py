from __future__ import annotations

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.auth import User
from tests.conftest import token_for

REGISTER = "/api/v1/auth/register"
LOGIN = "/api/v1/auth/login"
REFRESH = "/api/v1/auth/refresh"
LOGOUT = "/api/v1/auth/logout"
ME = "/api/v1/auth/me"
CUSTOMERS = "/api/v1/customers"
API_KEYS = "/api/v1/api-keys"

PASSWORD = "correct-horse-battery-staple"


async def register(
    anon_client: AsyncClient, email: str = "first@example.com", **extra: object
) -> dict:
    body: dict[str, object] = {
        "email": email,
        "password": PASSWORD,
        "full_name": "First User",
    }
    body.update(extra)
    response = await anon_client.post(REGISTER, json=body)
    assert response.status_code == 201, response.text
    return response.json()


async def login(
    anon_client: AsyncClient, email: str = "first@example.com", password: str = PASSWORD
):
    return await anon_client.post(LOGIN, json={"email": email, "password": password})


async def test_first_user_becomes_admin(anon_client: AsyncClient) -> None:
    body = await register(anon_client)

    assert body["role"] == "admin"
    assert body["is_active"] is True
    assert "password" not in body and "password_hash" not in body


async def test_later_registration_needs_admin(anon_client: AsyncClient) -> None:
    await register(anon_client)

    response = await anon_client.post(
        REGISTER,
        json={"email": "second@example.com", "password": PASSWORD, "full_name": "Second"},
    )

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "ADMIN_REQUIRED"


async def test_admin_can_register_a_marketer(anon_client: AsyncClient, admin_user: User) -> None:
    response = await anon_client.post(
        REGISTER,
        json={
            "email": "new.marketer@example.com",
            "password": PASSWORD,
            "full_name": "New Marketer",
            "role": "marketer",
        },
        headers={"Authorization": f"Bearer {token_for(admin_user)}"},
    )

    assert response.status_code == 201, response.text
    assert response.json()["role"] == "marketer"


async def test_duplicate_registration_returns_409(
    anon_client: AsyncClient, admin_user: User
) -> None:
    headers = {"Authorization": f"Bearer {token_for(admin_user)}"}
    body = {"email": "dup@example.com", "password": PASSWORD, "full_name": "Dup"}
    assert (await anon_client.post(REGISTER, json=body, headers=headers)).status_code == 201

    again = await anon_client.post(REGISTER, json=body, headers=headers)

    assert again.status_code == 409
    assert again.json()["error"]["code"] == "EMAIL_CONFLICT"


async def test_login_returns_tokens_and_me_works(anon_client: AsyncClient) -> None:
    await register(anon_client)

    response = await login(anon_client)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["token_type"] == "bearer"
    assert body["expires_in"] == 900
    assert body["access_token"] and body["refresh_token"]

    me = await anon_client.get(ME, headers={"Authorization": f"Bearer {body['access_token']}"})
    assert me.status_code == 200
    assert me.json()["email"] == "first@example.com"
    assert me.json()["role"] == "admin"


async def test_login_with_wrong_password_returns_401(anon_client: AsyncClient) -> None:
    await register(anon_client)

    response = await login(anon_client, password="wrong-password-123")

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "INVALID_CREDENTIALS"


async def test_missing_token_returns_401(anon_client: AsyncClient) -> None:
    response = await anon_client.get(CUSTOMERS)

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "NOT_AUTHENTICATED"


async def test_garbage_token_returns_401(anon_client: AsyncClient) -> None:
    response = await anon_client.get(ME, headers={"Authorization": "Bearer not.a.token"})

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "INVALID_TOKEN"


async def test_password_is_hashed_not_stored_plain(
    anon_client: AsyncClient, db_session: AsyncSession
) -> None:
    await register(anon_client)

    from sqlalchemy import select

    user = await db_session.scalar(select(User).where(User.email == "first@example.com"))
    assert user is not None
    assert user.password_hash.startswith("$argon2")
    assert PASSWORD not in user.password_hash


async def test_refresh_rotates_and_reuse_kills_the_family(anon_client: AsyncClient) -> None:
    await register(anon_client)
    first = (await login(anon_client)).json()

    rotated = await anon_client.post(REFRESH, json={"refresh_token": first["refresh_token"]})
    assert rotated.status_code == 200, rotated.text
    second = rotated.json()
    assert second["refresh_token"] != first["refresh_token"]

    reuse = await anon_client.post(REFRESH, json={"refresh_token": first["refresh_token"]})
    assert reuse.status_code == 401
    assert reuse.json()["error"]["code"] == "REFRESH_REUSE"

    after_reuse = await anon_client.post(REFRESH, json={"refresh_token": second["refresh_token"]})
    assert after_reuse.status_code == 401


async def test_logout_revokes_refresh_token(anon_client: AsyncClient) -> None:
    await register(anon_client)
    tokens = (await login(anon_client)).json()

    assert (
        await anon_client.post(LOGOUT, json={"refresh_token": tokens["refresh_token"]})
    ).status_code == 204

    response = await anon_client.post(REFRESH, json={"refresh_token": tokens["refresh_token"]})
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "INVALID_REFRESH_TOKEN"


@pytest.fixture
def frozen_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pin the rate limit window so a test cannot straddle a boundary."""
    monkeypatch.setattr("app.repositories.rate_limit_repo.time.time", lambda: 1_800_000_000.0)


async def test_login_is_rate_limited(anon_client: AsyncClient, frozen_clock: None) -> None:
    await register(anon_client)
    for attempt in range(5):
        response = await login(anon_client, password="wrong-password-123")
        assert response.status_code == 401, attempt

    blocked = await login(anon_client, password="wrong-password-123")

    assert blocked.status_code == 429
    error = blocked.json()["error"]
    assert error["code"] == "RATE_LIMITED"
    assert error["details"]["retry_after_seconds"] >= 0


async def test_correct_password_is_blocked_after_limit(
    anon_client: AsyncClient, frozen_clock: None
) -> None:
    await register(anon_client)
    for _ in range(5):
        await login(anon_client, password="wrong-password-123")

    response = await login(anon_client)

    assert response.status_code == 429


async def test_api_key_authenticates_and_can_be_revoked(
    anon_client: AsyncClient, admin_user: User
) -> None:
    headers = {"Authorization": f"Bearer {token_for(admin_user)}"}
    created = await anon_client.post(API_KEYS, json={"name": "zapier"}, headers=headers)
    assert created.status_code == 201, created.text
    key = created.json()["key"]
    assert key.startswith("mops_")

    listing = await anon_client.get(API_KEYS, headers=headers)
    assert listing.status_code == 200
    assert "key" not in listing.json()[0]

    ok = await anon_client.get(CUSTOMERS, headers={"X-API-Key": key})
    assert ok.status_code == 200

    revoked = await anon_client.delete(f"{API_KEYS}/{created.json()['id']}", headers=headers)
    assert revoked.status_code == 204

    blocked = await anon_client.get(CUSTOMERS, headers={"X-API-Key": key})
    assert blocked.status_code == 401
    assert blocked.json()["error"]["code"] == "API_KEY_REVOKED"


async def test_bad_api_key_returns_401(anon_client: AsyncClient) -> None:
    response = await anon_client.get(CUSTOMERS, headers={"X-API-Key": "mops_not-a-real-key"})

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "INVALID_API_KEY"


@pytest.mark.parametrize("role", ["viewer", "marketer"])
async def test_non_manager_roles_cannot_issue_api_keys(anon_client: AsyncClient, role: str) -> None:
    await register(anon_client)
    tokens = (await login(anon_client)).json()
    await anon_client.post(
        REGISTER,
        json={
            "email": f"{role}@example.com",
            "password": PASSWORD,
            "full_name": role.title(),
            "role": role,
        },
        headers={"Authorization": f"Bearer {tokens['access_token']}"},
    )
    login_response = await login(anon_client, email=f"{role}@example.com")
    assert login_response.status_code == 200, login_response.text
    token = login_response.json()["access_token"]

    response = await anon_client.post(
        API_KEYS, json={"name": "nope"}, headers={"Authorization": f"Bearer {token}"}
    )

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "ROLE_REQUIRED"
