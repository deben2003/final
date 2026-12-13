
"""ORM models. Import every model here so Alembic sees the metadata."""

from __future__ import annotations

from app.models.auth import User
from app.models.campaign import Campaign
from app.models.customer import Customer
from app.models.message import Message
from app.models.segment import Segment
from app.models.template import Template

__all__ = [
    "User",
    "Customer",
    "Segment",
    "Campaign",
    "Message",
    "Template",
]
