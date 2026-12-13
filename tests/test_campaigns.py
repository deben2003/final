from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.campaign import CampaignVariant
from app.models.customer import Customer, CustomerConsent, CustomerTag
from app.services.campaign_service import assign_variant, build_layout, variant_bucket

CAMPAIGNS = "/api/v1/campaigns"
SEGMENTS = "/api/v1/segments"
TEMPLATES = "/api/v1/templates"


async def make_segment(client: AsyncClient, name: str, rules: dict[str, Any]) -> str:
    response = await client.post(SEGMENTS, json={"name": name, "rules": rules})
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def make_customer(
    session: AsyncSession,
    email: str,
    *,
    tags: tuple[str, ...] = ("vip",),
    email_consent: str | None = "granted",
    deleted: bool = False,
) -> Customer:
    customer = Customer(email=email, custom_attributes={})
    for tag in tags:
        customer.tags.append(CustomerTag(tag=tag))
    if email_consent is not None:
        customer.consents.append(CustomerConsent(channel="email", status=email_consent))
    if deleted:
        customer.deleted_at = datetime.now(UTC)
    session.add(customer)
    await session.commit()
    return customer


async def new_campaign(
    client: AsyncClient,
    segment_id: str,
    *,
    name: str = "Launch",
    channel: str = "email",
    exclude_ids: list[str] | None = None,
    variants: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    response = await client.post(
        CAMPAIGNS,
        json={
            "name": name,
            "channel": channel,
            "segment_ids": [segment_id],
            "exclude_segment_ids": exclude_ids or [],
            "variants": variants or [],
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


VIP_RULE = {"field": "tags", "operator": "has", "value": "vip"}


async def test_create_read_and_list(db_client: AsyncClient) -> None:
    segment_id = await make_segment(db_client, "all vip", VIP_RULE)

    created = await new_campaign(db_client, segment_id, name="Spring sale")
    assert created["status"] == "draft"
    assert created["include_segment_ids"] == [segment_id]
    assert created["variants"] == []
    assert created["recipient_count"] == 0

    fetched = await db_client.get(f"{CAMPAIGNS}/{created['id']}")
    assert fetched.status_code == 200
    assert fetched.json()["name"] == "Spring sale"

    listing = await db_client.get(CAMPAIGNS, params={"status": "draft"})
    assert [item["id"] for item in listing.json()] == [created["id"]]
    assert (await db_client.get(CAMPAIGNS, params={"status": "running"})).json() == []

    duplicate = await db_client.post(
        CAMPAIGNS,
        json={"name": "Spring sale", "channel": "email", "segment_ids": [segment_id]},
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "NAME_CONFLICT"


async def test_viewer_can_read_but_not_write(viewer_client: AsyncClient) -> None:
    assert (await viewer_client.get(CAMPAIGNS)).status_code == 200

    blocked = await viewer_client.post(
        CAMPAIGNS,
        json={"name": "no", "channel": "email", "segment_ids": [str(uuid.uuid4())]},
    )
    assert blocked.status_code == 403
    assert blocked.json()["error"]["code"] == "ROLE_REQUIRED"


async def test_launch_snapshots_consent_exclusions_and_live_rows(
    db_client: AsyncClient, db_session: AsyncSession
) -> None:
    await make_customer(db_session, "keep@example.com")
    await make_customer(db_session, "revoked@example.com", email_consent="revoked")
    await make_customer(db_session, "no-consent@example.com", email_consent=None)
    await make_customer(db_session, "deleted@example.com", deleted=True)
    excluded = await make_customer(db_session, "excluded@example.com")

    segment_id = await make_segment(db_client, "vip all", VIP_RULE)
    exclusion_id = await make_segment(
        db_client, "excluded", {"field": "email", "operator": "eq", "value": excluded.email}
    )
    campaign = await new_campaign(db_client, segment_id, exclude_ids=[exclusion_id])

    launched = await db_client.post(f"{CAMPAIGNS}/{campaign['id']}/launch")
    assert launched.status_code == 200, launched.text
    body = launched.json()
    assert body["audience_total"] == 1
    assert body["campaign"]["status"] == "running"
    assert body["campaign"]["launched_at"] is not None

    recipients = await db_client.get(f"{CAMPAIGNS}/{campaign['id']}/recipients")
    items = recipients.json()["items"]
    assert [item["email"] for item in items] == ["keep@example.com"]
    assert items[0]["variant_id"] is None

    # A new live member does not change the frozen snapshot.
    await make_customer(db_session, "late@example.com")
    again = await db_client.get(f"{CAMPAIGNS}/{campaign['id']}/recipients")
    assert again.json()["total"] == 1


async def test_second_launch_is_rejected(db_client: AsyncClient, db_session: AsyncSession) -> None:
    await make_customer(db_session, "one@example.com")
    segment_id = await make_segment(db_client, "launch twice", VIP_RULE)
    campaign = await new_campaign(db_client, segment_id)

    first = await db_client.post(f"{CAMPAIGNS}/{campaign['id']}/launch")
    assert first.status_code == 200, first.text

    second = await db_client.post(f"{CAMPAIGNS}/{campaign['id']}/launch")
    assert second.status_code == 409
    assert second.json()["error"]["code"] == "CAMPAIGN_INVALID_TRANSITION"
    assert second.json()["error"]["details"]["from"] == "running"

    recipients = await db_client.get(f"{CAMPAIGNS}/{campaign['id']}/recipients")
    assert recipients.json()["total"] == 1


async def test_ab_split_is_stable_and_matches_the_python_rule(
    db_client: AsyncClient, db_session: AsyncSession
) -> None:
    emails = [f"ab{index}@example.com" for index in range(200)]
    db_session.add_all(
        [
            Customer(
                email=email,
                custom_attributes={},
                tags=[CustomerTag(tag="vip")],
                consents=[CustomerConsent(channel="email", status="granted")],
            )
            for email in emails
        ]
    )
    await db_session.commit()

    segment_id = await make_segment(db_client, "ab audience", VIP_RULE)
    campaign = await new_campaign(
        db_client,
        segment_id,
        name="A/B test",
        variants=[
            {"name": "A", "weight": 50},
            {"name": "B", "weight": 50},
        ],
    )

    launched = await db_client.post(f"{CAMPAIGNS}/{campaign['id']}/launch")
    assert launched.status_code == 200, launched.text
    body = launched.json()
    assert body["audience_total"] == 200
    assert set(body["by_variant"]) == {"A", "B"}
    assert 70 <= body["by_variant"]["A"] <= 130

    layout = build_layout(
        [
            CampaignVariant(
                id=uuid.UUID(variant["id"]), name=variant["name"], weight=variant["weight"]
            )
            for variant in campaign["variants"]
        ]
    )
    variant_ids = {variant["name"]: uuid.UUID(variant["id"]) for variant in campaign["variants"]}
    campaign_id = uuid.UUID(campaign["id"])

    recipients = await db_client.get(
        f"{CAMPAIGNS}/{campaign['id']}/recipients", params={"limit": 200}
    )
    items = recipients.json()["items"]
    assert len(items) == 200
    for item in items:
        expected = assign_variant(campaign_id, uuid.UUID(item["customer_id"]), layout)
        assert item["variant_id"] == str(expected)

    # The split is a pure function of the pair, so it can always be recomputed.
    sample = items[0]
    expected_name = next(
        name
        for upper, _, name in layout
        if variant_bucket(campaign_id, uuid.UUID(sample["customer_id"])) < upper
    )
    assert sample["variant_id"] == str(variant_ids[expected_name])


async def test_pause_resume_and_complete(db_client: AsyncClient, db_session: AsyncSession) -> None:
    await make_customer(db_session, "flow@example.com")
    segment_id = await make_segment(db_client, "flow", VIP_RULE)
    campaign = await new_campaign(db_client, segment_id)
    assert (await db_client.post(f"{CAMPAIGNS}/{campaign['id']}/launch")).status_code == 200

    paused = await db_client.post(f"{CAMPAIGNS}/{campaign['id']}/pause")
    assert paused.status_code == 200
    assert paused.json()["status"] == "paused"

    assert (await db_client.post(f"{CAMPAIGNS}/{campaign['id']}/pause")).status_code == 409

    resumed = await db_client.post(f"{CAMPAIGNS}/{campaign['id']}/resume")
    assert resumed.status_code == 200
    assert resumed.json()["status"] == "running"

    completed = await db_client.post(f"{CAMPAIGNS}/{campaign['id']}/complete")
    assert completed.status_code == 200
    assert completed.json()["status"] == "completed"

    illegal = await db_client.post(f"{CAMPAIGNS}/{campaign['id']}/resume")
    assert illegal.status_code == 409
    assert illegal.json()["error"]["details"]["allowed"] == []


async def test_cancel_blocks_further_moves(
    db_client: AsyncClient, db_session: AsyncSession
) -> None:
    await make_customer(db_session, "cancel@example.com")
    segment_id = await make_segment(db_client, "cancel", VIP_RULE)
    campaign = await new_campaign(db_client, segment_id)

    cancelled = await db_client.post(f"{CAMPAIGNS}/{campaign['id']}/cancel")
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"

    launch = await db_client.post(f"{CAMPAIGNS}/{campaign['id']}/launch")
    assert launch.status_code == 409
    assert launch.json()["error"]["code"] == "CAMPAIGN_INVALID_TRANSITION"
    assert (
        await db_client.patch(f"{CAMPAIGNS}/{campaign['id']}", json={"name": "x"})
    ).status_code == 409


async def test_edit_is_draft_only(db_client: AsyncClient, db_session: AsyncSession) -> None:
    await make_customer(db_session, "edit@example.com")
    segment_id = await make_segment(db_client, "edit", VIP_RULE)
    campaign = await new_campaign(db_client, segment_id)

    updated = await db_client.patch(
        f"{CAMPAIGNS}/{campaign['id']}", json={"name": "Renamed", "description": "new"}
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["name"] == "Renamed"

    variants = await db_client.patch(
        f"{CAMPAIGNS}/{campaign['id']}",
        json={"variants": [{"name": "only", "weight": 100}]},
    )
    assert variants.status_code == 200
    assert [item["name"] for item in variants.json()["variants"]] == ["only"]

    assert (await db_client.post(f"{CAMPAIGNS}/{campaign['id']}/launch")).status_code == 200
    blocked = await db_client.patch(f"{CAMPAIGNS}/{campaign['id']}", json={"name": "late"})
    assert blocked.status_code == 409
    assert blocked.json()["error"]["code"] == "CAMPAIGN_NOT_EDITABLE"


async def test_clone_resets_state_and_keeps_split(
    db_client: AsyncClient, db_session: AsyncSession
) -> None:
    await make_customer(db_session, "clone@example.com")
    segment_id = await make_segment(db_client, "clone", VIP_RULE)
    campaign = await new_campaign(
        db_client,
        segment_id,
        name="Original",
        variants=[{"name": "A", "weight": 30}, {"name": "B", "weight": 70}],
    )
    assert (await db_client.post(f"{CAMPAIGNS}/{campaign['id']}/launch")).status_code == 200

    cloned = await db_client.post(f"{CAMPAIGNS}/{campaign['id']}/clone")
    assert cloned.status_code == 201, cloned.text
    body = cloned.json()
    assert body["name"] == "Original (copy)"
    assert body["status"] == "draft"
    assert body["recipient_count"] == 0
    assert body["scheduled_at"] is None
    assert body["launched_at"] is None
    assert body["include_segment_ids"] == [segment_id]
    assert sorted((item["name"], item["weight"]) for item in body["variants"]) == [
        ("A", 30),
        ("B", 70),
    ]

    relaunched = await db_client.post(f"{CAMPAIGNS}/{body['id']}/launch")
    assert relaunched.status_code == 200
    assert relaunched.json()["audience_total"] == 1


async def test_schedule_requires_a_future_time(
    db_client: AsyncClient, db_session: AsyncSession
) -> None:
    await make_customer(db_session, "schedule@example.com")
    segment_id = await make_segment(db_client, "schedule", VIP_RULE)
    campaign = await new_campaign(db_client, segment_id)

    past = datetime.now(UTC) - timedelta(hours=1)
    rejected = await db_client.post(
        f"{CAMPAIGNS}/{campaign['id']}/schedule",
        json={"scheduled_at": past.isoformat()},
    )
    assert rejected.status_code == 422
    assert rejected.json()["error"]["code"] == "INVALID_SCHEDULE"

    missing = await db_client.post(f"{CAMPAIGNS}/{campaign['id']}/schedule", json={})
    assert missing.status_code == 422
    assert missing.json()["error"]["code"] == "CAMPAIGN_MISSING_SCHEDULE"

    future = datetime.now(UTC) + timedelta(hours=3)
    scheduled = await db_client.post(
        f"{CAMPAIGNS}/{campaign['id']}/schedule",
        json={"scheduled_at": future.isoformat()},
    )
    assert scheduled.status_code == 200, scheduled.text
    assert scheduled.json()["status"] == "scheduled"

    launched = await db_client.post(f"{CAMPAIGNS}/{campaign['id']}/launch")
    assert launched.status_code == 200
    assert launched.json()["campaign"]["status"] == "running"


async def test_variant_weights_must_total_100(
    db_client: AsyncClient, db_session: AsyncSession
) -> None:
    segment_id = await make_segment(db_client, "weights", VIP_RULE)

    response = await db_client.post(
        CAMPAIGNS,
        json={
            "name": "bad weights",
            "channel": "email",
            "segment_ids": [segment_id],
            "variants": [{"name": "A", "weight": 40}, {"name": "B", "weight": 40}],
        },
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "INVALID_VARIANTS"
    assert response.json()["error"]["details"] == {"total": 80}


async def test_variant_template_channel_must_match(db_client: AsyncClient) -> None:
    segment_id = await make_segment(db_client, "channel", VIP_RULE)
    template = await db_client.post(
        TEMPLATES,
        json={"name": "email body", "channel": "email", "body": "Hi {{ first_name }}"},
    )
    version_id = template.json()["current_version"]["id"]

    response = await db_client.post(
        CAMPAIGNS,
        json={
            "name": "sms campaign",
            "channel": "sms",
            "segment_ids": [segment_id],
            "variants": [{"name": "A", "weight": 100, "template_version_id": version_id}],
        },
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "CAMPAIGN_CHANNEL_MISMATCH"


async def test_empty_audience_is_rejected(db_client: AsyncClient, db_session: AsyncSession) -> None:
    await make_customer(db_session, "revoked-only@example.com", email_consent="revoked")
    segment_id = await make_segment(db_client, "no consent", VIP_RULE)
    campaign = await new_campaign(db_client, segment_id)

    response = await db_client.post(f"{CAMPAIGNS}/{campaign['id']}/launch")

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "CAMPAIGN_EMPTY_AUDIENCE"
    fetched = await db_client.get(f"{CAMPAIGNS}/{campaign['id']}")
    assert fetched.json()["status"] == "draft"


async def test_recipients_are_paged(db_client: AsyncClient, db_session: AsyncSession) -> None:
    for index in range(3):
        await make_customer(db_session, f"page{index}@example.com")
    segment_id = await make_segment(db_client, "paged", VIP_RULE)
    campaign = await new_campaign(db_client, segment_id)
    assert (await db_client.post(f"{CAMPAIGNS}/{campaign['id']}/launch")).status_code == 200

    first = await db_client.get(
        f"{CAMPAIGNS}/{campaign['id']}/recipients", params={"limit": 2, "offset": 0}
    )
    second = await db_client.get(
        f"{CAMPAIGNS}/{campaign['id']}/recipients", params={"limit": 2, "offset": 2}
    )

    assert first.json()["total"] == 3
    assert len(first.json()["items"]) == 2
    assert len(second.json()["items"]) == 1


async def test_layout_ignores_unused_fixtures(db_session: AsyncSession) -> None:
    """The split rule itself: a single variant takes every bucket."""
    variant = SimpleNamespace(id=uuid.uuid4(), name="solo", weight=100)
    layout = build_layout([variant])
    assert layout == [(100, variant.id, "solo")]
    assert assign_variant(uuid.uuid4(), uuid.uuid4(), layout) == variant.id
