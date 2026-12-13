"""SQL for sequences and their enrollments."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.customer import Customer
from app.models.sequence import Sequence, SequenceEnrollment
from app.models.template import Template, TemplateVersion


class SequenceRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, sequence_id: uuid.UUID) -> Sequence | None:
        return await self.session.scalar(
            select(Sequence).options(selectinload(Sequence.steps)).where(Sequence.id == sequence_id)
        )

    async def get_by_name(self, name: str) -> Sequence | None:
        return await self.session.scalar(
            select(Sequence).where(func.lower(Sequence.name) == name.strip().lower())
        )

    async def list_all(self, *, limit: int = 100) -> list[Sequence]:
        rows = await self.session.scalars(
            select(Sequence)
            .options(selectinload(Sequence.steps))
            .order_by(Sequence.created_at.desc())
            .limit(limit)
        )
        return list(rows.all())

    async def customer(self, customer_id: uuid.UUID) -> Customer | None:
        return await self.session.scalar(
            select(Customer).where(Customer.id == customer_id, Customer.deleted_at.is_(None))
        )

    async def enrollment(
        self, sequence_id: uuid.UUID, customer_id: uuid.UUID
    ) -> SequenceEnrollment | None:
        return await self.session.scalar(
            select(SequenceEnrollment).where(
                SequenceEnrollment.sequence_id == sequence_id,
                SequenceEnrollment.customer_id == customer_id,
            )
        )

    async def enrollments_page(
        self, sequence_id: uuid.UUID, *, limit: int, offset: int
    ) -> tuple[list[SequenceEnrollment], int]:
        total = int(
            await self.session.scalar(
                select(func.count())
                .select_from(SequenceEnrollment)
                .where(SequenceEnrollment.sequence_id == sequence_id)
            )
            or 0
        )
        rows = await self.session.scalars(
            select(SequenceEnrollment)
            .where(SequenceEnrollment.sequence_id == sequence_id)
            .order_by(SequenceEnrollment.enrolled_at, SequenceEnrollment.id)
            .limit(limit)
            .offset(offset)
        )
        return list(rows.all()), total

    async def due_enrollments(self, *, now: datetime, limit: int) -> list[SequenceEnrollment]:
        """Active rows whose next step is due, locked for this worker only."""
        rows = await self.session.scalars(
            select(SequenceEnrollment)
            .where(
                SequenceEnrollment.status == "active",
                SequenceEnrollment.next_run_at.is_not(None),
                SequenceEnrollment.next_run_at <= now,
            )
            .order_by(SequenceEnrollment.next_run_at, SequenceEnrollment.id)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        return list(rows.all())

    async def template_channels(self, version_ids: list[uuid.UUID]) -> dict[uuid.UUID, str]:
        if not version_ids:
            return {}
        stmt = (
            select(TemplateVersion.id, Template.channel)
            .join(Template, Template.id == TemplateVersion.template_id)
            .where(TemplateVersion.id.in_(version_ids))
        )
        rows = await self.session.execute(stmt)
        return {row[0]: row[1] for row in rows}

    @staticmethod
    def all_query() -> Select[Sequence]:
        return select(Sequence).order_by(Sequence.created_at.desc())
