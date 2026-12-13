"""Sequence request and response schemas."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.models.sequence import Sequence, SequenceEnrollment, SequenceStep


class SequenceStepInput(BaseModel):
    channel: Literal["email", "sms", "push"]
    delay_days: int = Field(default=0, ge=0, le=365)
    template_version_id: uuid.UUID | None = None


class SequenceCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=2000)
    steps: list[SequenceStepInput] = Field(min_length=1, max_length=25)


class SequenceStepRead(BaseModel):
    id: uuid.UUID
    position: int
    channel: str
    delay_days: int
    template_version_id: uuid.UUID | None

    @classmethod
    def from_model(cls, step: SequenceStep) -> SequenceStepRead:
        return cls(
            id=step.id,
            position=step.position,
            channel=step.channel,
            delay_days=step.delay_days,
            template_version_id=step.template_version_id,
        )


class SequenceRead(BaseModel):
    id: uuid.UUID
    name: str
    description: str | None
    steps: list[SequenceStepRead]
    created_at: datetime

    @classmethod
    def from_model(cls, sequence: Sequence) -> SequenceRead:
        return cls(
            id=sequence.id,
            name=sequence.name,
            description=sequence.description,
            steps=[
                SequenceStepRead.from_model(step)
                for step in sorted(sequence.steps, key=lambda row: row.position)
            ],
            created_at=sequence.created_at,
        )


class EnrollmentCreate(BaseModel):
    customer_id: uuid.UUID


class EnrollmentRead(BaseModel):
    id: uuid.UUID
    sequence_id: uuid.UUID
    customer_id: uuid.UUID
    status: str
    current_step: int
    next_run_at: datetime | None
    enrolled_at: datetime
    completed_at: datetime | None
    stopped_reason: str | None

    @classmethod
    def from_model(cls, row: SequenceEnrollment) -> EnrollmentRead:
        return cls(
            id=row.id,
            sequence_id=row.sequence_id,
            customer_id=row.customer_id,
            status=row.status,
            current_step=row.current_step,
            next_run_at=row.next_run_at,
            enrolled_at=row.enrolled_at,
            completed_at=row.completed_at,
            stopped_reason=row.stopped_reason,
        )


class EnrollmentList(BaseModel):
    items: list[EnrollmentRead]
    total: int
    limit: int
    offset: int


class AdvanceResultRead(BaseModel):
    advanced: int
    completed: int


class EnrollmentStop(BaseModel):
    reason: str = Field(min_length=1, max_length=200)
