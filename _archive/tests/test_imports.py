from __future__ import annotations

import asyncio
import csv
import io
import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models.customer import Customer
from app.services.import_service import ImportService

IMPORTS = "/api/v1/imports"


@pytest.fixture
def import_env(monkeypatch: pytest.MonkeyPatch, tmp_path, db_session: AsyncSession):
    """Temp storage and a runner that processes the job on the test session."""
    settings = get_settings()
    monkeypatch.setattr(settings, "import_storage_dir", str(tmp_path))
    monkeypatch.setattr(settings, "import_chunk_size", 500)
    monkeypatch.setattr(settings, "import_max_bytes", 5 * 1024 * 1024)

    async def runner(job_id: uuid.UUID) -> None:
        await ImportService(db_session).process(job_id)

    monkeypatch.setattr("app.services.import_service.process_import_job", runner)
    return settings


async def upload(client: AsyncClient, text: str, name: str = "customers.csv"):
    return await client.post(IMPORTS, files={"file": (name, text.encode("utf-8"), "text/csv")})


async def wait_for(client: AsyncClient, job_id: str) -> dict:
    for _ in range(100):
        response = await client.get(f"{IMPORTS}/{job_id}")
        body = response.json()
        if body["status"] in {"completed", "failed"}:
            return body
        await asyncio.sleep(0.02)
    raise AssertionError(f"import job {job_id} did not finish")


async def test_import_counts_duplicates_and_errors(
    db_client: AsyncClient, db_session: AsyncSession, import_env
) -> None:
    db_session.add(Customer(email="existing@example.com"))
    await db_session.commit()

    csv_text = (
        "email,first_name,last_name,tags,email_consent,custom.plan\n"
        "a@example.com,A,One,vip;trial,granted,pro\n"
        "b@example.com,B,Two,,,free\n"
        "a@example.com,A,Again,,,\n"
        "existing@example.com,E,X,,,\n"
        "not-an-email,D,Four,,,\n"
    )

    created = await upload(db_client, csv_text)
    assert created.status_code == 202, created.text
    job = await wait_for(db_client, created.json()["id"])

    assert job["status"] == "completed", job
    assert job["total_rows"] == 5
    assert job["created_rows"] == 2
    assert job["duplicate_rows"] == 2
    assert job["error_rows"] == 1
    assert job["has_error_report"] is True

    listing = await db_client.get("/api/v1/customers", params={"q": "a@example.com"})
    imported = listing.json()["items"][0]
    assert imported["first_name"] == "A"
    assert imported["tags"] == ["trial", "vip"]
    assert imported["consents"]["email"] == "granted"
    assert imported["custom_attributes"] == {"plan": "pro"}


async def test_error_report_is_downloadable(db_client: AsyncClient, import_env) -> None:
    csv_text = "email\nok@example.com\nbad-email\nok@example.com\n"

    created = await upload(db_client, csv_text)
    job = await wait_for(db_client, created.json()["id"])
    assert job["status"] == "completed"

    report = await db_client.get(f"{IMPORTS}/{created.json()['id']}/errors.csv")
    assert report.status_code == 200
    assert report.headers["content-type"].startswith("text/csv")

    rows = list(csv.DictReader(io.StringIO(report.text)))
    assert [row["kind"] for row in rows] == ["invalid", "duplicate"]
    assert [row["row_number"] for row in rows] == ["3", "4"]
    assert "not valid" in rows[0]["message"]


async def test_clean_import_has_no_report(db_client: AsyncClient, import_env) -> None:
    created = await upload(db_client, "email\nclean@example.com\n")
    job = await wait_for(db_client, created.json()["id"])

    assert job["status"] == "completed"
    assert job["created_rows"] == 1
    assert job["has_error_report"] is False

    report = await db_client.get(f"{IMPORTS}/{created.json()['id']}/errors.csv")
    assert report.status_code == 404
    assert report.json()["error"]["code"] == "NO_ERROR_REPORT"


async def test_missing_email_column_fails_the_job(db_client: AsyncClient, import_env) -> None:
    created = await upload(db_client, "name,phone\nA,123\n")

    job = await wait_for(db_client, created.json()["id"])

    assert job["status"] == "failed"
    assert "email" in (job["error_message"] or "")


async def test_large_file_is_processed_in_chunks(
    db_client: AsyncClient, db_session: AsyncSession, import_env, monkeypatch
) -> None:
    monkeypatch.setattr(import_env, "import_chunk_size", 200)
    rows = ["email,first_name"] + [f"bulk{i}@example.com,Bulk{i}" for i in range(1200)]
    csv_text = "\n".join(rows) + "\n"

    created = await upload(db_client, csv_text)
    job = await wait_for(db_client, created.json()["id"])

    assert job["status"] == "completed", job
    assert job["total_rows"] == 1200
    assert job["created_rows"] == 1200
    assert job["error_rows"] == 0


async def test_unauthenticated_upload_is_rejected(client: AsyncClient) -> None:
    response = await client.post(
        IMPORTS, files={"file": ("c.csv", b"email\na@example.com\n", "text/csv")}
    )

    assert response.status_code == 401


async def test_viewer_cannot_start_import(viewer_client: AsyncClient) -> None:
    response = await viewer_client.post(
        IMPORTS, files={"file": ("c.csv", b"email\na@example.com\n", "text/csv")}
    )

    assert response.status_code == 403
