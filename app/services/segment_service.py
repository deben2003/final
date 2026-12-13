"""Segment rules: validate, store, count members."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ConflictError, NotFoundError
from app.models.segment import Segment
from app.repositories.segment_repo import SegmentRepository
from app.schemas.segment import SegmentCreate, SegmentUpdate
from app.segment_rules import compile_rules, consent_granted
from app.services.audit import Actor, record_audit


class SegmentService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repo = SegmentRepository(session)

    async def get(self, segment_id: uuid.UUID) -> Segment:
        segment = await self.repo.get(segment_id)
        if segment is None:
            raise NotFoundError("Segment not found.", code="SEGMENT_NOT_FOUND")
        return segment

    async def list_segments(self, *, limit: int = 100) -> list[Segment]:
        return await self.repo.list_all(limit=limit)

    async def create(self, payload: SegmentCreate, actor: Actor | None) -> Segment:
        rules = payload.rules.model_dump()
        compile_rules(rules)  # reject unknown fields and operators here
        if await self.repo.get_by_name(payload.name) is not None:
            raise ConflictError("A segment with this name already exists.", code="NAME_CONFLICT")

        segment = Segment(
            name=payload.name.strip(),
            description=payload.description,
            rules=rules,
            created_by=actor.id if actor else None,
        )
        self.session.add(segment)
        await self.session.flush()
        record_audit(
            self.session,
            actor=actor,
            action="create",
            target_type="segment",
            target_id=segment.id,
            changes={"name": segment.name},
        )
        await self.session.commit()
        await self.session.refresh(segment)
        return segment

    async def update(
        self, segment_id: uuid.UUID, payload: SegmentUpdate, actor: Actor | None
    ) -> Segment:
        segment = await self.get(segment_id)
        fields = payload.model_fields_set

        if "rules" in fields and payload.rules is not None:
            rules = payload.rules.model_dump()
            compile_rules(rules)
            segment.rules = rules
        if "name" in fields and payload.name and payload.name != segment.name:
            other = await self.repo.get_by_name(payload.name)
            if other is not None and other.id != segment.id:
                raise ConflictError(
                    "A segment with this name already exists.", code="NAME_CONFLICT"
                )
            segment.name = payload.name.strip()
        if "description" in fields:
            segment.description = payload.description

        record_audit(
            self.session,
            actor=actor,
            action="update",
            target_type="segment",
            target_id=segment.id,
            changes={"fields": sorted(fields)},
        )
        await self.session.commit()
        await self.session.refresh(segment)
        return segment

    async def delete(self, segment_id: uuid.UUID, actor: Actor | None) -> None:
        segment = await self.get(segment_id)
        await self.session.delete(segment)
        record_audit(
            self.session,
            actor=actor,
            action="delete",
            target_type="segment",
            target_id=segment_id,
            changes={"name": segment.name},
        )
        await self.session.commit()

    async def count(self, segment_id: uuid.UUID, channel: str | None) -> int:
        segment = await self.get(segment_id)
        return await self.repo.count_members(segment.rules, channel)

    async def preview(
        self, rules: dict[str, Any], channel: str | None, sample_size: int
    ) -> tuple[int, list[dict[str, Any]]]:
        compile_rules(rules)
        channel = channel if channel is not None else None
        count = await self.repo.count_members(rules, channel)
        sample = await self.repo.sample_members(rules, channel, sample_size)
        return count, [
            {
                "id": str(customer.id),
                "email": customer.email,
                "tags": [t.tag for t in customer.tags],
            }
            for customer in sample
        ]


__all__ = ["SegmentService", "consent_granted"]
