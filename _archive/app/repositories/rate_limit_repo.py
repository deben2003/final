"""Fixed-window counters, incremented atomically in one statement."""

from __future__ import annotations

import time

from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.auth import RateLimitCounter


class RateLimiter:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def hit(self, bucket_key: str, *, window_seconds: int) -> tuple[int, int]:
        """Count one hit. Return (count in this window, seconds until the window resets)."""
        now = int(time.time())
        window_start = now - (now % window_seconds)
        statement = (
            pg_insert(RateLimitCounter)
            .values(bucket_key=bucket_key, window_start=window_start, count=1)
            .on_conflict_do_update(
                index_elements=["bucket_key", "window_start"],
                set_={"count": RateLimitCounter.count + 1},
            )
            .returning(RateLimitCounter.count)
        )
        count = int(await self.session.scalar(statement) or 1)
        await self.session.commit()
        return count, window_start + window_seconds - now
