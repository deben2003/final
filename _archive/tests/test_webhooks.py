from __future__ import annotations

import json
from typing import Any

import pytest
from httpx import AsyncClient, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models.customer import Customer, CustomerConsent, CustomerTag
from app.services.webhook_service import sign_payload

WEBHOOKS = "/api/v1/webhooks"
EVENTS = "/api/v1/events"
CAMPAIGNS = "/api/v1/campaigns"
SEGMENTS = "/api/v1/segments"
MESSAGES = "/api/v1/messages"

VIP_RULE = {"field": "tags", "operator": "has", "value": "vip"}


@pytest.fixture
def clean_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "mock_failure_rate", 0.0)
    monkeypatch.setattr(settings, "mock_bounce_rate", 0.0)
    monkeypatch.setattr(settings, "worker_rate_per_second", 0.0)


async def sent_message(
    client: AsyncClient, session: AsyncSession, name: str, email: str
) -> dict[str, Any]:
    """One customer, one sent message. Returns the message row."""
    session.add(
        Customer(
            email=email,
            custom_attributes={},
            tags=[CustomerTag(tag="vip")],
            consents=[CustomerConsent(channel="email", status="granted")],
        )
    )
    await session.commit()
    segment = await client.post(SEGMENTS, json={"name": f"{name} seg", "rules": VIP_RULE})
    campaign = await client.post(
        CAMPAIGNS,
        json={"name": name, "channel": "email", "segment_ids": [segment.json()["id"]]},
    )
    campaign_id = campaign.json()["id"]
    assert (await client.post(f"{CAMPAIGNS}/{campaign_id}/launch")).status_code == 200
    run = await client.post("/api/v1/messages/run", params={"campaign_id": campaign_id})
    assert run.json()["sent"] == 1, run.text
    listing = await client.get(f"{CAMPAIGNS}/{campaign_id}/messages")
    return listing.json()["items"][0]


def signed(body: bytes, secret: str | None = None) -> dict[str, str]:
    value = sign_payload(secret or get_settings().webhook_secret, body)
    return {"X-Signature": value, "content-type": "application/json"}


def callback(event_id: str, event_type: str, message_id: str, **extra: Any) -> dict[str, Any]:
    return {
        "event_id": event_id,
        "type": event_type,
        "message_id": message_id,
        "occurred_at": "2026-12-12T10:00:00Z",
        "data": extra,
    }


async def post_hook(
    client: AsyncClient, payload: dict[str, Any], *, signature: str | None = None
) -> Response:
    body = json.dumps(payload).encode()
    headers = {"content-type": "application/json"}
    headers["X-Signature"] = signature or sign_payload(get_settings().webhook_secret, body)
    return await client.post(f"{WEBHOOKS}/mock", content=body, headers=headers)


async def message_of(client: AsyncClient, message_id: str) -> dict[str, Any]:
    response = await client.get(f"{MESSAGES}/{message_id}")
    assert response.status_code == 200, response.text
    return response.json()


async def test_a_bad_signature_is_rejected_and_not_stored(
    db_client: AsyncClient, db_session: AsyncSession, clean_provider
) -> None:
    message = await sent_message(db_client, db_session, "bad sig", "badsig@example.com")
    payload = callback("evt-1", "delivered", message["id"])

    missing = await db_client.post(
        f"{WEBHOOKS}/mock",
        content=json.dumps(payload).encode(),
        headers={"content-type": "application/json"},
    )
    assert missing.status_code == 401
    assert missing.json()["error"]["code"] == "WEBHOOK_SIGNATURE_INVALID"

    body = json.dumps(payload).encode()
    wrong = await db_client.post(
        f"{WEBHOOKS}/mock",
        content=json.dumps({"event_id": "other", "type": "delivered"}).encode(),
        headers={"X-Signature": sign_payload("not-the-secret", body)},
    )
    assert wrong.status_code == 401

    stored = await db_client.get(WEBHOOKS)
    assert stored.json() == []


async def test_valid_callback_is_stored_and_a_replay_is_ignored(
    db_client: AsyncClient, db_session: AsyncSession, clean_provider
) -> None:
    message = await sent_message(db_client, db_session, "replay", "replay@example.com")
    payload = callback("evt-replay", "message.delivered", message["id"])

    first = await post_hook(db_client, payload)
    assert first.status_code == 202, first.text
    assert first.json() == {"received": True, "event_id": "evt-replay", "duplicate": False}

    second = await post_hook(db_client, payload)
    assert second.status_code == 202
    assert second.json()["duplicate"] is True

    rows = (await db_client.get(WEBHOOKS)).json()
    assert len(rows) == 1
    assert rows[0]["event_id"] == "evt-replay"
    assert rows[0]["processed_at"] is None
    assert rows[0]["outcome"] is None

    # Nothing happened yet: the receiver only stores.
    assert (await message_of(db_client, message["id"]))["delivery_status"] is None


