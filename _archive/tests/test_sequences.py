from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.customer import Customer

SEQUENCES = "/api/v1/sequences"
EVENTS = "/api/v1/events"
TEMPLATES = "/api/v1/templates"


async def make_customer(session: AsyncSession, email: str) -> Customer:
    customer = Customer(email=email, custom_attributes={})
    session.add(customer)
    await session.commit()
    return customer


async def make_sequence(client: AsyncClient, name: str, delays: list[int]) -> dict[str, Any]:
    response = await client.post(
        SEQUENCES,
        json={
            "name": name,
            "description": "Onboarding",
            "steps": [{"channel": "email", "delay_days": delay} for delay in delays],
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


async def enrollment_of(client: AsyncClient, sequence_id: str, customer_id: str) -> dict[str, Any]:
    listing = await client.get(f"{SEQUENCES}/{sequence_id}/enrollments")
    assert listing.status_code == 200, listing.text
    for row in listing.json()["items"]:
        if row["customer_id"] == customer_id:
            return row
    raise AssertionError("enrollment not found")


async def test_create_read_and_list(db_client: AsyncClient) -> None:
    created = await make_sequence(db_client, "Welcome", [0, 2])

    assert [step["position"] for step in created["steps"]] == [0, 1]
    assert [step["delay_days"] for step in created["steps"]] == [0, 2]
    assert {step["channel"] for step in created["steps"]} == {"email"}

    fetched = await db_client.get(f"{SEQUENCES}/{created['id']}")
    assert fetched.status_code == 200
    assert fetched.json()["name"] == "Welcome"

    listing = await db_client.get(SEQUENCES)
    assert [row["id"] for row in listing.json()] == [created["id"]]

    duplicate = await db_client.post(
        SEQUENCES,
        json={"name": "welcome", "steps": [{"channel": "email", "delay_days": 0}]},
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "SEQUENCE_NAME_CONFLICT"

    unknown = await db_client.get(f"{SEQUENCES}/{uuid.uuid4()}")
    assert unknown.status_code == 404
    assert unknown.json()["error"]["code"] == "SEQUENCE_NOT_FOUND"


async def test_enroll_persists_the_first_due_time(
    db_client: AsyncClient, db_session: AsyncSession
) -> None:
    sequence = await make_sequence(db_client, "Warm up", [3, 1])
    customer = await make_customer(db_session, "warm@example.com")

    enrolled = await db_client.post(
        f"{SEQUENCES}/{sequence['id']}/enroll", json={"customer_id": str(customer.id)}
    )
    assert enrolled.status_code == 201, enrolled.text
    body = enrolled.json()
    assert body["status"] == "active"
    assert body["current_step"] == 0
    due = datetime.fromisoformat(body["next_run_at"])
    assert timedelta(days=2, hours=23) < due - datetime.now(UTC) < timedelta(days=3, minutes=1)

    again = await db_client.post(
        f"{SEQUENCES}/{sequence['id']}/enroll", json={"customer_id": str(customer.id)}
    )
    assert again.status_code == 409
    assert again.json()["error"]["code"] == "SEQUENCE_ALREADY_ENROLLED"

    stored = await enrollment_of(db_client, sequence["id"], str(customer.id))
    assert stored["next_run_at"] == body["next_run_at"]

    unknown_customer = await db_client.post(
        f"{SEQUENCES}/{sequence['id']}/enroll", json={"customer_id": str(uuid.uuid4())}
    )
    assert unknown_customer.status_code == 404
    assert unknown_customer.json()["error"]["code"] == "CUSTOMER_NOT_FOUND"


async def test_advance_stops_at_a_future_step(
    db_client: AsyncClient, db_session: AsyncSession
) -> None:
    sequence = await make_sequence(db_client, "Slow drip", [3])
    customer = await make_customer(db_session, "slow@example.com")
    await db_client.post(
        f"{SEQUENCES}/{sequence['id']}/enroll", json={"customer_id": str(customer.id)}
    )

    result = await db_client.post(f"{SEQUENCES}/advance")

    assert result.status_code == 200, result.text
    assert result.json() == {"advanced": 0, "completed": 0}
    events = await db_client.get(EVENTS, params={"kind": "sequence.step_due"})
    assert events.json()["items"] == []


async def test_advance_fires_once_per_step_then_completes(
    db_client: AsyncClient, db_session: AsyncSession
) -> None:
    sequence = await make_sequence(db_client, "Two quick steps", [0, 0])
    customer = await make_customer(db_session, "quick@example.com")
    await db_client.post(
        f"{SEQUENCES}/{sequence['id']}/enroll", json={"customer_id": str(customer.id)}
    )

    first = await db_client.post(f"{SEQUENCES}/advance")
    assert first.json() == {"advanced": 1, "completed": 0}

    after_first = await enrollment_of(db_client, sequence["id"], str(customer.id))
    assert after_first["current_step"] == 1
    assert after_first["status"] == "active"

    events = await db_client.get(EVENTS, params={"kind": "sequence.step_due"})
    payloads = [row["payload"] for row in events.json()["items"]]
    assert payloads[0]["step_position"] == 0
    assert payloads[0]["customer_id"] == str(customer.id)
    assert payloads[0]["channel"] == "email"

    second = await db_client.post(f"{SEQUENCES}/advance")
    assert second.json() == {"advanced": 1, "completed": 1}

    finished = await enrollment_of(db_client, sequence["id"], str(customer.id))
    assert finished["status"] == "completed"
    assert finished["current_step"] == 2
    assert finished["next_run_at"] is None
    assert finished["completed_at"] is not None

    third = await db_client.post(f"{SEQUENCES}/advance")
    assert third.json() == {"advanced": 0, "completed": 0}

    events = await db_client.get(EVENTS, params={"kind": "sequence.step_due"})
    assert len(events.json()["items"]) == 2


async def test_stopped_enrollment_is_not_advanced(
    db_client: AsyncClient, db_session: AsyncSession
) -> None:
    sequence = await make_sequence(db_client, "Stoppable", [0, 0])
    customer = await make_customer(db_session, "stop@example.com")
    await db_client.post(
        f"{SEQUENCES}/{sequence['id']}/enroll", json={"customer_id": str(customer.id)}
    )

    stopped = await db_client.post(
        f"{SEQUENCES}/{sequence['id']}/enrollments/{customer.id}/stop",
        json={"reason": "Customer asked us to stop."},
    )
    assert stopped.status_code == 204

    result = await db_client.post(f"{SEQUENCES}/advance")
    assert result.json() == {"advanced": 0, "completed": 0}

    row = await enrollment_of(db_client, sequence["id"], str(customer.id))
    assert row["status"] == "stopped"
    assert row["next_run_at"] is None
    assert row["stopped_reason"] == "Customer asked us to stop."


async def test_step_template_channel_must_match(
    db_client: AsyncClient, db_session: AsyncSession
) -> None:
    template = await db_client.post(
        TEMPLATES, json={"name": "sms body", "channel": "sms", "body": "Hi there"}
    )
    version_id = template.json()["current_version"]["id"]

    response = await db_client.post(
        SEQUENCES,
        json={
            "name": "Mismatched",
            "steps": [{"channel": "email", "delay_days": 0, "template_version_id": version_id}],
        },
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "SEQUENCE_CHANNEL_MISMATCH"

    unknown = await db_client.post(
        SEQUENCES,
        json={
            "name": "Unknown version",
            "steps": [
                {"channel": "email", "delay_days": 0, "template_version_id": str(uuid.uuid4())}
            ],
        },
    )
    assert unknown.status_code == 422
    assert unknown.json()["error"]["code"] == "SEQUENCE_UNKNOWN_TEMPLATE_VERSION"


async def test_a_sequence_needs_a_step(db_client: AsyncClient) -> None:
    response = await db_client.post(SEQUENCES, json={"name": "Empty", "steps": []})

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


async def test_viewer_cannot_write_sequences(viewer_client: AsyncClient) -> None:
    assert (await viewer_client.get(SEQUENCES)).status_code == 200

    created = await viewer_client.post(
        SEQUENCES, json={"name": "No", "steps": [{"channel": "email", "delay_days": 0}]}
    )
    assert created.status_code == 403
    assert created.json()["error"]["code"] == "ROLE_REQUIRED"
