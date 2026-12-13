from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.messaging.providers import MockProvider, ProviderResult, SendRequest
from app.messaging.sender import SenderService
from app.models.customer import Customer, CustomerConsent, CustomerTag
from app.models.message import Message
from app.repositories.message_repo import MessageRepository
from app.workers.runner import drain_queue

CAMPAIGNS = "/api/v1/campaigns"
SEGMENTS = "/api/v1/segments"
RUN = "/api/v1/messages/run"

VIP_RULE = {"field": "tags", "operator": "has", "value": "vip"}


@pytest.fixture
def sender_env(monkeypatch: pytest.MonkeyPatch):
    """Quiet mock provider, short retries and no rate-limit sleeps."""
    settings = get_settings()
    monkeypatch.setattr(settings, "mock_failure_rate", 0.0)
    monkeypatch.setattr(settings, "mock_bounce_rate", 0.0)
    monkeypatch.setattr(settings, "mock_permanent_failure_rate", 0.0)
    monkeypatch.setattr(settings, "worker_max_attempts", 2)
    monkeypatch.setattr(settings, "worker_backoff_base_seconds", 60.0)
    monkeypatch.setattr(settings, "worker_backoff_max_seconds", 600.0)
    monkeypatch.setattr(settings, "worker_rate_per_second", 0.0)
    monkeypatch.setattr(settings, "worker_stuck_after_seconds", 300)
    return settings


async def make_customer(
    session: AsyncSession,
    email: str,
    *,
    status: str = "granted",
    deleted: bool = False,
) -> Customer:
    customer = Customer(email=email, custom_attributes={})
    customer.tags.append(CustomerTag(tag="vip"))
    customer.consents.append(CustomerConsent(channel="email", status=status))
    if deleted:
        customer.deleted_at = datetime.now(UTC)
    session.add(customer)
    await session.commit()
    return customer


async def launch_campaign(
    client: AsyncClient, session: AsyncSession, *, name: str, emails: list[str]
) -> dict[str, Any]:
    for email in emails:
        await make_customer(session, email)
    segment = await client.post(SEGMENTS, json={"name": f"{name} seg", "rules": VIP_RULE})
    assert segment.status_code == 201, segment.text
    created = await client.post(
        CAMPAIGNS,
        json={
            "name": name,
            "channel": "email",
            "segment_ids": [segment.json()["id"]],
        },
    )
    assert created.status_code == 201, created.text
    campaign = created.json()
    launched = await client.post(f"{CAMPAIGNS}/{campaign['id']}/launch")
    assert launched.status_code == 200, launched.text
    assert launched.json()["audience_total"] == len(emails)
    return campaign


async def messages_of(client: AsyncClient, campaign_id: str, **params: Any) -> dict[str, Any]:
    response = await client.get(f"{CAMPAIGNS}/{campaign_id}/messages", params=params)
    assert response.status_code == 200, response.text
    return response.json()


async def test_launch_queues_one_message_per_recipient(
    db_client: AsyncClient, db_session: AsyncSession, sender_env
) -> None:
    campaign = await launch_campaign(
        db_client,
        db_session,
        name="queue",
        emails=["q1@example.com", "q2@example.com", "q3@example.com"],
    )

    body = await messages_of(db_client, campaign["id"])
    assert body["total"] == 3
    assert body["counts"] == {"queued": 3}
    assert {item["recipient_email"] for item in body["items"]} == {
        "q1@example.com",
        "q2@example.com",
        "q3@example.com",
    }
    assert {item["channel"] for item in body["items"]} == {"email"}
    assert {item["status"] for item in body["items"]} == {"queued"}

    # The unique key is the idempotency guarantee, even with a null variant.
    await MessageRepository(db_session).insert_from_recipients(
        uuid.UUID(campaign["id"]), "email", 2
    )
    await db_session.commit()
    assert (await messages_of(db_client, campaign["id"]))["total"] == 3


async def test_batch_sends_everything_and_completes_the_campaign(
    db_client: AsyncClient, db_session: AsyncSession, sender_env
) -> None:
    campaign = await launch_campaign(
        db_client, db_session, name="send all", emails=["s1@example.com", "s2@example.com"]
    )

    run = await db_client.post(RUN, params={"campaign_id": campaign["id"]})
    assert run.status_code == 200, run.text
    assert run.json()["claimed"] == 2
    assert run.json()["sent"] == 2
    assert run.json()["campaigns_completed"] == [campaign["id"]]

    body = await messages_of(db_client, campaign["id"])
    assert body["counts"] == {"sent": 2}
    sent = body["items"][0]
    assert sent["provider"] == "mock"
    assert sent["provider_message_id"].startswith("mock-")
    assert sent["sent_at"] is not None

    detail = await db_client.get(f"/api/v1/messages/{sent['id']}")
    assert detail.status_code == 200
    assert len(detail.json()["attempts"]) == 1
    assert detail.json()["attempts"][0]["outcome"] == "sent"

    campaign_now = await db_client.get(f"{CAMPAIGNS}/{campaign['id']}")
    assert campaign_now.json()["status"] == "completed"

    again = await db_client.post(RUN, params={"campaign_id": campaign["id"]})
    assert again.json()["claimed"] == 0


