"""Domain events written into the outbox, in the writer's transaction."""

from app.events.outbox import record_event

__all__ = ["record_event"]
