from __future__ import annotations

from httpx import AsyncClient

BASE = "/api/v1/customers"


def payload(email: str, **overrides: object) -> dict[str, object]:
    body: dict[str, object] = {"email": email}
    body.update(overrides)
    return body


async def create(client: AsyncClient, email: str, **overrides: object) -> dict:
    response = await client.post(BASE, json=payload(email, **overrides))
    assert response.status_code == 201, response.text
    return response.json()


async def test_create_returns_full_customer_shape(db_client: AsyncClient) -> None:
    response = await db_client.post(
        BASE,
        json=payload(
            "Aisha.Khan@Example.com",
            first_name="Aisha",
            last_name="Khan",
            tags=["VIP", " vip ", "Newsletter"],
            custom_attributes={"plan": "pro", "country": "IN"},
            consents=[{"channel": "email", "status": "granted", "source": "signup"}],
        ),
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["email"] == "aisha.khan@example.com"
    assert body["tags"] == ["newsletter", "vip"]
    assert body["consents"] == {"email": "granted", "sms": "not_set", "push": "not_set"}
    assert body["custom_attributes"] == {"plan": "pro", "country": "IN"}
    assert body["id"]
    assert body["created_at"]


async def test_duplicate_live_email_returns_409(db_client: AsyncClient) -> None:
    await create(db_client, "dup@example.com")

    response = await db_client.post(BASE, json=payload("dup@example.com"))

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "EMAIL_CONFLICT"


async def test_invalid_email_returns_422(db_client: AsyncClient) -> None:
    response = await db_client.post(BASE, json=payload("not-an-email"))

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"
    assert response.json()["error"]["details"][0]["field"] == "email"


async def test_get_unknown_customer_returns_404(db_client: AsyncClient) -> None:
    response = await db_client.get(f"{BASE}/00000000-0000-0000-0000-000000000000")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "CUSTOMER_NOT_FOUND"


async def test_soft_delete_hides_customer_and_frees_the_email(db_client: AsyncClient) -> None:
    created = await create(db_client, "reuse@example.com")
    customer_id = created["id"]

    deleted = await db_client.delete(f"{BASE}/{customer_id}")
    assert deleted.status_code == 204

    assert (await db_client.get(f"{BASE}/{customer_id}")).status_code == 404
    listing = await db_client.get(BASE)
    assert listing.json()["items"] == []

    again = await db_client.post(BASE, json=payload("reuse@example.com"))
    assert again.status_code == 201
    assert again.json()["id"] != customer_id

    audit = await db_client.get(BASE, params={"include_deleted": "true"})
    assert len(audit.json()["items"]) == 2


async def test_update_replaces_tags_and_consent(db_client: AsyncClient) -> None:
    created = await create(
        db_client,
        "update@example.com",
        tags=["old"],
        custom_attributes={"plan": "free"},
        consents=[{"channel": "email", "status": "granted"}],
    )

    response = await db_client.patch(
        f"{BASE}/{created['id']}",
        json={
            "first_name": "Ravi",
            "tags": ["new", "warm"],
            "custom_attributes": {"plan": "pro"},
            "consents": [{"channel": "email", "status": "revoked", "source": "preference"}],
        },
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["first_name"] == "Ravi"
    assert body["tags"] == ["new", "warm"]
    assert body["consents"]["email"] == "revoked"
    assert body["custom_attributes"] == {"plan": "pro"}


async def test_update_to_taken_email_returns_409(db_client: AsyncClient) -> None:
    await create(db_client, "taken@example.com")
    other = await create(db_client, "other@example.com")

    response = await db_client.patch(f"{BASE}/{other['id']}", json={"email": "taken@example.com"})

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "EMAIL_CONFLICT"


async def test_keyset_pagination_walks_every_row_once(db_client: AsyncClient) -> None:
    created_ids = set()
    for index in range(5):
        created_ids.add((await create(db_client, f"page{index}@example.com"))["id"])

    seen: list[str] = []
    cursor: str | None = None
    pages = 0
    while True:
        params: dict[str, object] = {"limit": 2, "sort": "newest"}
        if cursor:
            params["cursor"] = cursor
        response = await db_client.get(BASE, params=params)
        assert response.status_code == 200, response.text
        body = response.json()
        seen.extend(item["id"] for item in body["items"])
        pages += 1
        cursor = body["next_cursor"]
        if not body["has_more"]:
            break
        assert pages < 10

    assert pages == 3
    assert len(seen) == len(set(seen)) == 5
    assert set(seen) == created_ids


async def test_first_page_is_stable_when_repeated(db_client: AsyncClient) -> None:
    for index in range(4):
        await create(db_client, f"stable{index}@example.com")

    first = (await db_client.get(BASE, params={"limit": 2})).json()
    again = (await db_client.get(BASE, params={"limit": 2})).json()

    assert [item["id"] for item in first["items"]] == [item["id"] for item in again["items"]]
    assert first["next_cursor"] == again["next_cursor"]


async def test_email_sort_uses_its_own_cursor(db_client: AsyncClient) -> None:
    for email in ("c@example.com", "a@example.com", "b@example.com"):
        await create(db_client, email)

    page = (await db_client.get(BASE, params={"sort": "email_asc", "limit": 2})).json()
    assert [item["email"] for item in page["items"]] == ["a@example.com", "b@example.com"]

    next_page = (
        await db_client.get(
            BASE, params={"sort": "email_asc", "limit": 2, "cursor": page["next_cursor"]}
        )
    ).json()
    assert [item["email"] for item in next_page["items"]] == ["c@example.com"]


async def test_cursor_from_another_sort_is_rejected(db_client: AsyncClient) -> None:
    for index in range(3):
        await create(db_client, f"sort{index}@example.com")
    page = (await db_client.get(BASE, params={"limit": 1, "sort": "newest"})).json()

    response = await db_client.get(
        BASE, params={"sort": "email_asc", "cursor": page["next_cursor"]}
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "INVALID_CURSOR"


async def test_search_matches_email_and_name(db_client: AsyncClient) -> None:
    await create(db_client, "priya.sharma@example.com", first_name="Priya", last_name="Sharma")
    await create(db_client, "someone@other.com", first_name="Ravi", last_name="Menon")

    by_name = (await db_client.get(BASE, params={"q": "priya sha"})).json()
    by_email = (await db_client.get(BASE, params={"q": "other.com"})).json()

    assert [item["email"] for item in by_name["items"]] == ["priya.sharma@example.com"]
    assert [item["email"] for item in by_email["items"]] == ["someone@other.com"]


async def test_filter_by_tag_requires_every_tag(db_client: AsyncClient) -> None:
    await create(db_client, "both@example.com", tags=["vip", "newsletter"])
    await create(db_client, "one@example.com", tags=["vip"])
    await create(db_client, "none@example.com", tags=["cold"])

    vip = (await db_client.get(BASE, params={"tag": "vip"})).json()
    both = (await db_client.get(BASE, params=[("tag", "vip"), ("tag", "newsletter")])).json()

    assert len(vip["items"]) == 2
    assert [item["email"] for item in both["items"]] == ["both@example.com"]


async def test_filter_by_consent(db_client: AsyncClient) -> None:
    await create(db_client, "yes@example.com", consents=[{"channel": "sms", "status": "granted"}])
    await create(db_client, "no@example.com", consents=[{"channel": "sms", "status": "revoked"}])
    await create(db_client, "absent@example.com")

    granted = (await db_client.get(BASE, params={"channel": "sms", "consent": "granted"})).json()

    assert [item["email"] for item in granted["items"]] == ["yes@example.com"]


async def test_consent_filter_needs_both_parameters(db_client: AsyncClient) -> None:
    response = await db_client.get(BASE, params={"channel": "email"})

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "INVALID_CONSENT_FILTER"
