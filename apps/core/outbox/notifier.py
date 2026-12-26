"""Lightweight notifier service: Outbox worker + Approval Expiry Sweeper + Telegram Polling."""

import asyncio
import contextlib
import logging
import signal
import time
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.config import get_settings
from apps.core.db.models import OutboxEvent
from apps.core.db.session import dispose_engines, get_rw_session_factory
from apps.core.outbox.expiry import expire_pending_approvals
from apps.core.outbox.worker import process_outbox_batch

logger = logging.getLogger("careops.notifier")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")

HEARTBEAT_FILE = Path("/tmp/notifier_healthy")
STANDBY_EVENT_TYPES: tuple[str, ...] = (
    "APPROVAL_REQUESTED",
    "APPROVAL_ESCALATED",
    "INCIDENT_CLOSED_POSTMORTEM",
)


def _touch_heartbeat() -> None:
    with contextlib.suppress(OSError):
        HEARTBEAT_FILE.write_text(f"{time.time():.3f}\n", encoding="utf-8")


async def _standby_handler(event: OutboxEvent) -> None:
    """When TELEGRAM_ENABLED=false, log outbox event locally and mark it handled."""
    logger.info(
        "Outbox standby (TELEGRAM_ENABLED=false): event_type=%s id=%s",
        event.event_type,
        event.id,
    )


async def drain_standby_outbox(session: AsyncSession, *, batch_size: int = 20) -> int:
    """Mark non-test standby notification rows `SENT` to prevent unbounded PENDING backlog."""
    now = datetime.now(UTC)
    events = (
        await session.scalars(
            select(OutboxEvent)
            .where(
                OutboxEvent.status == "PENDING",
                OutboxEvent.event_type.in_(STANDBY_EVENT_TYPES),
                OutboxEvent.next_retry_at <= now,
            )
            .order_by(OutboxEvent.created_at.asc())
            .limit(batch_size)
            .with_for_update(skip_locked=True)
        )
    ).all()
    for ev in events:
        await _standby_handler(ev)
        ev.status = "SENT"
    if events:
        await session.commit()
    return len(events)


async def run_notifier() -> None:
    settings = get_settings()
    session_factory = get_rw_session_factory()
    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(NotImplementedError):
            loop.add_signal_handler(sig, stop_event.set)

    tg_enabled = settings.TELEGRAM_ENABLED and settings.TELEGRAM_BOT_TOKEN is not None
    logger.info(
        "Notifier starting (TELEGRAM_ENABLED=%s, TELEGRAM_MODE=%s, VOICE_ENABLED=%s)",
        tg_enabled,
        settings.TELEGRAM_MODE,
        settings.VOICE_ENABLED,
    )

    try:
        while not stop_event.is_set():
            _touch_heartbeat()
            try:
                async with session_factory() as session:
                    escalated = await expire_pending_approvals(session)
                    if escalated:
                        logger.info("Escalated %d expired incident(s)", len(escalated))
                    if tg_enabled:
                        from apps.core.telegram_bot.client import TelegramClient
                        from apps.core.telegram_bot.handlers import dispatch_outbox_to_telegram

                        token = settings.TELEGRAM_BOT_TOKEN.get_secret_value()  # type: ignore[union-attr]
                        tg = TelegramClient(token)
                        try:

                            async def _send(ev: OutboxEvent, _tg: TelegramClient = tg) -> None:
                                await dispatch_outbox_to_telegram(
                                    session_factory, _tg, ev, settings
                                )

                            await process_outbox_batch(session, _send)
                        finally:
                            await tg.aclose()
                    else:
                        # Drain only known notification rows to SENT so standby mode does not
                        # accumulate an unbounded PENDING backlog while keeping demo_token readable
                        # in payload_jsonb and leaving TEST_* rows untouched.
                        drained = await drain_standby_outbox(session)
                        if drained:
                            logger.info("Standby-drained %d outbox event(s)", drained)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("Notifier loop iteration failed: %s", exc)

            _touch_heartbeat()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop_event.wait(), timeout=5.0)
    finally:
        with contextlib.suppress(OSError):
            HEARTBEAT_FILE.unlink()
        await dispose_engines()


if __name__ == "__main__":
    asyncio.run(run_notifier())

