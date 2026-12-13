"""Initial revision. Phase 0 has no tables yet.

Revision ID: 0001_initial
Revises:
Create Date: 2026-12-12
"""

from __future__ import annotations

from collections.abc import Sequence

revision: str = "0001_initial"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Customers, tags and consents arrive in phase 1.
    pass


def downgrade() -> None:
    pass
