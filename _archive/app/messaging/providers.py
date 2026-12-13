
"""Mock message provider for the POC.

No real network calls are made.
The result is deterministic for a given message ID and attempt.
"""

from __future__ import annotations

import hashlib
import random
import uuid
from dataclasses import dataclass
from typing import Literal, Protocol

from app.core.config import Settings

Outcome = Literal["sent", "bounced", "failed"]


@dataclass(frozen=True)
class SendRequest:
    message_id: uuid.UUID
    customer_id: uuid.UUID
    channel: str
    email: str
    attempt: int = 1


@dataclass(frozen=True)
class ProviderResult:
    outcome: Outcome
    error_message: str | None = None
    provider_message_id: str | None = None


class Provider(Protocol):
    name: str

    async def send(self, request: SendRequest) -> ProviderResult:
        ...


class MockProvider:
    """Mock provider with predictable delivery outcomes."""

    name = "mock"

    def __init__(
        self,
        *,
        failure_rate: float,
        bounce_rate: float,
        seed: int,
    ) -> None:
        self.failure_rate = failure_rate
        self.bounce_rate = bounce_rate
        self.seed = seed

    async def send(self, request: SendRequest) -> ProviderResult:
        key = f"{self.seed}:{request.message_id}:{request.attempt}"
        roll = random.Random(key).random()

        if roll < self.failure_rate:
            return ProviderResult(
                outcome="failed",
                error_message="The mock provider failed to send the message.",
            )

        if roll < self.failure_rate + self.bounce_rate:
            return ProviderResult(
                outcome="bounced",
                error_message="The mock recipient address bounced.",
            )

        digest = hashlib.sha1(key.encode()).hexdigest()[:16]

        return ProviderResult(
            outcome="sent",
            provider_message_id=f"mock-{digest}",
        )


def build_provider(settings: Settings) -> Provider:
    return MockProvider(
        failure_rate=settings.mock_failure_rate,
        bounce_rate=settings.mock_bounce_rate,
        seed=settings.mock_random_seed,
    )


__all__ = [
    "MockProvider",
    "Outcome",
    "Provider",
    "ProviderResult",
    "SendRequest",
    "build_provider",
]
