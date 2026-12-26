"""Approval TTL expiry sweeper (`AWAITING_APPROVAL` -> `ESCALATED` + admin outbox notice)."""

from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.db.audit import append_audit_event
from apps.core.db.models import Approval, Incident, User
from apps.core.incidents.state_machine import transition_incident
from apps.core.outbox.service import enqueue_outbox_event
from careops_schemas import IncidentState


async def expire_pending_approvals(session: AsyncSession) -> list[str]:
    """Expire overdue `PENDING` approvals, escalate bound incidents, and enqueue notices."""
    now = datetime.now(UTC)
    expired_rows = (
        await session.scalars(
            select(Approval)
            .where(
                Approval.status == "PENDING",
                Approval.expires_at <= now,
            )
            .with_for_update(skip_locked=True)
        )
    ).all()

    admin_usernames = (
        await session.scalars(
            select(User.username).where(User.role == "ADMIN", User.is_active.is_(True))
        )
    ).all()

    escalated_ids: list[str] = []
    for approval in expired_rows:
        approval.status = "EXPIRED"
        approval.decided_at = now
        approval.decided_via = "EXPIRY_SWEEPER"
        await session.flush()

        await append_audit_event(
            session,
            actor_type="SYSTEM",
            actor_id="expiry_sweeper",
            entity_type="approval",
            entity_id=str(approval.id),
            action="APPROVAL_EXPIRED",
            details_jsonb={
                "incident_id": str(approval.incident_id),
                "expired_at": approval.expires_at.isoformat(),
            },
        )

        incident = await session.get(Incident, approval.incident_id, with_for_update=True)
        if incident is not None and incident.state == IncidentState.AWAITING_APPROVAL.value:
            incident = await transition_incident(
                session,
                incident_id=incident.id,
                expected_version=incident.version,
                to_state=IncidentState.ESCALATED,
                actor_type="SYSTEM",
                actor_id="expiry_sweeper",
                details={
                    "approval_id": str(approval.id),
                    "reason": "approval_ttl_expired",
                },
            )
            await enqueue_outbox_event(
                session,
                event_type="APPROVAL_ESCALATED",
                payload_jsonb={
                    "incident_id": str(incident.id),
                    "incident_number": incident.incident_number,
                    "approval_id": str(approval.id),
                    "severity": incident.severity,
                    "notify_roles": ["ADMIN"],
                    "admin_usernames": list(admin_usernames),
                },
            )
            escalated_ids.append(str(incident.id))

    if expired_rows:
        await session.commit()
    return escalated_ids

