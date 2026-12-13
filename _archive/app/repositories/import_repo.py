"""SQL for import jobs."""

from __future__ import annotations

import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.customer import Customer
from app.models.import_job import ImportJob, ImportRowError


class ImportJobRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, job_id: uuid.UUID) -> ImportJob | None:
        return await self.session.get(ImportJob, job_id)

    async def list_all(self, *, limit: int = 50) -> list[ImportJob]:
        return list(
            (
                await self.session.scalars(
                    select(ImportJob).order_by(ImportJob.created_at.desc()).limit(limit)
                )
            ).all()
        )

    async def existing_emails(self, emails: list[str]) -> set[str]:
        if not emails:
            return set()
        rows = await self.session.scalars(
            select(func.lower(Customer.email)).where(
                func.lower(Customer.email).in_([email.lower() for email in emails]),
                Customer.deleted_at.is_(None),
            )
        )
        return set(rows.all())

    async def errors(self, job_id: uuid.UUID, *, limit: int = 1000) -> list[ImportRowError]:
        return list(
            (
                await self.session.scalars(
                    select(ImportRowError)
                    .where(ImportRowError.job_id == job_id)
                    .order_by(ImportRowError.row_number)
                    .limit(limit)
                )
            ).all()
        )
