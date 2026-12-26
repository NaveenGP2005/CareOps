"""Transactional outbox helper executed inside the caller's DB transaction."""

from typing import Any
from uuid import uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.db.models import OutboxEvent


async def enqueue_outbox_event(
    session: AsyncSession,
    *,
    event_type: str,
    payload_jsonb: dict[str, Any],
) -> OutboxEvent:
    """Insert a `PENDING` outbox event atomically within the active transaction."""
    row = OutboxEvent(
        id=uuid4(),
        event_type=event_type,
        payload_jsonb=payload_jsonb,
        status="PENDING",
        attempts=0,
    )
    session.add(row)
    await session.flush()
    return row

