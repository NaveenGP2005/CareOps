"""Incident CRUD, recovery gate, postmortem, and premature-close guard endpoints."""

from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from fastapi import APIRouter, Query, Response, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from apps.core.anomaly.correlator import advance_incident_pipeline
from apps.core.config import get_settings
from apps.core.db.audit import append_audit_event
from apps.core.db.models import (
    Approval,
    Asset,
    Incident,
    IncidentEvidence,
    InspectionReportRow,
    InventoryItem,
    MaintenanceAssignmentRow,
    OutboxEvent,
    Zone,
)
from apps.core.db.session import get_rw_session
from apps.core.incidents.errors import (
    DuplicateOpenIncidentError,
    RecoveryNotVerifiedError,
    ResourceNotFoundError,
)
from apps.core.incidents.investigation import investigate_and_persist
from apps.core.incidents.recovery import evaluate_incident_recovery
from careops_schemas import (
    AIInvestigationReport,
    DataOrigin,
    IncidentState,
    InvestigationPassType,
    Severity,
)

router = APIRouter(prefix="/api/v1/incidents", tags=["incidents"])


class CreateIncidentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    asset_code: str = Field(min_length=1, max_length=64)
    severity: Severity = Severity.SEV_2
    summary: str = Field(min_length=1, max_length=500)


class InvestigateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pass_type: InvestigationPassType = InvestigationPassType.INITIAL
    force_deterministic: bool = False


