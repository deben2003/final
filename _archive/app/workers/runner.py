"""Drain the message queue in its own process.

Run it by hand:

    python -m app.workers.runner            # empty the queue, then exit
    python -m app.workers.runner --keep-polling
    python -m app.workers.runner --limit 10 --campaign <uuid>

The loop claims a batch, sends it, and claims again. It stops when a claim finds
nothing to send, unless `--keep-polling` asks it to wait for new work. A dead
worker's rows are returned to the queue at the start and then every
`--reclaim-every` seconds.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import signal
import uuid
from collections.abc import Callable, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from time import monotonic

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.logging import configure_logging
from app.db.session import dispose_engine, get_sessionmaker
from app.messaging.providers import Provider, build_provider
from app.messaging.rate_limit import ChannelRateLimiter
from app.messaging.sender import BatchResult, SenderService

logger = logging.getLogger(__name__)

SessionSource = Callable[[], AbstractAsyncContextManager[AsyncSession]]


@dataclass
class LoopStats:
    """Totals for one run of the loop."""

    batches: int = 0
    reclaimed: int = 0
    claimed: int = 0
    sent: int = 0
    bounced: int = 0
    failed: int = 0
    retried: int = 0
    dead: int = 0
    skipped: int = 0
    cancelled: int = 0
    ignored: int = 0
    campaigns_completed: list[uuid.UUID] = field(default_factory=list)

    def add(self, result: BatchResult) -> None:
        self.batches += 1
        self.claimed += result.claimed
        self.sent += result.sent
        self.bounced += result.bounced
        self.failed += result.failed
        self.retried += result.retried
        self.dead += result.dead
        self.skipped += result.skipped
        self.cancelled += result.cancelled
        self.ignored += result.ignored
        for campaign_id in result.campaigns_completed:
            if campaign_id not in self.campaigns_completed:
                self.campaigns_completed.append(campaign_id)


def _default_sessions() -> SessionSource:
    return get_sessionmaker()


async def drain_queue(
    *,
    sessions: SessionSource | None = None,
    worker_id: str | None = None,
    limit: int | None = None,
    campaign_id: uuid.UUID | None = None,
    idle_poll_seconds: float = 0.0,
    reclaim_every_seconds: float = 60.0,
    stop: asyncio.Event | None = None,
    settings: Settings | None = None,
    provider: Provider | None = None,
) -> LoopStats:
    """Send batches until the queue is empty, or until `stop` is set."""
    settings = settings or get_settings()
    source = sessions or _default_sessions()
    worker = worker_id or f"sender-{uuid.uuid4().hex[:8]}"
    size = limit or settings.worker_batch_size
    provider = provider or build_provider(settings)
    limiter = ChannelRateLimiter(settings.worker_rate_per_second)
    stop = stop or asyncio.Event()
    stats = LoopStats()
    last_reclaim = 0.0

    while not stop.is_set():
        now = monotonic()
        if stats.batches == 0 or now - last_reclaim >= reclaim_every_seconds:
            async with source() as session:
                stats.reclaimed += await SenderService(
                    session, settings=settings, provider=provider, limiter=limiter
                ).reclaim_stuck()
            last_reclaim = monotonic()

        if stop.is_set():
            break

        async with source() as session:
            result = await SenderService(
                session, settings=settings, provider=provider, limiter=limiter
            ).run_batch(worker_id=worker, limit=size, campaign_id=campaign_id)
        stats.add(result)

        if result.claimed == 0:
            if idle_poll_seconds <= 0:
                break
            try:
                await asyncio.wait_for(stop.wait(), timeout=idle_poll_seconds)
            except TimeoutError:
                pass

    logger.info(
        "worker_done",
        extra={
            "worker_id": worker,
            "batches": stats.batches,
            "reclaimed": stats.reclaimed,
            "sent": stats.sent,
            "retried": stats.retried,
            "dead": stats.dead,
            "campaigns_completed": len(stats.campaigns_completed),
        },
    )
    return stats


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.workers.runner",
        description="Claim queued messages and send them until the queue is empty.",
    )
    parser.add_argument("--worker-id", default=None, help="Name shown in the message row.")
    parser.add_argument(
        "--limit", type=int, default=None, help="Messages per batch. Default: worker_batch_size."
    )
    parser.add_argument("--campaign", default=None, help="Only send for this campaign id.")
    parser.add_argument(
        "--keep-polling",
        action="store_true",
        help="Keep waiting for new work instead of stopping on an empty queue.",
    )
    parser.add_argument(
        "--idle-poll",
        type=float,
        default=2.0,
        help="Seconds to sleep between empty claims with --keep-polling.",
    )
    parser.add_argument(
        "--reclaim-every",
        type=float,
        default=60.0,
        help="Seconds between sweeps for rows held by a dead worker.",
    )
    parser.add_argument("--log-level", default=None, help="Override the configured log level.")
    return parser


async def _run(args: argparse.Namespace) -> LoopStats:
    settings = get_settings()
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for signal_name in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(signal_name, stop.set)
        except (NotImplementedError, RuntimeError):  # pragma: no cover - not on Unix
            pass

    campaign_id = uuid.UUID(args.campaign) if args.campaign else None
    return await drain_queue(
        worker_id=args.worker_id,
        limit=args.limit,
        campaign_id=campaign_id,
        idle_poll_seconds=args.idle_poll if args.keep_polling else 0.0,
        reclaim_every_seconds=args.reclaim_every,
        stop=stop,
        settings=settings,
    )


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    settings = get_settings()
    configure_logging(args.log_level or settings.log_level)

    async def _main() -> LoopStats:
        try:
            return await _run(args)
        finally:
            await dispose_engine()

    try:
        stats = asyncio.run(_main())
    except KeyboardInterrupt:  # pragma: no cover - the signal handler wins
        return 130
    print(_summary(stats))
    return 0


def _summary(stats: LoopStats) -> str:
    return (
        f"batches={stats.batches} sent={stats.sent} bounced={stats.bounced} "
        f"failed={stats.failed} retried={stats.retried} dead={stats.dead} "
        f"skipped={stats.skipped} cancelled={stats.cancelled} "
        f"ignored={stats.ignored} reclaimed={stats.reclaimed} "
        f"campaigns_completed={len(stats.campaigns_completed)}"
    )


__all__ = ["LoopStats", "build_parser", "drain_queue", "main"]


if __name__ == "__main__":
    raise SystemExit(main())
