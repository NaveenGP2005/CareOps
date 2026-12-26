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
    from apps.core.observability import get_active_trace_context

    enriched = dict(payload_jsonb)
    trace_ctx = get_active_trace_context()
    if trace_ctx:
        enriched.setdefault("_trace", trace_ctx)
    row = OutboxEvent(
        id=uuid4(),
        event_type=event_type,
        payload_jsonb=enriched,
        status="PENDING",
        attempts=0,
    )
    session.add(row)
    await session.flush()
    return row

