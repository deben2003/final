from __future__ import annotations

import uuid

from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.auth import User
from app.models.customer import AuditLog

CUSTOMERS = "/api/v1/customers"


async def test_every_write_leaves_one_audit_row(
    db_client: AsyncClient, db_session: AsyncSession
) -> None:
    created = await db_client.post(CUSTOMERS, json={"email": "audit@example.com", "tags": ["vip"]})
    assert created.status_code == 201
    customer_id = uuid.UUID(created.json()["id"])

    updated = await db_client.patch(f"{CUSTOMERS}/{customer_id}", json={"first_name": "Audited"})
    assert updated.status_code == 200

    deleted = await db_client.delete(f"{CUSTOMERS}/{customer_id}")
    assert deleted.status_code == 204

    rows = (
        await db_session.scalars(select(AuditLog).where(AuditLog.target_id == customer_id))
    ).all()
    by_action = {row.action: row for row in rows}

    assert sorted(by_action) == ["create", "delete", "update"]
    assert all(row.actor_label == "admin@test.local" for row in rows)
    assert all(row.actor_id is not None for row in rows)
    assert by_action["create"].changes["email"] == "audit@example.com"
    assert by_action["update"].changes["fields"] == ["first_name"]
    assert by_action["delete"].changes["email"] == "audit@example.com"


async def test_audit_row_uses_api_key_label(
    anon_client: AsyncClient, db_session: AsyncSession, admin_user: User
) -> None:
    from tests.conftest import token_for

    key_response = await anon_client.post(
        "/api/v1/api-keys",
        json={"name": "ci"},
        headers={"Authorization": f"Bearer {token_for(admin_user)}"},
    )
    assert key_response.status_code == 201
    key = key_response.json()["key"]

    created = await anon_client.post(
        CUSTOMERS, json={"email": "by.key@example.com"}, headers={"X-API-Key": key}
    )
    assert created.status_code == 201

    row = await db_session.scalar(
        select(AuditLog).where(AuditLog.target_id == uuid.UUID(created.json()["id"]))
    )
    assert row is not None
    assert row.actor_label.startswith("api-key:")
    assert row.actor_id is not None


async def test_failed_create_leaves_no_audit_row(
    db_client: AsyncClient, db_session: AsyncSession
) -> None:
    await db_client.post(CUSTOMERS, json={"email": "once@example.com"})

    conflict = await db_client.post(CUSTOMERS, json={"email": "once@example.com"})
    assert conflict.status_code == 409

    rows = (await db_session.scalars(select(AuditLog))).all()
    assert len(rows) == 1
