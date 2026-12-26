"""Transactional Outbox worker (`SELECT ... FOR UPDATE SKIP LOCKED`, retries, DLQ)."""

import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.db.models import DeadLetterEvent, OutboxEvent

logger = logging.getLogger("careops.outbox.worker")

MAX_OUTBOX_ATTEMPTS = 5
OutboxHandler = Callable[[OutboxEvent], Awaitable[None]]


@dataclass(slots=True)
class OutboxBatchResult:
    claimed: int = 0
    sent: int = 0
    retried: int = 0
    dead_lettered: int = 0


def compute_backoff_seconds(attempts: int) -> int:
    return min(300, 2 ** max(1, attempts))


async def process_outbox_batch(
    session: AsyncSession,
    handler: OutboxHandler,
    *,
    batch_size: int = 20,
    max_attempts: int = MAX_OUTBOX_ATTEMPTS,
) -> OutboxBatchResult:
    """Poll due `PENDING` outbox events with `SKIP LOCKED`, retrying and dead-lettering safely."""
    now = datetime.now(UTC)
    events = (
        await session.scalars(
            select(OutboxEvent)
            .where(
                OutboxEvent.status == "PENDING",
                OutboxEvent.next_retry_at <= now,
            )
            .order_by(OutboxEvent.created_at.asc())
            .limit(batch_size)
            .with_for_update(skip_locked=True)
        )
    ).all()

    result = OutboxBatchResult(claimed=len(events))
    for ev in events:
        ev.status = "PROCESSING"
        await session.flush()
        try:
            await handler(ev)
        except Exception as exc:
            ev.attempts += 1
            reason = f"{type(exc).__name__}: {exc}"
            if ev.attempts >= max_attempts:
                ev.status = "FAILED"
                session.add(
                    DeadLetterEvent(
                        id=uuid4(),
                        source="outbox",
                        raw_payload=json.dumps(
                            {
                                "outbox_id": str(ev.id),
                                "event_type": ev.event_type,
                                "payload": ev.payload_jsonb,
                            },
                            sort_keys=True,
                        ),
                        error_reason=f"max_attempts_exceeded ({ev.attempts}): {reason}"[:2000],
                    )
                )
                result.dead_lettered += 1
                logger.warning(
                    "Outbox event %s (%s) dead-lettered after %d attempts",
                    ev.id,
                    ev.event_type,
                    ev.attempts,
                )
            else:
                ev.status = "PENDING"
                ev.next_retry_at = now + timedelta(seconds=compute_backoff_seconds(ev.attempts))
                result.retried += 1
        else:
            ev.status = "SENT"
            result.sent += 1

    await session.commit()
    return result