async def test_transient_failure_retries_then_goes_dead(
    db_client: AsyncClient, db_session: AsyncSession, sender_env
) -> None:
    sender_env.mock_failure_rate = 1.0
    campaign = await launch_campaign(
        db_client, db_session, name="retry", emails=["retry@example.com"]
    )

    first = await db_client.post(RUN, params={"campaign_id": campaign["id"]})
    assert first.json()["retried"] == 1

    body = await messages_of(db_client, campaign["id"])
    message = body["items"][0]
    assert message["status"] == "queued"
    assert message["attempt_count"] == 1
    assert datetime.fromisoformat(message["next_attempt_at"]) > datetime.now(UTC)

    early = await db_client.post(RUN, params={"campaign_id": campaign["id"]})
    assert early.json()["claimed"] == 0

    # Make the row due now, then take the last allowed attempt.
    await db_session.execute(
        update(Message)
        .where(Message.id == uuid.UUID(message["id"]))
        .values(next_attempt_at=datetime.now(UTC) - timedelta(seconds=1))
    )
    await db_session.commit()

    second = await db_client.post(RUN, params={"campaign_id": campaign["id"]})
    assert second.json()["dead"] == 1

    final = await db_client.get(f"/api/v1/messages/{message['id']}")
    assert final.json()["status"] == "dead"
    assert final.json()["attempt_count"] == 2
    attempts = final.json()["attempts"]
    assert [item["attempt_number"] for item in attempts] == [1, 2]
    assert all(item["retryable"] for item in attempts)
    assert final.json()["next_attempt_at"] is None


async def test_permanent_failure_is_not_retried(
    db_client: AsyncClient, db_session: AsyncSession, sender_env
) -> None:
    sender_env.mock_failure_rate = 1.0
    sender_env.mock_permanent_failure_rate = 1.0
    campaign = await launch_campaign(
        db_client, db_session, name="permanent", emails=["perm@example.com"]
    )

    run = await db_client.post(RUN, params={"campaign_id": campaign["id"]})
    assert run.json()["failed"] == 1

    body = await messages_of(db_client, campaign["id"])
    message = body["items"][0]
    assert message["status"] == "failed"
    assert message["next_attempt_at"] is None
    assert message["attempt_count"] == 1

    again = await db_client.post(RUN, params={"campaign_id": campaign["id"]})
    assert again.json()["claimed"] == 0


async def test_bounce_is_terminal(
    db_client: AsyncClient, db_session: AsyncSession, sender_env
) -> None:
    sender_env.mock_bounce_rate = 1.0
    campaign = await launch_campaign(
        db_client, db_session, name="bounce", emails=["bounce@example.com"]
    )

    run = await db_client.post(RUN, params={"campaign_id": campaign["id"]})
    assert run.json()["bounced"] == 1

    body = await messages_of(db_client, campaign["id"])
    message = body["items"][0]
    assert message["status"] == "bounced"
    assert message["attempt_count"] == 1
    assert message["next_attempt_at"] is None


async def test_consent_revoked_after_launch_is_skipped(
    db_client: AsyncClient, db_session: AsyncSession, sender_env
) -> None:
    campaign = await launch_campaign(
        db_client, db_session, name="consent", emails=["gone@example.com"]
    )
    await db_session.execute(
        update(CustomerConsent).where(CustomerConsent.channel == "email").values(status="revoked")
    )
    await db_session.commit()

    run = await db_client.post(RUN, params={"campaign_id": campaign["id"]})
    assert run.json()["skipped"] == 1

    body = await messages_of(db_client, campaign["id"])
    message = body["items"][0]
    assert message["status"] == "skipped"
    assert message["attempt_count"] == 0
    assert "Consent" in (message["last_error"] or "")

    detail = await db_client.get(f"/api/v1/messages/{message['id']}")
    assert detail.json()["attempts"] == []


async def test_cancel_cancels_queued_messages(
    db_client: AsyncClient, db_session: AsyncSession, sender_env
) -> None:
    campaign = await launch_campaign(
        db_client, db_session, name="cancel", emails=["c1@example.com", "c2@example.com"]
    )

    cancelled = await db_client.post(f"{CAMPAIGNS}/{campaign['id']}/cancel")
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"

    body = await messages_of(db_client, campaign["id"])
    assert body["counts"] == {"cancelled": 2}

    run = await db_client.post(RUN, params={"campaign_id": campaign["id"]})
    assert run.json()["claimed"] == 0


async def test_claim_loop_takes_only_available_rows(
    db_client: AsyncClient, db_session: AsyncSession, sender_env
) -> None:
    campaign = await launch_campaign(
        db_client, db_session, name="claim", emails=["k1@example.com", "k2@example.com"]
    )

    first = await db_client.post(RUN, params={"campaign_id": campaign["id"], "limit": 1})
    second = await db_client.post(RUN, params={"campaign_id": campaign["id"], "limit": 1})
    third = await db_client.post(RUN, params={"campaign_id": campaign["id"]})

    assert first.json()["claimed"] == 1
    assert second.json()["claimed"] == 1
    assert third.json()["claimed"] == 0
    assert (await messages_of(db_client, campaign["id"]))["counts"] == {"sent": 2}


