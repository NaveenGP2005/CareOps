"""SHA-256 hash-chain helpers for the append-only `audit_events` ledger."""

import hashlib
import json
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.db.models import AuditEvent

GENESIS_PREV_HASH = "0" * 64
AUDIT_ADVISORY_LOCK_KEY = 0x434152454F5053


def compute_event_hash(
    *,
    prev_hash: str,
    occurred_at: datetime,
    actor_type: str,
    actor_id: str,
    entity_type: str,
    entity_id: str,
    action: str,
    details_jsonb: dict[str, Any],
) -> str:
    """Compute canonical SHA-256 hash linking this audit event to `prev_hash`."""
    ts_utc = occurred_at.astimezone(UTC).isoformat(timespec="microseconds")
    payload = {
        "prev_hash": prev_hash,
        "occurred_at": ts_utc,
        "actor_type": actor_type,
        "actor_id": actor_id,
        "entity_type": entity_type,
        "entity_id": entity_id,
        "action": action,
        "details_jsonb": details_jsonb,
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


async def append_audit_event(
    session: AsyncSession,
    *,
    actor_type: str,
    actor_id: str,
    entity_type: str,
    entity_id: str,
    action: str,
    details_jsonb: dict[str, Any] | None = None,
    occurred_at: datetime | None = None,
) -> AuditEvent:
    """Append a hash-chained row to `audit_events` within the caller's transaction."""
    details = dict(details_jsonb) if details_jsonb is not None else {}
    timestamp = (occurred_at or datetime.now(UTC)).astimezone(UTC)
    from apps.core.observability import get_active_trace_context

    for k, v in get_active_trace_context().items():
        details.setdefault(k, v)

    await session.execute(
        text("SELECT pg_advisory_xact_lock(:key)"),
        {"key": AUDIT_ADVISORY_LOCK_KEY},
    )

    latest_hash = await session.scalar(
        select(AuditEvent.event_hash).order_by(AuditEvent.id.desc()).limit(1)
    )
    prev_hash = latest_hash or GENESIS_PREV_HASH

    event_hash = compute_event_hash(
        prev_hash=prev_hash,
        occurred_at=timestamp,
        actor_type=actor_type,
        actor_id=actor_id,
        entity_type=entity_type,
        entity_id=entity_id,
        action=action,
        details_jsonb=details,
    )

    row = AuditEvent(
        occurred_at=timestamp,
        actor_type=actor_type,
        actor_id=actor_id,
        entity_type=entity_type,
        entity_id=entity_id,
        action=action,
        prev_hash=prev_hash,
        event_hash=event_hash,
        details_jsonb=details,
    )
    session.add(row)
    await session.flush()
    return row


async def verify_audit_chain(session: AsyncSession) -> tuple[bool, str | None]:
    """Verify hash-chain linkage and recomputed SHA-256 digests across all `audit_events`."""
    rows = (await session.scalars(select(AuditEvent).order_by(AuditEvent.id.asc()))).all()
    expected_prev = GENESIS_PREV_HASH

    for row in rows:
        if row.prev_hash != expected_prev:
            return (
                False,
                f"Broken prev_hash at audit_events.id={row.id}: "
                f"expected {expected_prev}, got {row.prev_hash}",
            )
        recomputed = compute_event_hash(
            prev_hash=row.prev_hash,
            occurred_at=row.occurred_at,
            actor_type=row.actor_type,
            actor_id=row.actor_id,
            entity_type=row.entity_type,
            entity_id=row.entity_id,
            action=row.action,
            details_jsonb=row.details_jsonb,
        )
        if row.event_hash != recomputed:
            return (
                False,
                f"Tampered event_hash at audit_events.id={row.id}: "
                f"expected {recomputed}, got {row.event_hash}",
            )
        expected_prev = row.event_hash

    return True, None

