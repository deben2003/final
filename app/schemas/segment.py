"""Segment request and response schemas."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.models.segment import Segment


class RuleLeaf(BaseModel):
    field: str = Field(min_length=1, max_length=80)
    operator: str = Field(min_length=1, max_length=20)
    value: Any = None


class RuleGroup(BaseModel):
    op: Literal["AND", "OR"]
    children: list[RuleNode] = Field(min_length=1, max_length=25)


RuleNode = RuleGroup | RuleLeaf
RuleGroup.model_rebuild()


class SegmentCreate(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    description: str | None = Field(default=None, max_length=1000)
    rules: RuleNode


class SegmentUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    description: str | None = Field(default=None, max_length=1000)
    rules: RuleNode | None = None


class SegmentRead(BaseModel):
    id: uuid.UUID
    name: str
    description: str | None
    rules: dict[str, Any]
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_model(cls, segment: Segment) -> SegmentRead:
        return cls(
            id=segment.id,
            name=segment.name,
            description=segment.description,
            rules=segment.rules,
            created_at=segment.created_at,
            updated_at=segment.updated_at,
        )


class SegmentCount(BaseModel):
    segment_id: uuid.UUID
    channel: str | None
    count: int


class SegmentPreviewRequest(BaseModel):
    rules: RuleNode
    channel: Literal["email", "sms", "push"] | None = None
    sample_size: int = Field(default=5, ge=0, le=25)


class SegmentPreview(BaseModel):
    channel: str | None
    count: int
    sample: list[dict[str, Any]]
