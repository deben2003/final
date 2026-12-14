"""Shared enums for the Marketing Operations POC."""

from __future__ import annotations

from enum import StrEnum


class Channel(StrEnum):
    EMAIL = "email"
    SMS = "sms"
    PUSH = "push"


class ConsentStatus(StrEnum):
    GRANTED = "granted"
    REVOKED = "revoked"


class SortOrder(StrEnum):
    NEWEST = "newest"
    OLDEST = "oldest"
    EMAIL_ASC = "email_asc"
    EMAIL_DESC = "email_desc"


class Role(StrEnum):
    ADMIN = "admin"
    MANAGER = "manager"
    MARKETER = "marketer"
    VIEWER = "viewer"


WRITE_ROLES = (Role.ADMIN, Role.MANAGER, Role.MARKETER)
MANAGER_ROLES = (Role.ADMIN, Role.MANAGER)
ADMIN_ROLES = (Role.ADMIN,)
