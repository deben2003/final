from __future__ import annotations

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.customer import Customer

TEMPLATES = "/api/v1/templates"


async def make_customer(session: AsyncSession) -> Customer:
    customer = Customer(
        email="tpl.customer@example.com",
        first_name="Aisha",
        last_name="Khan",
        custom_attributes={"plan": "pro"},
    )
    session.add(customer)
    await session.commit()
    return customer


async def create_template(client: AsyncClient, **overrides: object) -> dict:
    body: dict[str, object] = {
        "name": "Welcome email",
        "channel": "email",
        "subject": "Hi {{ first_name }}",
        "body": "Hello {{ first_name }} {{ last_name }}, your plan is {{ custom.plan }}.",
    }
    body.update(overrides)
    response = await client.post(TEMPLATES, json=body)
    assert response.status_code == 201, response.text
    return response.json()


async def test_create_template_with_first_version(db_client: AsyncClient) -> None:
    body = await create_template(db_client)

    assert body["current_version"]["version"] == 1
    assert body["version_count"] == 1
    assert body["current_version"]["subject"] == "Hi {{ first_name }}"


async def test_preview_renders_against_customer(
    db_client: AsyncClient, db_session: AsyncSession
) -> None:
    customer = await make_customer(db_session)
    template = await create_template(db_client)

    response = await db_client.post(
        f"{TEMPLATES}/{template['id']}/preview", json={"customer_id": str(customer.id)}
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["subject"] == "Hi Aisha"
    assert body["body"] == "Hello Aisha Khan, your plan is pro."
    assert body["missing_variables"] == []


async def test_preview_reports_missing_variable(
    db_client: AsyncClient, db_session: AsyncSession
) -> None:
    customer = await make_customer(db_session)
    template = await create_template(
        db_client, name="Missing var", body="Hi {{ first_name }} from {{ company }}."
    )

    response = await db_client.post(
        f"{TEMPLATES}/{template['id']}/preview", json={"customer_id": str(customer.id)}
    )

    assert response.status_code == 200
    body = response.json()
    assert body["missing_variables"] == ["company"]
    assert "[[missing:company]]" in body["body"]


async def test_preview_accepts_extra_variables(
    db_client: AsyncClient, db_session: AsyncSession
) -> None:
    customer = await make_customer(db_session)
    template = await create_template(
        db_client, name="Extra", body="Hi {{ first_name }} from {{ company }}."
    )

    response = await db_client.post(
        f"{TEMPLATES}/{template['id']}/preview",
        json={"customer_id": str(customer.id), "extra_variables": {"company": "Acme"}},
    )

    assert response.json()["body"] == "Hi Aisha from Acme."
    assert response.json()["missing_variables"] == []


async def test_new_version_becomes_current(
    db_client: AsyncClient, db_session: AsyncSession
) -> None:
    customer = await make_customer(db_session)
    template = await create_template(db_client)
    first_version_id = template["current_version"]["id"]

    added = await db_client.post(
        f"{TEMPLATES}/{template['id']}/versions",
        json={"subject": "Welcome back {{ first_name }}", "body": "Second body."},
    )
    assert added.status_code == 201, added.text
    assert added.json()["version"] == 2

    fetched = await db_client.get(f"{TEMPLATES}/{template['id']}")
    assert fetched.json()["version_count"] == 2
    assert fetched.json()["current_version"]["id"] == added.json()["id"]

    versions = await db_client.get(f"{TEMPLATES}/{template['id']}/versions")
    assert [item["version"] for item in versions.json()] == [1, 2]

    old = await db_client.post(
        f"{TEMPLATES}/{template['id']}/preview",
        json={"customer_id": str(customer.id), "version_id": first_version_id},
    )
    assert old.json()["version"] == 1


async def test_unknown_version_returns_404(
    db_client: AsyncClient, db_session: AsyncSession
) -> None:
    customer = await make_customer(db_session)
    template = await create_template(db_client)

    response = await db_client.post(
        f"{TEMPLATES}/{template['id']}/preview",
        json={
            "customer_id": str(customer.id),
            "version_id": "00000000-0000-0000-0000-000000000000",
        },
    )

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "TEMPLATE_VERSION_NOT_FOUND"


async def test_preview_for_unknown_customer_returns_404(db_client: AsyncClient) -> None:
    template = await create_template(db_client)

    response = await db_client.post(
        f"{TEMPLATES}/{template['id']}/preview",
        json={"customer_id": "00000000-0000-0000-0000-000000000000"},
    )

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "CUSTOMER_NOT_FOUND"


@pytest.mark.parametrize("body", ["Hello {{ first_name ", "{% for x in %}"])
async def test_syntax_error_is_rejected(db_client: AsyncClient, body: str) -> None:
    response = await db_client.post(
        TEMPLATES, json={"name": "broken", "channel": "email", "body": body}
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "INVALID_TEMPLATE"


async def test_sandbox_blocks_python_access(
    db_client: AsyncClient, db_session: AsyncSession
) -> None:
    customer = await make_customer(db_session)
    template = await create_template(db_client, name="sandbox", body="{{ ''.__class__.__mro__ }}")

    response = await db_client.post(
        f"{TEMPLATES}/{template['id']}/preview", json={"customer_id": str(customer.id)}
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] in {"UNSAFE_TEMPLATE", "INVALID_TEMPLATE"}


async def test_viewer_can_read_but_not_create(
    viewer_client: AsyncClient, db_client: AsyncClient
) -> None:
    await create_template(db_client)

    assert (await viewer_client.get(TEMPLATES)).status_code == 200
    blocked = await viewer_client.post(
        TEMPLATES, json={"name": "no", "channel": "email", "body": "x"}
    )
    assert blocked.status_code == 403
