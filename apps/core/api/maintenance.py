"""Maintenance work order completion endpoint triggering the Recovery Verification Gate."""

import logging
from datetime import UTC, datetime
from typing import Any

import httpx
from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from apps.core.config import get_settings
from apps.core.db.audit import append_audit_event
from apps.core.db.models import Asset, Incident, MaintenanceAssignmentRow
from apps.core.db.session import get_rw_session
from apps.core.incidents.errors import ResourceNotFoundError
from apps.core.incidents.state_machine import transition_incident
from careops_schemas import DataOrigin, IncidentState, MaintenanceStatus

logger = logging.getLogger("careops.api.maintenance")
router = APIRouter(prefix="/api/v1/maintenance", tags=["maintenance"])


class CompleteWorkOrderRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    human_signoff_by: str = Field(min_length=1, max_length=128)
    notes: str | None = Field(default=None, max_length=1000)


@router.post("/{work_order_code}/complete")
async def complete_work_order(
    work_order_code: str,
    req: CompleteWorkOrderRequest,
) -> dict[str, Any]:
    settings = get_settings()
    asset_code: str | None = None

    async with get_rw_session() as session:
        wo = await session.scalar(
            select(MaintenanceAssignmentRow).where(
                MaintenanceAssignmentRow.work_order_code == work_order_code
            )
        )
        if wo is None:
            raise ResourceNotFoundError(f"Work order '{work_order_code}' not found.")

        now = datetime.now(UTC)
        wo.status = MaintenanceStatus.COMPLETED.value
        wo.completed_at = now
        if req.notes:
            wo.notes = f"{wo.notes or ''}\n[SIGN-OFF {req.human_signoff_by}] {req.notes}".strip()

        asset = await session.get(Asset, wo.asset_id)
        asset_code = asset.asset_code if asset else None

        inc_state: str | None = None
        inc_id_str: str | None = None
        if wo.incident_id is not None:
            inc = await session.get(Incident, wo.incident_id)
            if inc is not None:
                inc_id_str = str(inc.id)
                summary = dict(inc.ai_summary_jsonb or {})
                summary["human_signoff_by"] = req.human_signoff_by
                summary["recovery"] = {
                    "incident_id": str(inc.id),
                    "work_order_code": wo.work_order_code,
                    "data_origin": DataOrigin.SYNTHETIC_TWIN.value,
                    "human_signoff_by": req.human_signoff_by,
                    "window_required_sec": settings.RECOVERY_WINDOW_SEC,
                    "consecutive_good_readings": 0,
                    "required_good_readings": settings.recovery_required_ticks,
                    "vibration_rms_mms": 0.0,
                    "bearing_temp_c": 0.0,
                    "all_readings_good": False,
                    "failed_window_count": 0,
                    "verified": False,
                    "should_revert": False,
                    "evaluated_at": now.isoformat(),
                }
                inc = await transition_incident(
                    session,
                    incident_id=inc.id,
                    expected_version=inc.version,
                    to_state=IncidentState.VERIFYING_RECOVERY,
                    actor_type="USER",
                    actor_id=req.human_signoff_by,
                    details={"work_order_code": wo.work_order_code},
                    extra_updates={
                        "mitigated_at": now,
                        "ai_summary_jsonb": summary,
                    },
                )
                inc_state = inc.state

        await append_audit_event(
            session,
            actor_type="USER",
            actor_id=req.human_signoff_by,
            entity_type="maintenance_assignment",
            entity_id=wo.work_order_code,
            action="WORK_ORDER_COMPLETED",
            details_jsonb={"incident_id": inc_id_str, "asset_code": asset_code},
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
        "human_signoff_by": req.human_signoff_by,
        "incident_id": inc_id_str,
        "incident_state": inc_state,
        "simulator_recovery_triggered": simulator_triggered,
    }

