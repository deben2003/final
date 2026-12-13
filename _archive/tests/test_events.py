from __future__ import annotations

from typing import Any

from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

EVENTS = "/api/v1/events"
CUSTOMERS = "/api/v1/customers"


async def create_customer(client: AsyncClient, email: str) -> dict[str, Any]:
    response = await client.post(
        CUSTOMERS,
        json={
            "email": email,
            "first_name": "Eve",
            "consents": [{"channel": "email", "status": "granted"}],
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


async def signed_up_events(client: AsyncClient) -> list[dict[str, Any]]:
    response = await client.get(EVENTS, params={"kind": "customer.signed_up"})
    assert response.status_code == 200, response.text
    return response.json()["items"]


async def test_signup_event_is_written_with_the_customer(
    db_client: AsyncClient, db_session: AsyncSession
) -> None:
    customer = await create_customer(db_client, "signed-up@example.com")

    items = await signed_up_events(db_client)
    assert len(items) == 1
    event = items[0]
    assert event["aggregate_type"] == "customer"
    assert event["aggregate_id"] == customer["id"]
    assert event["status"] == "pending"
    assert event["attempts"] == 0
    assert event["dispatched_at"] is None
    assert event["payload"] == {
        "email": "signed-up@example.com",
        "tags": [],
        "consents": {"email": "granted"},
    }


async def test_a_rejected_write_leaves_no_event(
    db_client: AsyncClient, db_session: AsyncSession
) -> None:
    await create_customer(db_client, "twice@example.com")
    duplicate = await db_client.post(CUSTOMERS, json={"email": "twice@example.com"})
    assert duplicate.status_code == 409

    assert len(await signed_up_events(db_client)) == 1


async def test_drain_marks_pending_events_once(
    db_client: AsyncClient, db_session: AsyncSession
) -> None:
    await create_customer(db_client, "drain@example.com")

    first = await db_client.post(f"{EVENTS}/drain")
    assert first.status_code == 200, first.text
    assert first.json()["drained"] == 1

    second = await db_client.post(f"{EVENTS}/drain")
    assert second.json()["drained"] == 0

    listing = await db_client.get(EVENTS)
    body = listing.json()
    assert body["counts"] == {"dispatched": 1}
    assert body["items"][0]["attempts"] == 1
    assert body["items"][0]["dispatched_at"] is not None

    pending_only = await db_client.get(EVENTS, params={"status": "pending"})
    assert pending_only.json()["items"] == []


async def test_events_need_a_role(
    db_client: AsyncClient, viewer_client: AsyncClient, db_session: AsyncSession
) -> None:
    await create_customer(db_client, "roles@example.com")

    assert (await viewer_client.get(EVENTS)).status_code == 200
    blocked = await viewer_client.post(f"{EVENTS}/drain")
    assert blocked.status_code == 403
    assert blocked.json()["error"]["code"] == "ROLE_REQUIRED"
