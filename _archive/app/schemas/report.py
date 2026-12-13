"""Report request and response schemas."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel

from app.models.report import Report


class ReportCreate(BaseModel):
    campaign_id: uuid.UUID


class ReportCreated(BaseModel):
    id: uuid.UUID
    status: str


class ReportRead(BaseModel):
    id: uuid.UUID
    kind: str
    campaign_id: uuid.UUID | None
    status: str
    row_count: int
    error_message: str | None
    requested_by: uuid.UUID | None
    finished_at: datetime | None
    created_at: datetime

    @classmethod
    def from_model(cls, report: Report) -> ReportRead:
        return cls(
            id=report.id,
            kind=report.kind,
            campaign_id=report.campaign_id,
            status=report.status,
            row_count=report.row_count,
            error_message=report.error_message,
            requested_by=report.requested_by,
            finished_at=report.finished_at,
            created_at=report.created_at,
        )
