from __future__ import annotations

from typing import Any

from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.customer import Customer, CustomerConsent, CustomerTag

SEGMENTS = "/api/v1/segments"

VIP_PRO_RULE: dict[str, Any] = {
    "op": "AND",
    "children": [
        {"field": "tags", "operator": "has", "value": "vip"},
        {"field": "custom_attributes.plan", "operator": "eq", "value": "pro"},
    ],
}


async def make_customer(
    session: AsyncSession,
    email: str,
    *,
    tags: tuple[str, ...] = (),
    consents: dict[str, str] | None = None,
    attributes: dict[str, Any] | None = None,
) -> Customer:
    customer = Customer(email=email, custom_attributes=attributes or {})
    for tag in tags:
        customer.tags.append(CustomerTag(tag=tag))
    for channel, status in (consents or {}).items():
        customer.consents.append(CustomerConsent(channel=channel, status=status))
    session.add(customer)
    await session.commit()
    return customer


async def seed(session: AsyncSession) -> dict[str, Customer]:
    return {
        "vip_pro": await make_customer(
            session,
            "vip.pro@example.com",
            tags=("vip",),
            consents={"email": "granted"},
            attributes={"plan": "pro"},
        ),
        "vip_free": await make_customer(
            session,
            "vip.free@example.com",
            tags=("vip",),
            consents={"email": "granted"},
            attributes={"plan": "free"},
        ),
        "pro_revoked": await make_customer(
            session,
            "pro.revoked@example.com",
            attributes={"plan": "pro"},
            consents={"email": "revoked"},
        ),
        "vip_pro_no_consent": await make_customer(
            session, "vip.pro.none@example.com", tags=("vip",), attributes={"plan": "pro"}
        ),
    }


async def test_create_segment_and_live_count(
    db_client: AsyncClient, db_session: AsyncSession
) -> None:
    await seed(db_session)

    created = await db_client.post(SEGMENTS, json={"name": "VIP pro", "rules": VIP_PRO_RULE})
    assert created.status_code == 201, created.text
    segment_id = created.json()["id"]

    total = await db_client.get(f"{SEGMENTS}/{segment_id}/count")
    email = await db_client.get(f"{SEGMENTS}/{segment_id}/count", params={"channel": "email"})

    assert total.status_code == 200
    assert total.json()["count"] == 2
    assert email.json()["count"] == 1


async def test_count_ignores_deleted_customers(
    db_client: AsyncClient, db_session: AsyncSession
) -> None:
    customers = await seed(db_session)
    created = await db_client.post(SEGMENTS, json={"name": "s1", "rules": VIP_PRO_RULE})
    segment_id = created.json()["id"]

    await db_client.delete(f"/api/v1/customers/{customers['vip_pro'].id}")

    count = await db_client.get(f"{SEGMENTS}/{segment_id}/count")
    assert count.json()["count"] == 1


async def test_preview_does_not_save(db_client: AsyncClient, db_session: AsyncSession) -> None:
    await seed(db_session)

    response = await db_client.post(
        f"{SEGMENTS}/preview", json={"rules": VIP_PRO_RULE, "channel": "email", "sample_size": 5}
    )

    assert response.status_code == 200
    body = response.json()
    assert body["count"] == 1
    assert [item["email"] for item in body["sample"]] == ["vip.pro@example.com"]
    listing = await db_client.get(SEGMENTS)
    assert listing.json() == []


async def test_unknown_field_is_rejected(db_client: AsyncClient) -> None:
    response = await db_client.post(
        SEGMENTS,
        json={
            "name": "bad",
            "rules": {"field": "password_hash", "operator": "eq", "value": "x"},
        },
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "INVALID_RULE"


async def test_sql_fragment_in_field_is_rejected(db_client: AsyncClient) -> None:
    response = await db_client.post(
        SEGMENTS,
        json={
            "name": "injection",
            "rules": {
                "field": "email) OR (1=1",
                "operator": "eq",
                "value": "x",
            },
        },
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "INVALID_RULE"


async def test_wrong_operator_for_field_is_rejected(db_client: AsyncClient) -> None:
    response = await db_client.post(
        SEGMENTS,
        json={"name": "bad op", "rules": {"field": "tags", "operator": "gt", "value": "vip"}},
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "INVALID_RULE"


async def test_duplicate_segment_name_returns_409(db_client: AsyncClient) -> None:
    await db_client.post(SEGMENTS, json={"name": "same", "rules": VIP_PRO_RULE})

    again = await db_client.post(SEGMENTS, json={"name": "same", "rules": VIP_PRO_RULE})

    assert again.status_code == 409
    assert again.json()["error"]["code"] == "NAME_CONFLICT"


async def test_update_rules_changes_count(db_client: AsyncClient, db_session: AsyncSession) -> None:
    await seed(db_session)
    created = await db_client.post(SEGMENTS, json={"name": "moving", "rules": VIP_PRO_RULE})
    segment_id = created.json()["id"]

    new_rules = {
        "op": "OR",
        "children": [
            {"field": "tags", "operator": "has", "value": "vip"},
            {"field": "custom_attributes.plan", "operator": "eq", "value": "free"},
        ],
    }
    updated = await db_client.patch(f"{SEGMENTS}/{segment_id}", json={"rules": new_rules})
    assert updated.status_code == 200, updated.text

    count = await db_client.get(f"{SEGMENTS}/{segment_id}/count")
    assert count.json()["count"] == 3


async def test_viewer_cannot_create_segment(viewer_client: AsyncClient) -> None:
    response = await viewer_client.post(SEGMENTS, json={"name": "nope", "rules": VIP_PRO_RULE})

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "ROLE_REQUIRED"


async def test_consent_rule_matches_not_set(
    db_client: AsyncClient, db_session: AsyncSession
) -> None:
    await seed(db_session)

    response = await db_client.post(
        f"{SEGMENTS}/preview",
        json={
            "rules": {
                "field": "consent_sms",
                "operator": "eq",
                "value": "not_set",
            }
        },
    )

    assert response.status_code == 200
    assert response.json()["count"] == 4
