from __future__ import annotations

import asyncio
import uuid
from pathlib import Path
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models.customer import Customer, CustomerConsent, CustomerTag
from app.models.report import Report

CAMPAIGNS = "/api/v1/campaigns"
SEGMENTS = "/api/v1/segments"
REPORTS = "/api/v1/reports"

VIP_RULE = {"field": "tags", "operator": "has", "value": "vip"}


@pytest.fixture
def report_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Reports write to a temp folder and the child process reads the test DB."""
    settings = get_settings()
    monkeypatch.setattr(settings, "report_storage_dir", str(tmp_path))
    monkeypatch.setattr(settings, "database_url", settings.test_database_url)
    monkeypatch.setattr(settings, "mock_failure_rate", 0.0)
    monkeypatch.setattr(settings, "mock_bounce_rate", 0.0)
    monkeypatch.setattr(settings, "worker_rate_per_second", 0.0)
    return tmp_path


async def make_campaign(client: AsyncClient, session: AsyncSession, name: str) -> dict[str, Any]:
    session.add(
        Customer(
            email=f"{name.replace(' ', '')}@example.com",
            custom_attributes={},
            tags=[CustomerTag(tag="vip")],
            consents=[CustomerConsent(channel="email", status="granted")],
        )
    )
    await session.commit()
    segment = await client.post(SEGMENTS, json={"name": f"{name} seg", "rules": VIP_RULE})
    created = await client.post(
        CAMPAIGNS,
        json={"name": name, "channel": "email", "segment_ids": [segment.json()["id"]]},
    )
    assert created.status_code == 201, created.text
    campaign_id = created.json()["id"]
    launched = await client.post(f"{CAMPAIGNS}/{campaign_id}/launch")
    assert launched.status_code == 200, launched.text
    return created.json()


async def test_report_is_generated_and_downloadable(
    db_client: AsyncClient, db_session: AsyncSession, report_env: Path
) -> None:
    campaign = await make_campaign(db_client, db_session, "report me")

    created = await db_client.post(REPORTS, json={"campaign_id": campaign["id"]})
    assert created.status_code == 202, created.text
    report_id = created.json()["id"]
    assert created.json()["status"] == "queued"

    fetched = await db_client.get(f"{REPORTS}/{report_id}")
    assert fetched.status_code == 200, fetched.text
    body = fetched.json()
    assert body["status"] == "completed", body["error_message"]
    assert body["campaign_id"] == campaign["id"]
    assert body["row_count"] >= 1
    assert body["finished_at"] is not None

    files = await asyncio.to_thread(lambda: list(report_env.glob("*.csv")))
    assert len(files) == 1
    assert (await asyncio.to_thread(files[0].stat)).st_size > 0

    download = await db_client.get(f"{REPORTS}/{report_id}/download")
    assert download.status_code == 200
    assert download.headers["content-type"].startswith("text/csv")
    text = download.text
    header, first_row = text.splitlines()[:2]
    assert header.startswith("type,key,audience,sent,delivered,opened,clicked")
    assert first_row.startswith("campaign,")

    listing = await db_client.get(REPORTS)
    assert report_id in [row["id"] for row in listing.json()]


async def test_a_report_that_is_not_ready_cannot_be_downloaded(
    db_client: AsyncClient, db_session: AsyncSession, report_env: Path
) -> None:
    campaign = await make_campaign(db_client, db_session, "not ready")
    report = Report(
        kind="campaign_summary",
        campaign_id=uuid.UUID(campaign["id"]),
        status="queued",
    )
    db_session.add(report)
    await db_session.commit()

    response = await db_client.get(f"{REPORTS}/{report.id}/download")

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "REPORT_NOT_READY"
    assert response.json()["error"]["details"]["status"] == "queued"


async def test_unknown_report_and_campaign(
    db_client: AsyncClient, db_session: AsyncSession, report_env: Path
) -> None:
    missing = await db_client.get(f"{REPORTS}/{uuid.uuid4()}")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "REPORT_NOT_FOUND"

    created = await db_client.post(REPORTS, json={"campaign_id": str(uuid.uuid4())})
    assert created.status_code == 404
    assert created.json()["error"]["code"] == "CAMPAIGN_NOT_FOUND"


async def test_report_file_that_vanished_is_a_404(
    db_client: AsyncClient, db_session: AsyncSession, report_env: Path
) -> None:
    campaign = await make_campaign(db_client, db_session, "gone file")
    created = await db_client.post(REPORTS, json={"campaign_id": campaign["id"]})
    report_id = created.json()["id"]
    files = await asyncio.to_thread(lambda: list(report_env.glob("*.csv")))
    for path in files:
        await asyncio.to_thread(path.unlink)

    response = await db_client.get(f"{REPORTS}/{report_id}/download")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "REPORT_FILE_MISSING"


async def test_viewer_can_download_but_not_start_a_report(
    db_client: AsyncClient,
    viewer_client: AsyncClient,
    db_session: AsyncSession,
    report_env: Path,
) -> None:
    campaign = await make_campaign(db_client, db_session, "viewer report")
    created = await db_client.post(REPORTS, json={"campaign_id": campaign["id"]})
    report_id = created.json()["id"]

    blocked = await viewer_client.post(REPORTS, json={"campaign_id": campaign["id"]})
    assert blocked.status_code == 403
    assert blocked.json()["error"]["code"] == "ROLE_REQUIRED"

    assert (await viewer_client.get(f"{REPORTS}/{report_id}")).status_code == 200
    assert (await viewer_client.get(f"{REPORTS}/{report_id}/download")).status_code == 200
    assert (await viewer_client.get(REPORTS)).status_code == 200
