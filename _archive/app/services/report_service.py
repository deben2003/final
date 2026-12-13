"""Report jobs: a row now, a CSV from a process pool, the file when it is done.

Only plain values cross into the child process: ids, the database URL and the
output path. The child opens its own engine, so no session is shared.
"""

from __future__ import annotations

import asyncio
import csv
import logging
import uuid
from concurrent.futures import ProcessPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from anyio import to_thread
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import get_settings
from app.core.errors import ConflictError, NotFoundError
from app.models.campaign import Campaign
from app.models.report import CAMPAIGN_SUMMARY, COMPLETED, FAILED, QUEUED, RUNNING, Report
from app.repositories.analytics_repo import COUNT_NAMES, AnalyticsRepository
from app.repositories.campaign_repo import CampaignRepository
from app.repositories.report_repo import ReportRepository
from app.schemas.report import ReportCreate
from app.services.analytics_service import rates
from app.services.audit import Actor, record_audit

logger = logging.getLogger(__name__)

HEADER = [
    "type",
    "key",
    *COUNT_NAMES,
    "delivery_rate",
    "open_rate",
    "click_rate",
    "engagement_score",
]


def _row(counts: dict[str, Any], *, kind: str, key: str) -> list[Any]:
    """One CSV line: the same columns for the campaign and for each variant."""
    scored = rates({name: int(counts[name]) for name in COUNT_NAMES})
    return [
        kind,
        key,
        *(counts[name] for name in COUNT_NAMES),
        scored["delivery_rate"],
        scored["open_rate"],
        scored["click_rate"],
        scored["engagement_score"],
    ]


def _output_path(report_id: uuid.UUID, directory: str) -> Path:
    return Path(directory) / f"{report_id}.csv"


def _generate(payload: dict[str, Any]) -> dict[str, Any]:
    """Child process: connect, aggregate, write the CSV, return plain data."""
    return asyncio.run(_generate_async(payload))


async def _generate_async(payload: dict[str, Any]) -> dict[str, Any]:
    engine = create_async_engine(str(payload["database_url"]))
    try:
        maker = async_sessionmaker(engine, expire_on_commit=False)
        async with maker() as session:
            campaign_id = uuid.UUID(str(payload["campaign_id"]))
            repo = AnalyticsRepository(session)
            metrics = await repo.campaign_metrics(campaign_id)
            variants = await repo.variant_metrics(campaign_id)
            name = await session.scalar(select(Campaign.name).where(Campaign.id == campaign_id))
        rows = [_row(metrics, kind="campaign", key=name or str(campaign_id))]
        rows += [_row(row, kind="variant", key=row["name"]) for row in variants]

        path = Path(str(payload["output_path"]))
        path.parent.mkdir(parents=True, exist_ok=True)
        partial = path.with_suffix(".part")
        with partial.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(HEADER)
            writer.writerows(rows)
        partial.replace(path)
        return {"status": COMPLETED, "row_count": len(rows), "path": str(path)}
    except Exception as exc:  # the child reports, the parent records
        logger.warning("report_generation_failed", extra={"reason": str(exc)}, exc_info=True)
        return {"status": FAILED, "row_count": 0, "error": str(exc)[:500]}
    finally:
        await engine.dispose()


_pool: ProcessPoolExecutor | None = None


def _run_in_pool(payload: dict[str, Any]) -> dict[str, Any]:
    """One pool for the process, not one per report. A broken pool is replaced."""
    global _pool
    if _pool is None:
        _pool = ProcessPoolExecutor(max_workers=1)
    try:
        return _pool.submit(_generate, payload).result(timeout=int(payload["timeout_seconds"]))
    except BaseException:
        _pool.shutdown(wait=False, cancel_futures=True)
        _pool = None
        raise


class ReportService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repo = ReportRepository(session)
        self.campaigns = CampaignRepository(session)

    async def create(self, payload: ReportCreate, actor: Actor | None) -> Report:
        campaign = await self.campaigns.get(payload.campaign_id)
        if campaign is None:
            raise NotFoundError("Campaign not found.", code="CAMPAIGN_NOT_FOUND")
        report = Report(
            kind=CAMPAIGN_SUMMARY,
            campaign_id=campaign.id,
            status=QUEUED,
            requested_by=actor.id if actor else None,
        )
        self.session.add(report)
        await self.session.flush()
        record_audit(
            self.session,
            actor=actor,
            action="create",
            target_type="report",
            target_id=report.id,
            changes={"campaign_id": str(campaign.id)},
        )
        await self.session.commit()
        return report

    async def get(self, report_id: uuid.UUID) -> Report:
        report = await self.repo.get(report_id)
        if report is None:
            raise NotFoundError("Report not found.", code="REPORT_NOT_FOUND")
        return report

    async def list_reports(self, *, limit: int = 50) -> list[Report]:
        return await self.repo.list_all(limit=limit)

    async def download_path(self, report_id: uuid.UUID) -> Path:
        report = await self.get(report_id)
        if report.status != COMPLETED or not report.file_path:
            raise ConflictError(
                "The report is not ready yet.",
                code="REPORT_NOT_READY",
                details={"status": report.status},
            )
        path = Path(report.file_path)
        if not await to_thread.run_sync(path.exists):
            raise NotFoundError("The report file is gone.", code="REPORT_FILE_MISSING")
        return path

    async def run(self, report_id: uuid.UUID) -> None:
        """Background entry. Uses the caller's session for the status trail."""
        settings = get_settings()
        report = await self.repo.get(report_id)
        if report is None or report.campaign_id is None:
            logger.warning("report_missing", extra={"report_id": str(report_id)})
            return
        report.status = RUNNING
        await self.session.commit()

        payload: dict[str, Any] = {
            "campaign_id": str(report.campaign_id),
            "database_url": settings.database_url,
            "output_path": str(_output_path(report.id, settings.report_storage_dir)),
            "timeout_seconds": settings.report_process_timeout_seconds,
        }
        try:
            outcome = await asyncio.to_thread(_run_in_pool, payload)
        except Exception as exc:  # timeout or a dead pool: report it, do not hang
            outcome = {"status": FAILED, "row_count": 0, "error": str(exc)[:500]}

        report = await self.repo.get(report_id)
        if report is None:
            return
        report.status = str(outcome["status"])
        report.row_count = int(outcome.get("row_count", 0))
        report.file_path = str(outcome.get("path")) if outcome.get("path") else None
        report.error_message = outcome.get("error")
        report.finished_at = datetime.now(UTC)
        await self.session.commit()


__all__ = ["HEADER", "ReportService", "_generate", "_run_in_pool"]