async def _serialize_incident_detail(
    session: Any, incident: Incident, *, include_demo_token: bool
) -> dict[str, Any]:
    asset = await session.get(Asset, incident.asset_id)
    zone = await session.get(Zone, asset.zone_id) if asset else None
    ev_rows = (
        await session.scalars(
            select(IncidentEvidence)
            .where(
                IncidentEvidence.incident_id == incident.id,
                IncidentEvidence.evidence_type != "VOICE_NOTE",
            )
            .order_by(IncidentEvidence.captured_at.desc())
            .limit(30)
        )
    ).all()
    voice_rows = (
        await session.scalars(
            select(IncidentEvidence)
            .where(
                IncidentEvidence.incident_id == incident.id,
                IncidentEvidence.evidence_type == "VOICE_NOTE",
            )
            .order_by(IncidentEvidence.captured_at.desc())
            .limit(20)
        )
    ).all()
    wo_rows = (
        await session.scalars(
            select(MaintenanceAssignmentRow)
            .where(MaintenanceAssignmentRow.incident_id == incident.id)
            .order_by(MaintenanceAssignmentRow.started_at.desc())
        )
    ).all()
    insp_rows = (
        await session.scalars(
            select(InspectionReportRow)
            .where(InspectionReportRow.incident_id == incident.id)
            .order_by(InspectionReportRow.captured_at.desc())
        )
    ).all()
    approval = await session.scalar(
        select(Approval)
        .where(Approval.incident_id == incident.id)
        .order_by(Approval.expires_at.desc())
        .limit(1)
    )

    pending_approval: dict[str, Any] | None = None
    if approval is not None:
        demo_token: str | None = None
        if include_demo_token and approval.status == "PENDING":
            ob = await session.scalar(
                select(OutboxEvent)
                .where(
                    OutboxEvent.event_type == "APPROVAL_REQUESTED",
                    OutboxEvent.payload_jsonb["approval_id"].astext == str(approval.id),
                )
                .order_by(OutboxEvent.created_at.desc())
                .limit(1)
            )
            if ob is not None:
                demo_token = ob.payload_jsonb.get("token")
        pending_approval = {
            "approval_id": str(approval.id),
            "required_role": approval.required_role,
            "status": approval.status,
            "expires_at": approval.expires_at.isoformat(),
            "proposed_action_hash": approval.proposed_action_hash,
            "decided_via": approval.decided_via,
            "decided_at": approval.decided_at.isoformat() if approval.decided_at else None,
            "demo_token": demo_token,
        }

    inventory_items = []
    if zone is not None:
        inv_rows = (
            await session.scalars(
                select(InventoryItem).where(InventoryItem.hospital_id == zone.hospital_id)
            )
        ).all()
        inventory_items = [
            {
                "sku": it.sku,
                "part_name": it.part_name,
                "qty_available": it.qty_available,
                "qty_reserved": it.qty_reserved,
            }
            for it in inv_rows
        ]

    summary = incident.ai_summary_jsonb or {}
    return {
        "id": str(incident.id),
        "incident_number": incident.incident_number,
        "asset_code": asset.asset_code if asset else None,
        "zone_code": zone.code if zone else None,
        "nabh_tag": asset.nabh_tag if asset else None,
        "severity": incident.severity,
        "state": incident.state,
        "version": incident.version,
        "opened_at": incident.opened_at.isoformat(),
        "acknowledged_at": incident.acknowledged_at.isoformat()
        if incident.acknowledged_at
        else None,
        "mitigated_at": incident.mitigated_at.isoformat() if incident.mitigated_at else None,
        "closed_at": incident.closed_at.isoformat() if incident.closed_at else None,
        "ai_summary": summary,
        "recovery": summary.get("recovery"),
        "postmortem_available": bool(incident.postmortem_md),
        "evidence": [
            {
                "id": str(ev.id),
                "evidence_type": ev.evidence_type,
                "data_origin": ev.data_origin,
                "source_ref_id": ev.source_ref_id,
                "payload": ev.payload_jsonb,
                "captured_at": ev.captured_at.isoformat(),
            }
            for ev in ev_rows
        ],
        "voice_notes": [
            {
                "id": str(vn.id),
                "transcript": str((vn.payload_jsonb or {}).get("transcript") or ""),
                "duration_sec": (vn.payload_jsonb or {}).get("duration_sec"),
                "telegram_user_id": (vn.payload_jsonb or {}).get("telegram_user_id"),
                "source_ref_id": vn.source_ref_id,
                "data_origin": vn.data_origin,
                "captured_at": vn.captured_at.isoformat(),
                "created_at": vn.captured_at.isoformat(),
            }
            for vn in voice_rows
        ],
        "work_orders": [
            {
                "work_order_code": wo.work_order_code,
                "assigned_technician": wo.assigned_technician,
                "action_type": wo.action_type,
                "status": wo.status,
                "notes": wo.notes,
                "started_at": wo.started_at.isoformat() if wo.started_at else None,
                "completed_at": wo.completed_at.isoformat() if wo.completed_at else None,
            }
            for wo in wo_rows
        ],
        "pending_approval": pending_approval,
        "inspection_reports": [
            {
                "id": str(ir.id),
                "robot_task_id": str(ir.robot_task_id),
                "data_origin": ir.data_origin,
                "pose_error_m": ir.pose_error_m,
                "thermal_max_c": ir.thermal_max_c,
                "thermal_delta_c": ir.thermal_delta_c,
                "acoustic_score": ir.acoustic_score,
                "leak_detected": ir.leak_detected,
                "artifacts": ir.artifact_uris_jsonb,
                "captured_at": ir.captured_at.isoformat(),
            }
            for ir in insp_rows
        ],
        "inventory": inventory_items,
        "data_origin": DataOrigin.SYNTHETIC_TWIN.value,
    }


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_incident(req: CreateIncidentRequest) -> dict[str, Any]:
    settings = get_settings()
    include_demo = settings.CAREOPS_ENV in ("local", "dev", "test")
    async with get_rw_session() as session:
        asset = await session.scalar(select(Asset).where(Asset.asset_code == req.asset_code))
        if asset is None:
            raise ResourceNotFoundError(f"Asset '{req.asset_code}' not found.")

        now = datetime.now(UTC)
        incident = Incident(
            id=uuid4(),
            incident_number=f"INC-{now.year}-{uuid4().hex[:6].upper()}",
            asset_id=asset.id,
            severity=req.severity.value,
            state=IncidentState.DETECTED.value,
            version=1,
            opened_at=now,
        )
        try:
            session.add(incident)
            await session.flush()
        except IntegrityError as exc:
            await session.rollback()
            raise DuplicateOpenIncidentError(
                f"An open incident already exists for asset '{req.asset_code}'."
            ) from exc

        await append_audit_event(
            session,
            actor_type="USER",
            actor_id="api_manual",
            entity_type="incident",
            entity_id=str(incident.id),
            action="INCIDENT_CREATED_MANUAL",
            details_jsonb={"asset_code": req.asset_code, "severity": req.severity.value},
        )
        incident = await advance_incident_pipeline(
            session,
            incident=incident,
            asset_code=req.asset_code,
            rule_ids=["MANUAL_REPORT"],
            summary_hint=req.summary,
            settings=settings,
        )
        await session.commit()
        return await _serialize_incident_detail(
            session, incident, include_demo_token=include_demo
        )


@router.get("")
async def list_incidents(
    state: str | None = Query(default=None),
    asset_code: str | None = Query(default=None),
    limit: int = Query(default=25, ge=1, le=100),
) -> dict[str, Any]:
    settings = get_settings()
    include_demo = settings.CAREOPS_ENV in ("local", "dev", "test")
    async with get_rw_session() as session:
        stmt = select(Incident).order_by(Incident.opened_at.desc()).limit(limit)
        if state:
            stmt = stmt.where(Incident.state == state)
        if asset_code:
            stmt = stmt.join(Asset, Asset.id == Incident.asset_id).where(
                Asset.asset_code == asset_code
            )
        rows = (await session.scalars(stmt)).all()
        items = [
            await _serialize_incident_detail(session, inc, include_demo_token=include_demo)
            for inc in rows
        ]
        return {
            "data_origin": DataOrigin.SYNTHETIC_TWIN.value,
            "count": len(items),
            "incidents": items,
        }


