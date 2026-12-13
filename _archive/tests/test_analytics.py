from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models.customer import Customer, CustomerConsent, CustomerTag
from app.services.analytics_service import ab_winner, two_proportion_z
from app.services.webhook_service import sign_payload

CAMPAIGNS = "/api/v1/campaigns"
SEGMENTS = "/api/v1/segments"
WEBHOOKS = "/api/v1/webhooks"

VIP_RULE = {"field": "tags", "operator": "has", "value": "vip"}


@pytest.fixture
def quiet_sender(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "mock_failure_rate", 0.0)
    monkeypatch.setattr(settings, "mock_bounce_rate", 0.0)
    monkeypatch.setattr(settings, "worker_rate_per_second", 0.0)


async def make_customers(session: AsyncSession, count: int, prefix: str) -> None:
    for index in range(count):
        session.add(
            Customer(
                email=f"{prefix}{index}@example.com",
                custom_attributes={},
                tags=[CustomerTag(tag="vip")],
                consents=[CustomerConsent(channel="email", status="granted")],
            )
        )
    await session.commit()


async def launch_with_variants(
    client: AsyncClient, session: AsyncSession, *, name: str, customers: int
) -> dict[str, Any]:
    await make_customers(session, customers, f"{name.replace(' ', '')}")
    segment = await client.post(SEGMENTS, json={"name": f"{name} seg", "rules": VIP_RULE})
    created = await client.post(
        CAMPAIGNS,
        json={
            "name": name,
            "channel": "email",
            "segment_ids": [segment.json()["id"]],
            "variants": [
                {"name": "A", "weight": 50},
                {"name": "B", "weight": 50},
            ],
        },
    )
    assert created.status_code == 201, created.text
    campaign_id = created.json()["id"]
    launched = await client.post(f"{CAMPAIGNS}/{campaign_id}/launch")
    assert launched.status_code == 200, launched.text
    run = await client.post("/api/v1/messages/run", params={"campaign_id": campaign_id})
    assert run.json()["sent"] == customers, run.text
    return created.json()


async def messages_of(client: AsyncClient, campaign_id: str) -> list[dict[str, Any]]:
    response = await client.get(f"{CAMPAIGNS}/{campaign_id}/messages", params={"limit": 200})
    assert response.status_code == 200, response.text
    return response.json()["items"]


async def hook(client: AsyncClient, event_id: str, kind: str, message_id: str) -> None:
    body = json.dumps({"event_id": event_id, "type": kind, "message_id": message_id}).encode()
    response = await client.post(
        f"{WEBHOOKS}/mock",
        content=body,
        headers={
            "content-type": "application/json",
            "X-Signature": sign_payload(get_settings().webhook_secret, body),
        },
    )
    assert response.status_code == 202, response.text


async def test_metrics_follow_the_delivery_ladder(
    db_client: AsyncClient, db_session: AsyncSession, quiet_sender
) -> None:
    campaign = await launch_with_variants(db_client, db_session, name="metrics", customers=6)
    messages = await messages_of(db_client, campaign["id"])
    assert len(messages) == 6

    for index, message in enumerate(messages):
        await hook(db_client, f"m-{index}", "delivered", message["id"])
        if index < 2:
            await hook(db_client, f"o-{index}", "opened", message["id"])
        if index == 0:
            await hook(db_client, "c-0", "clicked", message["id"])
    processed = await db_client.post(f"{WEBHOOKS}/process")
    assert processed.json()["applied"] == 9

    response = await db_client.get(f"{CAMPAIGNS}/{campaign['id']}/metrics")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["campaign_id"] == campaign["id"]
    assert body["audience"] == 6
    assert body["sent"] == 6
    assert body["delivered"] == 6
    assert body["opened"] == 2
    assert body["clicked"] == 1
    assert body["bounced"] == 0
    assert body["unsubscribed"] == 0
    assert body["failed"] == 0
    assert body["queued"] == 0
    assert body["delivery_rate"] == 1.0
    assert body["open_rate"] == 0.3333
    assert body["click_rate"] == 0.1667
    assert body["bounce_rate"] == 0.0
    assert body["engagement_score"] == round(100 * (0.1 + 0.4 * (2 / 6) + 0.5 * (1 / 6)), 2)


