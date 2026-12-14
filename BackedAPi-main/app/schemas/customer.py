"""Customer request and response schemas."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

from app.models.customer import Customer
from app.models.enums import Channel, ConsentStatus

ChannelLiteral = Literal["email", "sms", "push"]
ConsentLiteral = Literal["granted", "revoked"]


def normalize_email(value: str) -> str:
    return value.strip().lower()


def normalize_tag(value: str) -> str:
    return " ".join(value.strip().lower().split())


class ConsentIn(BaseModel):
    channel: ChannelLiteral
    status: ConsentLiteral
    source: str | None = Field(default=None, max_length=100)


class CustomerCreate(BaseModel):
    email: EmailStr
    first_name: str | None = Field(default=None, max_length=100)
    last_name: str | None = Field(default=None, max_length=100)
    phone: str | None = Field(default=None, max_length=32)
    tags: list[str] = Field(default_factory=list, max_length=50)
    custom_attributes: dict[str, Any] = Field(default_factory=dict)
    consents: list[ConsentIn] = Field(default_factory=list, max_length=3)

    @field_validator("email")
    @classmethod
    def _lower_email(cls, value: str) -> str:
        return normalize_email(value)

    @field_validator("tags")
    @classmethod
    def _clean_tags(cls, values: list[str]) -> list[str]:
        seen: dict[str, None] = {}
        for value in values:
            cleaned = normalize_tag(value)
            if cleaned:
                seen[cleaned] = None
        return list(seen)

    @field_validator("consents")
    @classmethod
    def _unique_channels(cls, values: list[ConsentIn]) -> list[ConsentIn]:
        channels = [value.channel for value in values]
        if len(channels) != len(set(channels)):
            raise ValueError("each channel may appear only once")
        return values


class CustomerUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: EmailStr | None = None
    first_name: str | None = Field(default=None, max_length=100)
    last_name: str | None = Field(default=None, max_length=100)
    phone: str | None = Field(default=None, max_length=32)
    tags: list[str] | None = Field(default=None, max_length=50)
    custom_attributes: dict[str, Any] | None = None
    consents: list[ConsentIn] | None = Field(default=None, max_length=3)

    @field_validator("email")
    @classmethod
    def _lower_email(cls, value: str | None) -> str | None:
        return normalize_email(value) if value is not None else None

    @field_validator("tags")
    @classmethod
    def _clean_tags(cls, values: list[str] | None) -> list[str] | None:
        if values is None:
            return None
        seen: dict[str, None] = {}
        for value in values:
            cleaned = normalize_tag(value)
            if cleaned:
                seen[cleaned] = None
        return list(seen)


class CustomerRead(BaseModel):
    id: uuid.UUID
    email: str
    first_name: str | None
    last_name: str | None
    phone: str | None
    tags: list[str]
    consents: dict[str, str]
    custom_attributes: dict[str, Any]
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_model(cls, customer: Customer) -> CustomerRead:
        consents = {channel.value: "not_set" for channel in Channel}
        for consent in customer.consents:
            consents[consent.channel] = consent.status
        return cls(
            id=customer.id,
            email=customer.email,
            first_name=customer.first_name,
            last_name=customer.last_name,
            phone=customer.phone,
            tags=sorted(tag.tag for tag in customer.tags),
            consents=consents,
            custom_attributes=customer.custom_attributes or {},
            created_at=customer.created_at,
            updated_at=customer.updated_at,
        )


class CustomerPage(BaseModel):
    items: list[CustomerRead]
    next_cursor: str | None
    has_more: bool


class ConsentStatusRead(BaseModel):
    channel: str
    status: ConsentStatus
    source: str | None