@router.get("/{incident_id}")
async def get_incident(incident_id: UUID) -> dict[str, Any]:
    settings = get_settings()
    include_demo = settings.CAREOPS_ENV in ("local", "dev", "test")
    async with get_rw_session() as session:
        inc = await session.get(Incident, incident_id)
        if inc is None:
            raise ResourceNotFoundError(f"Incident {incident_id} not found.")
        return await _serialize_incident_detail(session, inc, include_demo_token=include_demo)


@router.get("/{incident_id}/recovery")
async def get_incident_recovery(incident_id: UUID) -> dict[str, Any]:
    settings = get_settings()
    async with get_rw_session() as session:
        inc = await session.get(Incident, incident_id)
        if inc is None:
            raise ResourceNotFoundError(f"Incident {incident_id} not found.")
        if inc.state == IncidentState.VERIFYING_RECOVERY.value:
            live = await evaluate_incident_recovery(
                session, incident_id=incident_id, settings=settings
            )
            await session.commit()
            if live is not None:
                return live
        rec = (inc.ai_summary_jsonb or {}).get("recovery")
        if rec is None:
            return {
                "incident_id": str(inc.id),
                "state": inc.state,
                "verified": inc.state == IncidentState.CLOSED.value,
                "consecutive_good_readings": 0,
                "required_good_readings": settings.recovery_required_ticks,
                "window_required_sec": settings.RECOVERY_WINDOW_SEC,
                "failed_window_count": 0,
                "data_origin": DataOrigin.SYNTHETIC_TWIN.value,
            }
        return rec


@router.get("/{incident_id}/postmortem")
async def get_incident_postmortem(incident_id: UUID) -> dict[str, Any]:
    async with get_rw_session() as session:
        inc = await session.get(Incident, incident_id)
        if inc is None:
            raise ResourceNotFoundError(f"Incident {incident_id} not found.")
        if not inc.postmortem_md:
            raise ResourceNotFoundError(
                f"Postmortem for incident {inc.incident_number} is not available yet "
                f"(state={inc.state})."
            )
        pm = (inc.ai_summary_jsonb or {}).get("postmortem") or {}
        return {
            "incident_id": str(inc.id),
            "incident_number": inc.incident_number,
            "data_origin": DataOrigin.SYNTHETIC_TWIN.value,
            "markdown": inc.postmortem_md,
            "structured": pm,
        }


@router.post("/{incident_id}/close")
async def attempt_close_incident(incident_id: UUID) -> dict[str, Any]:
    """Explicit closure endpoint strictly enforcing the Recovery Verification Gate."""
    settings = get_settings()
    async with get_rw_session() as session:
        inc = await session.get(Incident, incident_id)
        if inc is None:
            raise ResourceNotFoundError(f"Incident {incident_id} not found.")
        if inc.state == IncidentState.CLOSED.value:
            return {
                "incident_id": str(inc.id),
                "state": inc.state,
                "data_origin": DataOrigin.SYNTHETIC_TWIN.value,
            }
        if inc.state == IncidentState.VERIFYING_RECOVERY.value:
            live = await evaluate_incident_recovery(
                session, incident_id=incident_id, settings=settings
            )
            await session.commit()
            if live is not None and live.get("verified"):
                return live
            raise RecoveryNotVerifiedError(
                "Premature closure blocked: 60s clean recovery window + human sign-off not met.",
                extra={"recovery": live},
            )
        raise RecoveryNotVerifiedError(
            f"Premature closure blocked: incident is in state '{inc.state}', "
            "not verified for closure.",
            extra={"current_state": inc.state},
        )


@router.post("/{incident_id}/investigate", response_model=AIInvestigationReport)
async def investigate_incident(
    incident_id: UUID,
    req: InvestigateRequest,
    response: Response,
) -> AIInvestigationReport:
    """Run the bounded read-only 4-node AI investigator and persist via Control Layer."""
    settings = get_settings()
    async with get_rw_session() as session:
        report, meta = await investigate_and_persist(
            session,
            incident_id=incident_id,
            pass_type=req.pass_type,
            settings=settings,
            force_deterministic=req.force_deterministic,
        )
    response.headers["X-CareOps-DB-Role"] = str(meta["db_role"])
    response.headers["X-CareOps-Prompt-Tokens"] = str(meta["prompt_tokens_est"])
    response.headers["X-CareOps-Provider"] = str(meta["provider_used"])
    response.headers["X-CareOps-Grounding-Retries"] = str(meta["retries_used"])
    return report