async def test_compare_splits_by_variant_and_refuses_a_small_sample(
    db_client: AsyncClient, db_session: AsyncSession, quiet_sender
) -> None:
    campaign = await launch_with_variants(db_client, db_session, name="compare", customers=6)
    messages = await messages_of(db_client, campaign["id"])
    for index, message in enumerate(messages):
        await hook(db_client, f"d-{index}", "delivered", message["id"])
    await db_client.post(f"{WEBHOOKS}/process")

    response = await db_client.get(f"{CAMPAIGNS}/{campaign['id']}/compare")
    assert response.status_code == 200, response.text
    body = response.json()

    assert [variant["name"] for variant in body["variants"]] == ["A", "B"]
    assert sum(variant["sent"] for variant in body["variants"]) == 6
    assert sum(variant["delivered"] for variant in body["variants"]) == 6

    winner = body["winner"]
    assert winner["reason"] == "sample_too_small"
    assert winner["significant"] is False
    assert winner["winner_variant_id"] is None
    assert winner["min_sample"] == 1000
    assert winner["metric"] == "open_rate"


async def test_timeseries_buckets_by_day_and_week(
    db_client: AsyncClient, db_session: AsyncSession, quiet_sender
) -> None:
    campaign = await launch_with_variants(db_client, db_session, name="series", customers=3)
    messages = await messages_of(db_client, campaign["id"])
    for index, message in enumerate(messages):
        await hook(db_client, f"s-{index}", "delivered", message["id"])
    await hook(db_client, "s-open", "opened", messages[0]["id"])
    await db_client.post(f"{WEBHOOKS}/process")

    daily = await db_client.get(
        f"{CAMPAIGNS}/{campaign['id']}/timeseries", params={"interval": "day"}
    )
    assert daily.status_code == 200, daily.text
    buckets = daily.json()["buckets"]
    assert len(buckets) == 1
    assert buckets[0]["sent"] == 3
    assert buckets[0]["delivered"] == 3
    assert buckets[0]["opened"] == 1
    assert buckets[0]["clicked"] == 0
    assert datetime.fromisoformat(buckets[0]["bucket"]).date() == datetime.now(UTC).date()

    weekly = await db_client.get(
        f"{CAMPAIGNS}/{campaign['id']}/timeseries", params={"interval": "week"}
    )
    assert weekly.status_code == 200
    assert weekly.json()["interval"] == "week"
    assert len(weekly.json()["buckets"]) == 1

    invalid = await db_client.get(
        f"{CAMPAIGNS}/{campaign['id']}/timeseries", params={"interval": "hour"}
    )
    assert invalid.status_code == 422


async def test_analytics_of_an_unknown_campaign_is_a_404(
    db_client: AsyncClient, db_session: AsyncSession
) -> None:
    unknown = uuid.uuid4()

    for path in ("metrics", "compare", "timeseries"):
        response = await db_client.get(f"{CAMPAIGNS}/{unknown}/{path}")
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "CAMPAIGN_NOT_FOUND"


async def test_viewer_can_read_analytics(
    db_client: AsyncClient,
    viewer_client: AsyncClient,
    db_session: AsyncSession,
    quiet_sender: None,
) -> None:
    campaign = await launch_with_variants(db_client, db_session, name="viewer", customers=1)

    for path in ("metrics", "compare", "timeseries"):
        assert (await viewer_client.get(f"{CAMPAIGNS}/{campaign['id']}/{path}")).status_code == 200


async def test_ab_winner_needs_sample_and_a_real_gap() -> None:
    def arm(name: str, sent: int, opened: int) -> dict[str, Any]:
        return {
            "variant_id": uuid.uuid4(),
            "name": name,
            "audience": sent,
            "sent": sent,
            "delivered": sent,
            "opened": opened,
            "clicked": 0,
            "bounced": 0,
            "unsubscribed": 0,
            "failed": 0,
            "queued": 0,
        }

    small = ab_winner([arm("A", 100, 10), arm("B", 100, 30)], min_sample=1000)
    assert small["reason"] == "sample_too_small"
    assert small["significant"] is False

    same = ab_winner([arm("A", 1000, 100), arm("B", 1000, 100)])
    assert same["reason"] == "no_significant_difference"
    assert same["z_score"] == 0.0

    big = ab_winner([arm("A", 1000, 120), arm("B", 1000, 200)])
    assert big["reason"] == "significant"
    assert big["significant"] is True
    assert big["winner_name"] == "B"
    assert big["p_value"] is not None and big["p_value"] < 0.01

    three = ab_winner([arm("A", 1000, 10), arm("B", 1000, 20), arm("C", 1000, 30)])
    assert three["reason"] == "needs_exactly_two_variants"
    assert three["significant"] is False


def test_two_proportion_z_is_symmetric() -> None:
    first = two_proportion_z(120, 1000, 200, 1000)
    second = two_proportion_z(200, 1000, 120, 1000)

    assert first[0] == -second[0]
    assert first[1] == second[1]
