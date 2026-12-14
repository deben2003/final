from __future__ import annotations

from httpx import AsyncClient

CUSTOMERS = "/api/v1/customers"


async def test_anonymous_cannot_list_customers(client: AsyncClient) -> None:
    response = await client.get(CUSTOMERS)

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "NOT_AUTHENTICATED"


async def test_viewer_can_read_but_not_write(viewer_client: AsyncClient) -> None:
    assert (await viewer_client.get(CUSTOMERS)).status_code == 200

    created = await viewer_client.post(CUSTOMERS, json={"email": "read.only@example.com"})

    assert created.status_code == 403
    assert created.json()["error"]["code"] == "ROLE_REQUIRED"
    assert created.json()["error"]["details"]["required_roles"] == [
        "admin",
        "manager",
        "marketer",
    ]


async def test_marketer_can_create_and_update_but_not_delete(
    marketer_client: AsyncClient,
) -> None:
    created = await marketer_client.post(CUSTOMERS, json={"email": "mk@example.com"})
    assert created.status_code == 201, created.text
    customer_id = created.json()["id"]

    updated = await marketer_client.patch(f"{CUSTOMERS}/{customer_id}", json={"first_name": "M"})
    assert updated.status_code == 200

    deleted = await marketer_client.delete(f"{CUSTOMERS}/{customer_id}")
    assert deleted.status_code == 403


async def test_manager_can_delete(manager_client: AsyncClient) -> None:
    created = await manager_client.post(CUSTOMERS, json={"email": "mgr@example.com"})
    assert created.status_code == 201

    deleted = await manager_client.delete(f"{CUSTOMERS}/{created.json()['id']}")

    assert deleted.status_code == 204


async def test_only_manager_sees_deleted_customers(
    manager_client: AsyncClient, viewer_client: AsyncClient
) -> None:
    allowed = await manager_client.get(CUSTOMERS, params={"include_deleted": "true"})
    blocked = await viewer_client.get(CUSTOMERS, params={"include_deleted": "true"})

    assert allowed.status_code == 200
    assert blocked.status_code == 403