async def test_stuck_rows_are_reclaimed(
    db_client: AsyncClient, db_session: AsyncSession, sender_env
) -> None:
    campaign = await launch_campaign(db_client, db_session, name="stuck", emails=["st@example.com"])
    message = (await messages_of(db_client, campaign["id"]))["items"][0]

    await db_session.execute(
        update(Message)
        .where(Message.id == uuid.UUID(message["id"]))
        .values(status="sending", locked_at=datetime.now(UTC) - timedelta(hours=1))
    )
    await db_session.commit()

    reclaimed = await db_client.post("/api/v1/messages/reclaim-stuck")
    assert reclaimed.status_code == 200
    assert reclaimed.json()["reclaimed"] == 1

    body = await messages_of(db_client, campaign["id"])
    assert body["counts"] == {"queued": 1}

    run = await db_client.post(RUN, params={"campaign_id": campaign["id"]})
    assert run.json()["sent"] == 1


async def test_mock_provider_is_deterministic(sender_env) -> None:
    provider = MockProvider(failure_rate=1.0, bounce_rate=0.0, permanent_rate=0.0, seed=42)
    request = SendRequest(
        message_id=uuid.uuid4(),
        customer_id=uuid.uuid4(),
        channel="email",
        email="same@example.com",
        attempt=1,
    )

    first = await provider.send(request)
    second = await provider.send(request)

    assert first == second
    assert first.outcome == "failed"
    assert first.retryable is True


async def test_row_moved_after_the_claim_reports_its_real_status(
    db_client: AsyncClient, db_session: AsyncSession, sender_env
) -> None:
    campaign = await launch_campaign(
        db_client, db_session, name="race", emails=["r1@example.com", "r2@example.com"]
    )

    class CancelAfterFirstSend:
        """Stand in for a cancel that lands between the claim and the send."""

        name = "mock"

        def __init__(self, session: AsyncSession, campaign_id: uuid.UUID) -> None:
            self.session = session
            self.campaign_id = campaign_id
            self.calls = 0

        async def send(self, request: SendRequest) -> ProviderResult:
            self.calls += 1
            if self.calls == 1:
                await self.session.execute(
                    update(Message)
                    .where(Message.campaign_id == self.campaign_id)
                    .where(Message.id != request.message_id)
                    .values(status="cancelled")
                )
                await self.session.commit()
            return ProviderResult(outcome="sent", provider_message_id="mock-race")

    service = SenderService(
        db_session,
        provider=CancelAfterFirstSend(db_session, uuid.UUID(campaign["id"])),
        settings=sender_env,
    )
    result = await service.run_batch(limit=2)

    assert result.claimed == 2
    assert result.sent == 1
    assert result.ignored == 1
    assert result.cancelled == 0
    body = await messages_of(db_client, campaign["id"])
    assert body["counts"] == {"sent": 1, "cancelled": 1}


async def test_deliver_returns_no_campaign_for_a_missing_row(
    db_session: AsyncSession, sender_env
) -> None:
    status, campaign_id = await SenderService(db_session, settings=sender_env)._deliver(
        uuid.uuid4()
    )

    assert status is None
    assert campaign_id is None


async def test_runner_drains_the_queue_in_batches(
    db_client: AsyncClient, db_session: AsyncSession, sender_env
) -> None:
    campaign = await launch_campaign(
        db_client,
        db_session,
        name="drain",
        emails=["d1@example.com", "d2@example.com", "d3@example.com"],
    )

    @asynccontextmanager
    async def sessions():
        yield db_session

    stats = await drain_queue(sessions=sessions, limit=1, settings=sender_env)

    assert stats.batches == 4  # three single-message batches, then an empty one
    assert stats.claimed == 3
    assert stats.sent == 3
    assert stats.campaigns_completed == [uuid.UUID(campaign["id"])]

    body = await messages_of(db_client, campaign["id"])
    assert body["counts"] == {"sent": 3}

    again = await drain_queue(sessions=sessions, limit=1, settings=sender_env)
    assert again.batches == 1
    assert again.claimed == 0


async def test_runner_returns_stuck_rows_before_sending(
    db_client: AsyncClient, db_session: AsyncSession, sender_env
) -> None:
    campaign = await launch_campaign(
        db_client, db_session, name="stuck loop", emails=["sl@example.com"]
    )
    message = (await messages_of(db_client, campaign["id"]))["items"][0]
    await db_session.execute(
        update(Message)
        .where(Message.id == uuid.UUID(message["id"]))
        .values(status="sending", locked_at=datetime.now(UTC) - timedelta(hours=1))
    )
    await db_session.commit()

    @asynccontextmanager
    async def sessions():
        yield db_session

    stats = await drain_queue(sessions=sessions, settings=sender_env)

    assert stats.reclaimed == 1
    assert stats.sent == 1


async def test_viewer_cannot_run_the_sender(viewer_client: AsyncClient) -> None:
    response = await viewer_client.post(RUN)

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "ROLE_REQUIRED"
