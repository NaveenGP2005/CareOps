"""Shared atomic Work Order completion service (Dashboard REST + Telegram `wo:C:<nonce>`)."""

import logging
from datetime import UTC, datetime
from typing import Any

import httpx
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.config import Settings
from apps.core.db.audit import append_audit_event
from apps.core.db.models import Asset, Incident, MaintenanceAssignmentRow
from apps.core.incidents.errors import ApprovalError, ResourceNotFoundError
from apps.core.incidents.state_machine import transition_incident
from careops_schemas import DataOrigin, IncidentState, MaintenanceStatus

logger = logging.getLogger("careops.incidents.maintenance")


async def complete_work_order_service(
    session: AsyncSession,
    *,
    work_order_code: str,
    human_signoff_by: str,
    settings: Settings,
    notes: str | None = None,
    decided_via: str = "DASHBOARD",
    completion_token_hash: str | None = None,
) -> dict[str, Any]:
    """Atomically complete a Work Order, invalidate any token, and start recovery."""
    wo = await session.scalar(
        select(MaintenanceAssignmentRow).where(
            MaintenanceAssignmentRow.work_order_code == work_order_code
        )
    )
    if wo is None:
        raise ResourceNotFoundError(f"Work order '{work_order_code}' not found.")

    now = datetime.now(UTC)
    where_clauses = [
        MaintenanceAssignmentRow.id == wo.id,
        MaintenanceAssignmentRow.status == MaintenanceStatus.IN_PROGRESS.value,
    ]
    if completion_token_hash is not None:
        where_clauses.append(
            MaintenanceAssignmentRow.completion_token_hash == completion_token_hash
        )
        where_clauses.append(MaintenanceAssignmentRow.completion_expires_at > now)

    new_notes = (
        f"{wo.notes or ''}\n[SIGN-OFF {human_signoff_by} via {decided_via}] {notes}".strip()
        if notes
        else f"{wo.notes or ''}\n[SIGN-OFF {human_signoff_by} via {decided_via}]".strip()
    )

    updated_id = (
        await session.execute(
            update(MaintenanceAssignmentRow)
            .where(*where_clauses)
            .values(
                status=MaintenanceStatus.COMPLETED.value,
                completed_at=now,
                notes=new_notes,
                # Always clear token on completion so Dashboard invalidates unused Telegram tokens
                # and Telegram replays cannot redeem twice.
                completion_token_hash=None,
                completion_expires_at=None,
            )
            .returning(MaintenanceAssignmentRow.id)
        )
    ).scalar_one_or_none()

    if updated_id is None:
        await session.refresh(wo)
        if wo.status != MaintenanceStatus.IN_PROGRESS.value:
            await append_audit_event(
                session,
                actor_type="USER",
                actor_id=human_signoff_by,
                entity_type="maintenance_assignment",
                entity_id=wo.work_order_code,
                action="WORK_ORDER_COMPLETION_REPLAY_REJECTED",
                details_jsonb={"status": wo.status, "decided_via": decided_via},
            )
            await session.commit()
            raise ApprovalError(
                f"Work order '{work_order_code}' is already {wo.status}.",
                status_code=409,
                extra={"status": wo.status},
            )
        if completion_token_hash is not None:
            if wo.completion_expires_at is not None and wo.completion_expires_at <= now:
                raise ApprovalError(
                    "Work order completion token has expired.",
                    status_code=410,
                )
            await append_audit_event(
                session,
                actor_type="USER",
                actor_id=human_signoff_by,
                entity_type="maintenance_assignment",
                entity_id=wo.work_order_code,
                action="WORK_ORDER_TOKEN_MISMATCH",
                details_jsonb={"decided_via": decided_via},
            )
            await session.commit()
            raise ApprovalError(
                "Invalid or invalidated work order completion token.",
                status_code=409,
            )
        raise ApprovalError(f"Work order '{work_order_code}' cannot be completed.", status_code=409)

    asset = await session.get(Asset, wo.asset_id)
    asset_code = asset.asset_code if asset else None

    inc_state: str | None = None
    inc_id_str: str | None = None
    if wo.incident_id is not None:
        inc = await session.get(Incident, wo.incident_id)
        if inc is not None:
            inc_id_str = str(inc.id)
            summary = dict(inc.ai_summary_jsonb or {})
            summary["human_signoff_by"] = human_signoff_by
            summary["recovery"] = {
                "incident_id": str(inc.id),
                "work_order_code": wo.work_order_code,
                "data_origin": DataOrigin.SYNTHETIC_TWIN.value,
                "human_signoff_by": human_signoff_by,
                "window_required_sec": settings.RECOVERY_WINDOW_SEC,
                "elapsed_window_sec": 0.0,
                "window_started_at": None,
                "consecutive_good_readings": 0,
                "required_good_readings": settings.recovery_required_ticks,
                "vibration_rms_mms": None,
                "bearing_temp_c": None,
                "all_readings_good": False,
                "failed_window_count": 0,
                "missing_metric_count": 0,
                "gap_violations": 0,
                "stale": False,
                "rejection_reason": "awaiting_recovery_ticks",
                "verified": False,
                "should_revert": False,
                "evaluated_at": now.isoformat(),
            }
            if inc.state == IncidentState.MAINTENANCE_IN_PROGRESS.value:
                inc = await transition_incident(
                    session,
                    incident_id=inc.id,
                    expected_version=inc.version,
                    to_state=IncidentState.VERIFYING_RECOVERY,
                    actor_type="USER",
                    actor_id=human_signoff_by,
                    details={"work_order_code": wo.work_order_code, "via": decided_via},
                    extra_updates={
                        "mitigated_at": now,
                        "ai_summary_jsonb": summary,
                    },
                )
            inc_state = inc.state

    await append_audit_event(
        session,
        actor_type="USER",
        actor_id=human_signoff_by,
        entity_type="maintenance_assignment",
        entity_id=wo.work_order_code,
        action="WORK_ORDER_COMPLETED",
        details_jsonb={
            "incident_id": inc_id_str,
            "asset_code": asset_code,
            "decided_via": decided_via,
        },
    )
    await session.commit()

    simulator_triggered = False
    if settings.SIMULATOR_BASE_URL and asset_code:
        try:
            async with httpx.AsyncClient(timeout=4.0) as client:
                resp = await client.post(
                    f"{settings.SIMULATOR_BASE_URL.rstrip('/')}/faults/inject",
                    json={"profile": "EQUIPMENT_RECOVERY", "asset_id": asset_code},
                )
                simulator_triggered = resp.status_code == 200
        except Exception as exc:
            logger.warning("Failed to trigger EQUIPMENT_RECOVERY on simulator: %s", exc)

    return {
        "data_origin": DataOrigin.SYNTHETIC_TWIN.value,
        "work_order_code": work_order_code,
        "status": MaintenanceStatus.COMPLETED.value,
        "human_signoff_by": human_signoff_by,
        "decided_via": decided_via,
        "incident_id": inc_id_str,
        "incident_state": inc_state,
        "simulator_recovery_triggered": simulator_triggered,
    }
