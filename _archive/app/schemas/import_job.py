"""Import job request and response schemas."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel

from app.models.import_job import ImportJob


class ImportJobRead(BaseModel):
    id: uuid.UUID
    filename: str
    status: str
    total_rows: int
    created_rows: int
    duplicate_rows: int
    error_rows: int
    error_message: str | None
    has_error_report: bool
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None

    @classmethod
    def from_model(cls, job: ImportJob) -> ImportJobRead:
        return cls(
            id=job.id,
            filename=job.filename,
            status=job.status,
            total_rows=job.total_rows,
            created_rows=job.created_rows,
            duplicate_rows=job.duplicate_rows,
            error_rows=job.error_rows,
            error_message=job.error_message,
            has_error_report=job.error_report_path is not None,
            created_at=job.created_at,
            started_at=job.started_at,
            finished_at=job.finished_at,
        )


class ImportJobCreated(BaseModel):
    id: uuid.UUID
    status: str
    filename: str
