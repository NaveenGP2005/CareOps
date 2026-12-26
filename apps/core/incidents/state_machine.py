"""Optimistic-locked Incident State Machine (exact transition map from Blueprint Section 6)."""

from typing import Any
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.db.audit import append_audit_event
from apps.core.db.models import Incident
from apps.core.incidents.errors import (
    IllegalTransitionError,
    OptimisticLockError,
    ResourceNotFoundError,
)
from careops_schemas import IncidentState

ALLOWED_TRANSITIONS: dict[IncidentState, frozenset[IncidentState]] = {
    IncidentState.DETECTED: frozenset({IncidentState.TRIAGING}),
    IncidentState.TRIAGING: frozenset(
        {
            IncidentState.DISPATCHING_ROVER,
            IncidentState.AWAITING_APPROVAL,
            IncidentState.FALSE_POSITIVE,
        }
    ),
    IncidentState.DISPATCHING_ROVER: frozenset(
        {IncidentState.INSPECTING, IncidentState.AWAITING_APPROVAL}
    ),
    IncidentState.INSPECTING: frozenset(
        {IncidentState.RE_INVESTIGATING, IncidentState.AWAITING_APPROVAL}
    ),
    IncidentState.RE_INVESTIGATING: frozenset(
        {IncidentState.AWAITING_APPROVAL, IncidentState.FALSE_POSITIVE}
    ),
    IncidentState.AWAITING_APPROVAL: frozenset(
        {IncidentState.APPROVED, IncidentState.ESCALATED, IncidentState.REJECTED}
    ),
    IncidentState.ESCALATED: frozenset(
        {IncidentState.AWAITING_APPROVAL, IncidentState.REJECTED}
    ),
    IncidentState.APPROVED: frozenset({IncidentState.MAINTENANCE_IN_PROGRESS}),
    IncidentState.MAINTENANCE_IN_PROGRESS: frozenset({IncidentState.VERIFYING_RECOVERY}),
    IncidentState.VERIFYING_RECOVERY: frozenset(
        {IncidentState.CLOSED, IncidentState.MAINTENANCE_IN_PROGRESS}
    ),
    IncidentState.CLOSED: frozenset(),
    IncidentState.FALSE_POSITIVE: frozenset(),
    IncidentState.REJECTED: frozenset(),
}

TERMINAL_STATES: frozenset[IncidentState] = frozenset(
    {IncidentState.CLOSED, IncidentState.FALSE_POSITIVE, IncidentState.REJECTED}
)


def validate_transition(from_state: IncidentState, to_state: IncidentState) -> None:
    """Raise `IllegalTransitionError` if `from_state -> to_state` is prohibited."""
    allowed = ALLOWED_TRANSITIONS.get(from_state, frozenset())
    if to_state not in allowed:
        raise IllegalTransitionError(
            f"Transition from {from_state.value} to {to_state.value} is not allowed.",
            extra={
                "from_state": from_state.value,
                "to_state": to_state.value,
                "allowed": sorted(s.value for s in allowed),
            },
        )


async def transition_incident(
    session: AsyncSession,
    *,
    incident_id: UUID,
    expected_version: int,
    to_state: IncidentState,
    actor_type: str,
    actor_id: str,
    details: dict[str, Any] | None = None,
    extra_updates: dict[str, Any] | None = None,
) -> Incident:
    """Atomically transition an incident with optimistic locking and hash-chained audit logging."""
    current = await session.get(Incident, incident_id)
    if current is None:
        raise ResourceNotFoundError(f"Incident {incident_id} not found.")

    from_state = IncidentState(current.state)
    validate_transition(from_state, to_state)

    values: dict[str, Any] = {
        "state": to_state.value,
        "version": expected_version + 1,
    }
    if extra_updates:
        values.update(extra_updates)

    stmt = (
        update(Incident)
        .where(Incident.id == incident_id, Incident.version == expected_version)
        .values(**values)
        .returning(Incident.id)
    )
    updated_id = (await session.execute(stmt)).scalar_one_or_none()
    if updated_id is None:
        latest_ver = await session.scalar(
            select(Incident.version).where(Incident.id == incident_id)
        )
        raise OptimisticLockError(
            f"Incident {incident_id} version mismatch: expected {expected_version}, "
            f"actual {latest_ver}.",
            extra={"expected_version": expected_version, "actual_version": latest_ver},
        )

    await session.refresh(current)
    audit_details = {
        "from_state": from_state.value,
        "to_state": to_state.value,
        "version": current.version,
        **(details or {}),
    }
    await append_audit_event(
        session,
        actor_type=actor_type,
        actor_id=actor_id,
        entity_type="incident",
        entity_id=str(incident_id),
        action=f"INCIDENT_{to_state.value}",
        details_jsonb=audit_details,
    )
    return current

