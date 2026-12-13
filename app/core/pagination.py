"""Opaque keyset cursors. A cursor is the last row's sort values."""

from __future__ import annotations

import base64
import json
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from app.core.errors import ValidationFailedError


def _as_text(value: Any) -> str:
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


def encode_cursor(sort: str, values: Sequence[Any]) -> str:
    payload = {"s": sort, "v": [_as_text(value) for value in values]}
    raw = json.dumps(payload, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_cursor(cursor: str, expected_sort: str) -> list[str]:
    """Return the sort values in the cursor, or raise 422."""
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded.encode()))
        if payload.get("s") != expected_sort:
            raise ValueError("cursor sort does not match the requested sort")
        values = payload["v"]
        if not isinstance(values, list) or len(values) != 2:
            raise ValueError("cursor is malformed")
        return [str(value) for value in values]
    except (ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
        raise ValidationFailedError(
            "The pagination cursor is not valid for this request.",
            code="INVALID_CURSOR",
        ) from exc
