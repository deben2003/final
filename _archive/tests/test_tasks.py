from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.customer import Customer, CustomerConsent, CustomerTag

TASKS = "/api/v1/tasks"
TEMPLATES = "/api/v1/task-templates"
CAMPAIGNS = "/api/v1/campaigns"
SEGMENTS = "/api/v1/segments"

VIP_RULE = {"field": "tags", "operator": "has", "value": "vip"}


async def make_campaign(client: AsyncClient, session: AsyncSession, name: str) -> dict[str, Any]:
    session.add(
        Customer(
            email=f"{name.replace(' ', '-')}@example.com",
            custom_attributes={},
            tags=[CustomerTag(tag="vip")],
            consents=[CustomerConsent(channel="email", status="granted")],
        )
    )
    await session.commit()
    segment = await client.post(SEGMENTS, json={"name": f"{name} seg", "rules": VIP_RULE})
    assert segment.status_code == 201, segment.text
    created = await client.post(
        CAMPAIGNS,
        json={"name": name, "channel": "email", "segment_ids": [segment.json()["id"]]},
    )
    assert created.status_code == 201, created.text
    return created.json()


async def make_task(client: AsyncClient, title: str, **fields: Any) -> dict[str, Any]:
    response = await client.post(TASKS, json={"title": title, **fields})
    assert response.status_code == 201, response.text
    return response.json()


async def test_create_list_and_read(db_client: AsyncClient, db_session: AsyncSession) -> None:
    campaign = await make_campaign(db_client, db_session, "task list")
    due = datetime.now(UTC) + timedelta(days=2)

    task = await make_task(
        db_client,
        "Write the brief",
        campaign_id=campaign["id"],
        priority="high",
        due_at=due.isoformat(),
    )
    assert task["status"] == "todo"
    assert task["priority"] == "high"
    assert task["campaign_id"] == campaign["id"]
    assert task["completed_at"] is None

    await make_task(db_client, "Unrelated task")

    listing = await db_client.get(TASKS, params={"campaign_id": campaign["id"]})
    assert listing.status_code == 200, listing.text
    assert listing.json()["total"] == 1
    assert listing.json()["items"][0]["id"] == task["id"]

    detail = await db_client.get(f"{TASKS}/{task['id']}")
    assert detail.status_code == 200
    body = detail.json()
    assert body["depends_on"] == []
    assert body["blocks"] == []
    assert body["comment_count"] == 0

    unknown = await db_client.get(f"{TASKS}/{uuid.uuid4()}")
    assert unknown.status_code == 404
    assert unknown.json()["error"]["code"] == "TASK_NOT_FOUND"


async def test_overdue_filter_ignores_closed_tasks(
    db_client: AsyncClient, db_session: AsyncSession
) -> None:
    past = (datetime.now(UTC) - timedelta(days=1)).isoformat()
    overdue = await make_task(db_client, "Late", due_at=past)
    done = await make_task(db_client, "Done late", due_at=past)
    await db_client.post(f"{TASKS}/{done['id']}/status", json={"status": "done"})

    listing = await db_client.get(TASKS, params={"overdue": True})

    assert [item["id"] for item in listing.json()["items"]] == [overdue["id"]]


