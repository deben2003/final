
"""Simple template request and response schemas for the POC."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.models.template import Template, TemplateVersion


MAX_BODY = 20000

ChannelLiteral = Literal["email", "sms", "push"]


class TemplateCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    channel: ChannelLiteral = "email"
    description: str | None = Field(default=None, max_length=1000)
    subject: str | None = Field(default=None, max_length=200)
    body: str = Field(min_length=1, max_length=MAX_BODY)


class TemplateUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=1000)
    channel: ChannelLiteral | None = None
    subject: str | None = Field(default=None, max_length=200)
    body: str | None = Field(default=None, min_length=1, max_length=MAX_BODY)


class TemplateRead(BaseModel):
    id: uuid.UUID
    name: str
    channel: str
    description: str | None
    subject: str | None
    body: str
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_model(cls, template: Template) -> TemplateRead:
        return cls(
            id=template.id,
            name=template.name,
            channel=template.channel,
            description=template.description,
            subject=template.subject,
            body=template.body,
            created_at=template.created_at,
            updated_at=template.updated_at,
        )


class TemplateVersionCreate(BaseModel):
    subject: str | None = Field(default=None, max_length=200)
    body: str = Field(min_length=1, max_length=MAX_BODY)


class TemplateVersionRead(BaseModel):
    id: uuid.UUID
    template_id: uuid.UUID
    version: int
    subject: str | None
    body: str
    created_at: datetime

    @classmethod
    def from_model(cls, version: TemplateVersion) -> TemplateVersionRead:
        return cls(
            id=version.id,
            template_id=version.template_id,
            version=version.version,
            subject=version.subject,
            body=version.body,
            created_at=version.created_at,
        )


class TemplatePreviewRequest(BaseModel):
    customer_id: uuid.UUID
    version_id: uuid.UUID | None = None
    extra_variables: dict[str, str] | None = None


class TemplatePreview(BaseModel):
    template_id: uuid.UUID
    version_id: uuid.UUID
    version: int
    customer_id: uuid.UUID
    subject: str | None
    body: str
    missing_variables: list[str]