async def test_bad_json_is_a_422(
    db_client: AsyncClient, db_session: AsyncSession, clean_provider
) -> None:
    body = b"{not json"
    response = await db_client.post(f"{WEBHOOKS}/mock", content=body, headers=signed(body))

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "WEBHOOK_BAD_PAYLOAD"


async def test_ladder_only_moves_forward(
    db_client: AsyncClient, db_session: AsyncSession, clean_provider
) -> None:
    message = await sent_message(db_client, db_session, "ladder", "ladder@example.com")

    assert (
        await post_hook(db_client, callback("evt-a", "delivered", message["id"]))
    ).status_code == 202
    processed = await db_client.post(f"{WEBHOOKS}/process")
    assert processed.json()["applied"] == 1

    delivered = await message_of(db_client, message["id"])
    assert delivered["delivery_status"] == "delivered"
    assert delivered["delivery_rank"] == 2
    assert delivered["delivered_at"] is not None

    await post_hook(db_client, callback("evt-b", "opened", message["id"]))
    await db_client.post(f"{WEBHOOKS}/process")
    opened = await message_of(db_client, message["id"])
    assert opened["delivery_status"] == "opened"
    assert opened["delivery_rank"] == 3
    assert opened["opened_at"] is not None

    # A late `delivered`, from a reordering provider, must change nothing.
    await post_hook(db_client, callback("evt-c", "delivered", message["id"]))
    late = await db_client.post(f"{WEBHOOKS}/process")
    assert late.json()["applied"] == 0
    assert late.json()["ignored"] == 1

    still_opened = await message_of(db_client, message["id"])
    assert still_opened["delivery_status"] == "opened"
    assert still_opened["delivery_rank"] == 3

    rows = (await db_client.get(WEBHOOKS)).json()
    outcomes = {row["event_id"]: row["outcome"] for row in rows}
    assert outcomes == {"evt-a": "applied", "evt-b": "applied", "evt-c": "ignored"}

    # Every applied step also wrote one domain event, in the same transaction.
    events = await db_client.get(EVENTS, params={"kind": "message.opened"})
    assert [row["aggregate_id"] for row in events.json()["items"]] == [message["id"]]


async def test_a_terminal_event_beats_the_ladder(
    db_client: AsyncClient, db_session: AsyncSession, clean_provider
) -> None:
    message = await sent_message(db_client, db_session, "bounced", "bounceback@example.com")

    await post_hook(db_client, callback("evt-1", "opened", message["id"]))
    await post_hook(db_client, callback("evt-2", "bounced", message["id"]))
    await post_hook(db_client, callback("evt-3", "opened", message["id"]))
    result = await db_client.post(f"{WEBHOOKS}/process")

    assert result.json()["applied"] == 2
    assert result.json()["ignored"] == 1
    final = await message_of(db_client, message["id"])
    assert final["delivery_status"] == "bounced"
    assert final["delivery_rank"] == 90


async def test_unsubscribe_revokes_consent(
    db_client: AsyncClient, db_session: AsyncSession, clean_provider
) -> None:
    message = await sent_message(db_client, db_session, "optout", "optout@example.com")

    await post_hook(db_client, callback("evt-out", "unsubscribed", message["id"]))
    result = await db_client.post(f"{WEBHOOKS}/process")
    assert result.json()["unsubscribed"] == 1

    detail = await message_of(db_client, message["id"])
    assert detail["delivery_status"] == "unsubscribed"

    customer = await db_client.get(f"/api/v1/customers/{message['customer_id']}")
    assert customer.json()["consents"]["email"] == "revoked"

    events = await db_client.get(EVENTS, params={"kind": "unsubscribed"})
    assert len(events.json()["items"]) == 1


async def test_unknown_message_is_recorded_not_raised(
    db_client: AsyncClient, db_session: AsyncSession, clean_provider
) -> None:
    unknown_id = "00000000-0000-0000-0000-000000000000"
    response = await post_hook(db_client, callback("evt-ghost", "opened", unknown_id))
    assert response.status_code == 202

    result = await db_client.post(f"{WEBHOOKS}/process")

    assert result.status_code == 200, result.text
    assert result.json()["unknown"] == 1
    rows = (await db_client.get(WEBHOOKS)).json()
    assert rows[0]["outcome"] == "unknown_message"


async def test_unknown_event_type_is_ignored(
    db_client: AsyncClient, db_session: AsyncSession, clean_provider
) -> None:
    message = await sent_message(db_client, db_session, "odd type", "odd@example.com")
    await post_hook(db_client, callback("evt-odd", "complained", message["id"]))

    result = await db_client.post(f"{WEBHOOKS}/process")

    assert result.json()["ignored"] == 1
    assert (await message_of(db_client, message["id"]))["delivery_status"] is None


async def test_only_managers_and_admins_process(
    db_client: AsyncClient, viewer_client: AsyncClient, db_session: AsyncSession
) -> None:
    assert (await viewer_client.get(WEBHOOKS)).status_code == 200
    blocked = await viewer_client.post(f"{WEBHOOKS}/process")
    assert blocked.status_code == 403
    assert blocked.json()["error"]["code"] == "ROLE_REQUIRED"
