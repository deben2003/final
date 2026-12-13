"""Sequences: steps, enrollments, and a scheduler that advances due rows.

An enrollment is the whole state: `current_step` is the next step to fire and
`next_run_at` is when. No coroutine waits between steps.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ConflictError, NotFoundError, ValidationFailedError
from app.events.outbox import record_event
from app.models.event import SEQUENCE_STEP_DUE
from app.models.sequence import ACTIVE, COMPLETED, Sequence, SequenceEnrollment, SequenceStep
from app.repositories.sequence_repo import SequenceRepository
from app.schemas.sequence import SequenceCreate, SequenceStepInput
from app.services.audit import Actor


@dataclass
class AdvanceResult:
    advanced: int = 0
    completed: int = 0


def _aware(moment: datetime) -> datetime:
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


class SequenceService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repo = SequenceRepository(session)

    async def get(self, sequence_id: uuid.UUID) -> Sequence:
        sequence = await self.repo.get(sequence_id)
        if sequence is None:
            raise NotFoundError("Sequence not found.", code="SEQUENCE_NOT_FOUND")
        return sequence

    async def list_sequences(self, *, limit: int = 100) -> list[Sequence]:
        return await self.repo.list_all(limit=limit)

    async def create(self, payload: SequenceCreate, actor: Actor | None) -> Sequence:
        if await self.repo.get_by_name(payload.name) is not None:
            raise ConflictError(
                "A sequence with this name already exists.", code="SEQUENCE_NAME_CONFLICT"
            )
        await self._validate_steps(payload.steps)

        sequence = Sequence(
            name=payload.name.strip(),
            description=payload.description,
            created_by=actor.id if actor else None,
        )
        sequence.steps = [
            SequenceStep(
                position=position,
                channel=step.channel,
                delay_days=step.delay_days,
                template_version_id=step.template_version_id,
            )
            for position, step in enumerate(payload.steps)
        ]
        self.session.add(sequence)
        await self.session.commit()
        return await self.get(sequence.id)

    async def enroll(self, sequence_id: uuid.UUID, customer_id: uuid.UUID) -> SequenceEnrollment:
        sequence = await self.get(sequence_id)
        if not sequence.steps:
            raise ConflictError(
                "A sequence needs at least one step before it can enroll anyone.",
                code="SEQUENCE_EMPTY",
            )
        if await self.repo.customer(customer_id) is None:
            raise NotFoundError("Customer not found.", code="CUSTOMER_NOT_FOUND")
        if await self.repo.enrollment(sequence_id, customer_id) is not None:
            raise ConflictError(
                "This customer is already in the sequence.", code="SEQUENCE_ALREADY_ENROLLED"
            )

        now = datetime.now(UTC)
        enrollment = SequenceEnrollment(
            sequence_id=sequence.id,
            customer_id=customer_id,
            status=ACTIVE,
            current_step=0,
            next_run_at=now + timedelta(days=sequence.steps[0].delay_days),
        )
        self.session.add(enrollment)
        await self.session.commit()
        return enrollment

    async def enrollments(
        self, sequence_id: uuid.UUID, *, limit: int, offset: int
    ) -> tuple[list[SequenceEnrollment], int]:
        await self.get(sequence_id)
        return await self.repo.enrollments_page(sequence_id, limit=limit, offset=offset)

    async def advance(self, *, limit: int = 100, now: datetime | None = None) -> AdvanceResult:
        """Fire every due step once and move the cursor forward."""
        moment = now or datetime.now(UTC)
        rows = await self.repo.due_enrollments(now=moment, limit=limit)
        result = AdvanceResult()
        for enrollment in rows:
            sequence = await self.get(enrollment.sequence_id)
            steps = sequence.steps
            if enrollment.current_step >= len(steps):
                self._complete(enrollment, moment)
                result.completed += 1
                continue

            step = steps[enrollment.current_step]
            record_event(
                self.session,
                kind=SEQUENCE_STEP_DUE,
                aggregate_type="sequence_enrollment",
                aggregate_id=enrollment.id,
                payload={
                    "sequence_id": str(sequence.id),
                    "customer_id": str(enrollment.customer_id),
                    "step_position": step.position,
                    "channel": step.channel,
                    "template_version_id": (
                        str(step.template_version_id) if step.template_version_id else None
                    ),
                },
            )
            enrollment.current_step += 1
            result.advanced += 1
            if enrollment.current_step >= len(steps):
                self._complete(enrollment, moment)
                result.completed += 1
            else:
                next_step = steps[enrollment.current_step]
                enrollment.next_run_at = moment + timedelta(days=next_step.delay_days)
        await self.session.commit()
        return result

    async def stop(self, sequence_id: uuid.UUID, customer_id: uuid.UUID, reason: str) -> None:
        enrollment = await self.repo.enrollment(sequence_id, customer_id)
        if enrollment is None:
            raise NotFoundError(
                "This customer is not in the sequence.", code="SEQUENCE_ENROLLMENT_NOT_FOUND"
            )
        enrollment.status = "stopped"
        enrollment.next_run_at = None
        enrollment.stopped_reason = reason[:200]
        await self.session.commit()

    # -- helpers -------------------------------------------------------

    @staticmethod
    def _complete(enrollment: SequenceEnrollment, moment: datetime) -> None:
        enrollment.status = COMPLETED
        enrollment.completed_at = moment
        enrollment.next_run_at = None

    async def _validate_steps(self, steps: list[SequenceStepInput]) -> None:
        version_ids = [step.template_version_id for step in steps if step.template_version_id]
        channels = await self.repo.template_channels(version_ids)
        for index, step in enumerate(steps):
            if step.template_version_id is None:
                continue
            channel = channels.get(step.template_version_id)
            if channel is None:
                raise ValidationFailedError(
                    "A step points to a template version that does not exist.",
                    code="SEQUENCE_UNKNOWN_TEMPLATE_VERSION",
                    details={"position": index},
                )
            if channel != step.channel:
                raise ValidationFailedError(
                    "A step template channel must match the step channel.",
                    code="SEQUENCE_CHANNEL_MISMATCH",
                    details={"position": index, "template_channel": channel},
                )


__all__ = ["AdvanceResult", "SequenceService", "_aware"]
