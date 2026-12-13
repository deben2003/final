"""Per-channel token bucket.

A semaphore would bound how many sends run at once. This bounds how many happen
per second, which is what a provider quota asks for.
"""

from __future__ import annotations

import asyncio
from time import monotonic


class ChannelRateLimiter:
    """One bucket per channel. A rate of zero or less means no limit."""

    def __init__(self, rate_per_second: float, burst: float | None = None) -> None:
        self.rate = rate_per_second
        self.burst = burst if burst is not None else max(rate_per_second, 1.0)
        self._tokens: dict[str, float] = {}
        self._stamps: dict[str, float] = {}
        self._lock = asyncio.Lock()

    async def acquire(self, channel: str) -> None:
        if self.rate <= 0:
            return
        while True:
            async with self._lock:
                now = monotonic()
                tokens = self._tokens.get(channel, self.burst)
                stamp = self._stamps.get(channel, now)
                tokens = min(self.burst, tokens + (now - stamp) * self.rate)
                self._stamps[channel] = now
                if tokens >= 1:
                    self._tokens[channel] = tokens - 1
                    return
                self._tokens[channel] = tokens
                wait = (1 - tokens) / self.rate
            await asyncio.sleep(wait)


__all__ = ["ChannelRateLimiter"]