async def test_update_and_status_moves(db_client: AsyncClient, db_session: AsyncSession) -> None:
    task = await make_task(db_client, "Move me")

    updated = await db_client.patch(
        f"{TASKS}/{task['id']}", json={"title": "Moved", "priority": "low"}
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["title"] == "Moved"
    assert updated.json()["priority"] == "low"

    started = await db_client.post(f"{TASKS}/{task['id']}/status", json={"status": "in_progress"})
    assert started.status_code == 200
    assert started.json()["status"] == "in_progress"

    finished = await db_client.post(f"{TASKS}/{task['id']}/status", json={"status": "done"})
    assert finished.status_code == 200
    assert finished.json()["completed_at"] is not None

    cancelled = await db_client.post(f"{TASKS}/{task['id']}/status", json={"status": "cancelled"})
    assert cancelled.status_code == 200
    assert cancelled.json()["completed_at"] is None

    illegal = await db_client.post(f"{TASKS}/{task['id']}/status", json={"status": "blocked"})
    assert illegal.status_code == 409
    assert illegal.json()["error"]["code"] == "TASK_INVALID_TRANSITION"
    assert illegal.json()["error"]["details"]["from"] == "cancelled"


async def test_comments_and_activity_are_written_once(
    db_client: AsyncClient, db_session: AsyncSession
) -> None:
    task = await make_task(db_client, "Talk about it")

    first = await db_client.post(f"{TASKS}/{task['id']}/comments", json={"body": "Looks good."})
    second = await db_client.post(f"{TASKS}/{task['id']}/comments", json={"body": "Ship it."})
    assert first.status_code == 201, first.text
    assert second.status_code == 201

    comments = await db_client.get(f"{TASKS}/{task['id']}/comments")
    assert [row["body"] for row in comments.json()] == ["Looks good.", "Ship it."]
    assert comments.json()[0]["author_label"] == "admin@test.local"

    activity = await db_client.get(f"{TASKS}/{task['id']}/activity")
    assert [row["kind"] for row in activity.json()] == ["created", "commented", "commented"]
    assert activity.json()[1]["detail"]["preview"] == "Looks good."

    detail = await db_client.get(f"{TASKS}/{task['id']}")
    assert detail.json()["comment_count"] == 2


async def test_activity_rows_cannot_be_changed(
    db_client: AsyncClient, db_session: AsyncSession
) -> None:
    task = await make_task(db_client, "Audit trail")
    with pytest.raises(DBAPIError):
        async with db_session.begin_nested():
            await db_session.execute(
                text("UPDATE task_activity SET kind = 'tampered' WHERE task_id = :id"),
                {"id": task["id"]},
            )

    with pytest.raises(DBAPIError):
        async with db_session.begin_nested():
            await db_session.execute(
                text("DELETE FROM task_activity WHERE task_id = :id"), {"id": task["id"]}
            )

    activity = await db_client.get(f"{TASKS}/{task['id']}/activity")
    assert [row["kind"] for row in activity.json()] == ["created"]


async def test_dependency_cycle_is_rejected_with_a_path(
    db_client: AsyncClient, db_session: AsyncSession
) -> None:
    a = await make_task(db_client, "A")
    b = await make_task(db_client, "B")
    c = await make_task(db_client, "C")

    for task_id, depends_on in ((a, b), (b, c)):
        response = await db_client.post(
            f"{TASKS}/{task_id['id']}/dependencies", json={"depends_on_id": depends_on["id"]}
        )
        assert response.status_code == 204, response.text

    cycle = await db_client.post(f"{TASKS}/{c['id']}/dependencies", json={"depends_on_id": a["id"]})
    assert cycle.status_code == 409
    error = cycle.json()["error"]
    assert error["code"] == "TASK_DEPENDENCY_CYCLE"
    assert error["details"]["path"] == [c["id"], a["id"], b["id"], c["id"]]

    self_link = await db_client.post(
        f"{TASKS}/{a['id']}/dependencies", json={"depends_on_id": a["id"]}
    )
    assert self_link.status_code == 422
    assert self_link.json()["error"]["code"] == "TASK_SELF_DEPENDENCY"

    detail = await db_client.get(f"{TASKS}/{a['id']}")
    assert [row["id"] for row in detail.json()["depends_on"]] == [b["id"]]
    assert detail.json()["blocks"] == []
    blocked_by_c = await db_client.get(f"{TASKS}/{b['id']}")
    assert [row["id"] for row in blocked_by_c.json()["blocks"]] == [a["id"]]
    assert [row["id"] for row in blocked_by_c.json()["depends_on"]] == [c["id"]]

    removed = await db_client.delete(f"{TASKS}/{a['id']}/dependencies/{b['id']}")
    assert removed.status_code == 204
    assert (await db_client.get(f"{TASKS}/{a['id']}")).json()["depends_on"] == []
    assert (await db_client.get(f"{TASKS}/{b['id']}")).json()["blocks"] == []


async def test_done_waits_for_every_dependency(
    db_client: AsyncClient, db_session: AsyncSession
) -> None:
    blocker = await make_task(db_client, "Blocker")
    follower = await make_task(db_client, "Follower")
    added = await db_client.post(
        f"{TASKS}/{follower['id']}/dependencies", json={"depends_on_id": blocker["id"]}
    )
    assert added.status_code == 204

    blocked = await db_client.post(f"{TASKS}/{follower['id']}/status", json={"status": "done"})
    assert blocked.status_code == 409
    assert blocked.json()["error"]["code"] == "TASK_DEPENDENCIES_OPEN"
    assert blocked.json()["error"]["details"]["open"][0]["id"] == blocker["id"]

    assert (
        await db_client.post(f"{TASKS}/{blocker['id']}/status", json={"status": "done"})
    ).status_code == 200
    allowed = await db_client.post(f"{TASKS}/{follower['id']}/status", json={"status": "done"})
    assert allowed.status_code == 200
    assert allowed.json()["status"] == "done"


async def test_dependencies_cannot_cross_campaigns(
    db_client: AsyncClient, db_session: AsyncSession
) -> None:
    first = await make_campaign(db_client, db_session, "first campaign")
    second = await make_campaign(db_client, db_session, "second campaign")
    one = await make_task(db_client, "One", campaign_id=first["id"])
    two = await make_task(db_client, "Two", campaign_id=second["id"])

    response = await db_client.post(
        f"{TASKS}/{one['id']}/dependencies", json={"depends_on_id": two["id"]}
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "TASK_DEPENDENCY_OTHER_CAMPAIGN"


async def test_template_sets_due_dates_from_the_launch_date(
    db_client: AsyncClient, db_session: AsyncSession
) -> None:
    campaign = await make_campaign(db_client, db_session, "template campaign")
    launched = await db_client.post(f"{CAMPAIGNS}/{campaign['id']}/launch")
    assert launched.status_code == 200, launched.text
    launched_at = datetime.fromisoformat(launched.json()["campaign"]["launched_at"])

    template = await db_client.post(
        TEMPLATES,
        json={
            "name": "Launch checklist",
            "description": "Work around the send",
            "items": [
                {"title": "Proof the copy", "due_offset_days": -2, "priority": "high"},
                {"title": "Send the campaign", "due_offset_days": 0},
                {"title": "Read the report", "due_offset_days": 3, "priority": "low"},
            ],
        },
    )
    assert template.status_code == 201, template.text
    body = template.json()
    assert [item["position"] for item in body["items"]] == [0, 1, 2]

    applied = await db_client.post(
        f"{TEMPLATES}/{body['id']}/instantiate", json={"campaign_id": campaign["id"]}
    )
    assert applied.status_code == 201, applied.text
    result = applied.json()
    assert result["created"] == 3
    assert result["skipped"] == 0
    assert datetime.fromisoformat(result["base_date"]) == launched_at

    due_by_title = {
        task["title"]: datetime.fromisoformat(task["due_at"]) for task in result["tasks"]
    }
    assert due_by_title == {
        "Proof the copy": launched_at - timedelta(days=2),
        "Send the campaign": launched_at,
        "Read the report": launched_at + timedelta(days=3),
    }
    assert {task["template_id"] for task in result["tasks"]} == {body["id"]}
    assert {task["campaign_id"] for task in result["tasks"]} == {campaign["id"]}

    again = await db_client.post(
        f"{TEMPLATES}/{body['id']}/instantiate", json={"campaign_id": campaign["id"]}
    )
    assert again.status_code == 201
    assert again.json()["created"] == 0
    assert again.json()["skipped"] == 3

    listing = await db_client.get(TASKS, params={"campaign_id": campaign["id"]})
    assert listing.json()["total"] == 3


async def test_template_can_start_from_an_explicit_date(
    db_client: AsyncClient, db_session: AsyncSession
) -> None:
    campaign = await make_campaign(db_client, db_session, "explicit base")
    template = await db_client.post(
        TEMPLATES,
        json={"name": "Two steps", "items": [{"title": "Step one", "due_offset_days": 1}]},
    )
    base = datetime(2026, 12, 20, 9, tzinfo=UTC)

    applied = await db_client.post(
        f"{TEMPLATES}/{template.json()['id']}/instantiate",
        json={"campaign_id": campaign["id"], "base_date": base.isoformat()},
    )

    assert applied.status_code == 201, applied.text
    assert datetime.fromisoformat(applied.json()["base_date"]) == base
    assert datetime.fromisoformat(applied.json()["tasks"][0]["due_at"]) == base + timedelta(days=1)


async def test_template_rejects_duplicate_titles_and_names(
    db_client: AsyncClient, db_session: AsyncSession
) -> None:
    duplicate_items = await db_client.post(
        TEMPLATES,
        json={
            "name": "Bad items",
            "items": [{"title": "Same"}, {"title": "Same"}],
        },
    )
    assert duplicate_items.status_code == 422
    assert duplicate_items.json()["error"]["code"] == "TASK_TEMPLATE_DUPLICATE_ITEM"

    first = await db_client.post(TEMPLATES, json={"name": "Taken", "items": [{"title": "One"}]})
    assert first.status_code == 201
    second = await db_client.post(TEMPLATES, json={"name": "taken", "items": [{"title": "Two"}]})
    assert second.status_code == 409
    assert second.json()["error"]["code"] == "TASK_TEMPLATE_NAME_CONFLICT"

    listing = await db_client.get(TEMPLATES)
    assert [row["name"] for row in listing.json()] == ["Taken"]


async def test_assignee_must_be_active(db_client: AsyncClient, db_session: AsyncSession) -> None:
    response = await db_client.post(
        TASKS, json={"title": "Nobody", "assignee_id": str(uuid.uuid4())}
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "TASK_ASSIGNEE_UNKNOWN"


async def test_viewer_cannot_write_tasks(viewer_client: AsyncClient) -> None:
    assert (await viewer_client.get(TASKS)).status_code == 200

    created = await viewer_client.post(TASKS, json={"title": "No"})
    assert created.status_code == 403
    assert created.json()["error"]["code"] == "ROLE_REQUIRED"
