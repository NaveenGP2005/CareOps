"""Robot Orchestrator service: dispatch, telemetry, LWT handling & Pass 2 closed loop."""

import logging
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.config import Settings
from apps.core.db.audit import append_audit_event
from apps.core.db.models import (
    Asset,
    Hospital,
    Incident,
    IncidentEvidence,
    InspectionReportRow,
    RobotFleet,
    RobotTaskRow,
    Zone,
)
from apps.core.incidents.errors import CareOpsDomainError, ResourceNotFoundError
from apps.core.incidents.investigation import investigate_and_persist
from apps.core.incidents.state_machine import transition_incident
from apps.core.policy.engine import build_deterministic_triage, mint_approval_token
from apps.core.robot_orchestrator.policy import evaluate_dispatch_policy
from apps.core.robot_orchestrator.publisher import publish_robot_command
from apps.core.robot_orchestrator.queue import priority_for_severity
from careops_schemas import (
    DataOrigin,
    IncidentState,
    InspectionReport,
    InvestigationPassType,
    RecommendedNextStep,
    RobotStatus,
    RobotTaskStatus,
)

logger = logging.getLogger("careops.robot_orchestrator")


class PolicyDeniedError(CareOpsDomainError):
    status_code = 409
    error_type = "https://careops.local/errors/policy-denied"
    title = "Rover Dispatch Denied by Policy Gate"


async def try_dispatch_for_incident(
    session: AsyncSession,
    *,
    incident: Incident,
    asset: Asset,
    settings: Settings,
    robot_code: str = "ROVER-01",
    waypoint_override: dict[str, Any] | None = None,
    idempotency_key: str | None = None,
    raise_on_deny: bool = False,
    publish_mqtt: bool = True,
) -> RobotTaskRow | None:
    """Evaluate policy gate; if allowed, persist `robot_tasks`, transition FSM, and publish."""
    robot = await session.scalar(select(RobotFleet).where(RobotFleet.robot_code == robot_code))
    if robot is None:
        if raise_on_deny:
            raise ResourceNotFoundError(f"Robot '{robot_code}' not found.")
        return None

    waypoint = waypoint_override or asset.waypoint_jsonb or {}
    decision_id = f"pol_{uuid4().hex[:12]}"
    decision = evaluate_dispatch_policy(
        robot_status=robot.status,
        battery_pct=robot.battery_pct,
        e_stop_active=robot.e_stop_active,
        last_heartbeat_at=robot.last_heartbeat_at,
        waypoint=waypoint,
        policy_decision_id=decision_id,
    )
    if not decision.allowed:
        await append_audit_event(
            session,
            actor_type="SYSTEM",
            actor_id="robot_policy_gate",
            entity_type="robot_fleet",
            entity_id=robot_code,
            action="ROBOT_DISPATCH_DENIED",
            details_jsonb={
                "incident_id": str(incident.id),
                "policy_decision_id": decision_id,
                "reason": decision.reason,
            },
        )
        if raise_on_deny:
            raise PolicyDeniedError(decision.reason, extra={"policy_decision_id": decision_id})
        return None

    idem_key = idempotency_key or f"dispatch:{incident.id}:{asset.asset_code}"
    existing = await session.scalar(
        select(RobotTaskRow).where(RobotTaskRow.idempotency_key == idem_key)
    )
    if existing is not None:
        return existing

    now = datetime.now(UTC)
    task = RobotTaskRow(
        id=uuid4(),
        incident_id=incident.id,
        robot_id=robot.id,
        target_asset_id=asset.id,
        policy_decision_id=decision_id,
        status=RobotTaskStatus.DISPATCHED.value,
        priority=priority_for_severity(incident.severity),
        waypoint_jsonb=waypoint,
        idempotency_key=idem_key,
        dispatched_at=now,
    )
    session.add(task)
    await session.flush()

    robot.status = RobotStatus.NAVIGATING.value
    if incident.state == IncidentState.TRIAGING.value:
        incident = await transition_incident(
            session,
            incident_id=incident.id,
            expected_version=incident.version,
            to_state=IncidentState.DISPATCHING_ROVER,
            actor_type="SYSTEM",
            actor_id="robot_orchestrator",
            details={
                "robot_code": robot_code,
                "robot_task_id": str(task.id),
                "policy_decision_id": decision_id,
            },
        )
        incident = await transition_incident(
            session,
            incident_id=incident.id,
            expected_version=incident.version,
            to_state=IncidentState.INSPECTING,
            actor_type="SYSTEM",
            actor_id="robot_orchestrator",
            details={"robot_task_id": str(task.id)},
        )

    await append_audit_event(
        session,
        actor_type="SYSTEM",
        actor_id="robot_orchestrator",
        entity_type="robot_task",
        entity_id=str(task.id),
        action="ROBOT_TASK_DISPATCHED",
        details_jsonb={
            "incident_id": str(incident.id),
            "robot_code": robot_code,
            "target_asset": asset.asset_code,
            "policy_decision_id": decision_id,
            "priority": task.priority,
        },
    )

    zone = await session.get(Zone, asset.zone_id)
    hospital = await session.get(Hospital, zone.hospital_id) if zone else None
    hosp_code = hospital.code if hospital else "hosp_blr_sim_01"

    if publish_mqtt:
        cmd_payload = {
            "command_type": "INSPECT",
            "robot_task_id": str(task.id),
            "incident_id": str(incident.id),
            "target_asset_id": asset.asset_code,
            "policy_decision_id": decision_id,
            "priority": task.priority,
            "waypoint": waypoint,
            "data_origin": DataOrigin.SIMULATED_ROBOT.value,
        }
        await publish_robot_command(
            settings,
            hospital_id=hosp_code,
            robot_code=robot_code,
            command=cmd_payload,
        )

    return task


async def handle_robot_telemetry(
    session: AsyncSession,
    payload: dict[str, Any],
) -> RobotFleet | None:
    robot_code = str(payload.get("robot_code", ""))
    if not robot_code:
        return None
    robot = await session.scalar(select(RobotFleet).where(RobotFleet.robot_code == robot_code))
    if robot is None:
        return None
    raw_status = str(payload.get("status", robot.status))
    valid_statuses = {s.value for s in RobotStatus}
    if raw_status in valid_statuses:
        robot.status = raw_status
    if "battery_pct" in payload:
        robot.battery_pct = max(0.0, min(100.0, float(payload["battery_pct"])))
    if "pose" in payload and isinstance(payload["pose"], dict):
        robot.pose_jsonb = payload["pose"]
    if "e_stop_active" in payload:
        robot.e_stop_active = bool(payload["e_stop_active"])
    robot.last_heartbeat_at = datetime.now(UTC)
    await session.flush()
    return robot


async def handle_robot_status(
    session: AsyncSession,
    payload: dict[str, Any],
    settings: Settings,
) -> None:
    """Process retained ONLINE / LWT OFFLINE / TASK_ABORTED status updates."""
    robot_code = str(payload.get("robot_code", ""))
    status_val = str(payload.get("status", "")).upper()
    robot = await session.scalar(select(RobotFleet).where(RobotFleet.robot_code == robot_code))
    if robot is None:
        return

    if (
        status_val in ("OFFLINE", "RETURN_FAILED", "SAFE_HALTED")
        or status_val.startswith("TASK_ABORTED")
    ):
        if status_val in ("OFFLINE", "RETURN_FAILED", "SAFE_HALTED"):
            robot.status = status_val
        action_name = (
            f"ROVER_{status_val}"
            if status_val in ("OFFLINE", "RETURN_FAILED", "SAFE_HALTED")
            else "ROVER_TASK_ABORTED"
        )
        await append_audit_event(
            session,
            actor_type="SYSTEM",
            actor_id="mqtt_status_monitor",
            entity_type="robot_fleet",
            entity_id=robot_code,
            action=action_name,
            details_jsonb={"status": status_val},
        )
        # Escalate any active task cleanly to AWAITING_APPROVAL so human takes over.
        active_tasks = (
            await session.scalars(
                select(RobotTaskRow).where(
                    RobotTaskRow.robot_id == robot.id,
                    RobotTaskRow.status.in_(
                        (
                            RobotTaskStatus.PENDING.value,
                            RobotTaskStatus.DISPATCHED.value,
                            RobotTaskStatus.IN_PROGRESS.value,
                        )
                    ),
                )
            )
        ).all()
        for task in active_tasks:
            task.status = RobotTaskStatus.FAILED.value
            task.failure_reason = status_val
            task.completed_at = datetime.now(UTC)
            inc = await session.get(Incident, task.incident_id, with_for_update=True)
            if inc is not None and inc.state in (
                IncidentState.DISPATCHING_ROVER.value,
                IncidentState.INSPECTING.value,
            ):
                asset = await session.get(Asset, inc.asset_id)
                triage = dict(inc.ai_summary_jsonb or {})
                if not triage:
                    triage = build_deterministic_triage(
                        asset_code=asset.asset_code if asset else "UNKNOWN",
                        severity=inc.severity,
                        rule_ids=["ROVER_ABORT_ESCALATION"],
                    )
                inc = await transition_incident(
                    session,
                    incident_id=inc.id,
                    expected_version=inc.version,
                    to_state=IncidentState.AWAITING_APPROVAL,
                    actor_type="SYSTEM",
                    actor_id="robot_orchestrator",
                    details={"reason": status_val, "robot_task_id": str(task.id)},
                    extra_updates={"ai_summary_jsonb": triage},
                )
                await mint_approval_token(session, incident=inc, triage=triage, settings=settings)
    elif status_val == "ONLINE":
        robot.status = RobotStatus.DOCKED.value
        robot.last_heartbeat_at = datetime.now(UTC)
    await session.flush()


async def handle_inspection_report(
    session: AsyncSession,
    raw_report: dict[str, Any],
    settings: Settings,
) -> dict[str, Any]:
    """Validate and persist InspectionReport (`SIMULATED_ROBOT`), run Pass 2 & route incident."""
    report = InspectionReport.model_validate(raw_report)
    if report.data_origin != DataOrigin.SIMULATED_ROBOT:
        raise CareOpsDomainError(
            "InspectionReport must carry data_origin='SIMULATED_ROBOT'."
        )

    task_uuid = UUID(report.robot_task_id)
    task = await session.get(RobotTaskRow, task_uuid)
    if task is None:
        raise ResourceNotFoundError(f"RobotTask {report.robot_task_id} not found.")

    # Idempotency check on UNIQUE(robot_task_id)
    existing = await session.scalar(
        select(InspectionReportRow).where(InspectionReportRow.robot_task_id == task_uuid)
    )
    if existing is not None:
        return {"status": "duplicate_ignored", "inspection_report_id": str(existing.id)}

    now = datetime.now(UTC)
    row = InspectionReportRow(
        id=uuid4(),
        robot_task_id=task.id,
        incident_id=report.incident_id,
        data_origin=report.data_origin.value,
        pose_error_m=report.pose_error_m,
        thermal_max_c=report.thermal_max_c,
        thermal_delta_c=report.thermal_delta_c,
        acoustic_score=report.acoustic_anomaly_score,
        leak_detected=report.leak_visual_detected,
        artifact_uris_jsonb=report.artifacts.model_dump(mode="json"),
        captured_at=report.captured_at,
    )
    try:
        async with session.begin_nested():
            session.add(row)
            await session.flush()
    except IntegrityError:
        return {"status": "duplicate_ignored", "robot_task_id": str(task.id)}

    task.status = RobotTaskStatus.COMPLETED.value
    task.completed_at = now
    session.add(
        IncidentEvidence(
            id=uuid4(),
            incident_id=report.incident_id,
            evidence_type="INSPECTION_REPORT",
            data_origin=DataOrigin.SIMULATED_ROBOT.value,
            source_ref_id=str(row.id),
            payload_jsonb={
                "thermal_max_c": report.thermal_max_c,
                "thermal_ambient_c": report.thermal_ambient_c,
                "thermal_delta_c": report.thermal_delta_c,
                "thermal_anomaly_class": report.thermal_anomaly_class,
                "acoustic_score": report.acoustic_anomaly_score,
                "pose_error_m": report.pose_error_m,
                "leak_detected": report.leak_visual_detected,
                "artifacts": report.artifacts.model_dump(mode="json"),
            },
            captured_at=report.captured_at,
        )
    )
    await session.flush()

    inc = await session.get(Incident, report.incident_id, with_for_update=True)
    if inc is None:
        return {"status": "persisted", "inspection_report_id": str(row.id)}

    if inc.state == IncidentState.INSPECTING.value:
        inc = await transition_incident(
            session,
            incident_id=inc.id,
            expected_version=inc.version,
            to_state=IncidentState.RE_INVESTIGATING,
            actor_type="SYSTEM",
            actor_id="robot_orchestrator",
            details={"inspection_report_id": str(row.id)},
        )
    await session.commit()

    # Run Pass 2 investigation strictly through read-only LangGraph / deterministic fallback.
    ai_report, _meta = await investigate_and_persist(
        session,
        incident_id=inc.id,
        pass_type=InvestigationPassType.POST_INSPECTION,
        settings=settings,
        force_deterministic=(settings.AI_MODE == "OFF"),
    )

    inc = await session.get(Incident, report.incident_id, with_for_update=True)
    if inc is not None and inc.state == IncidentState.RE_INVESTIGATING.value:
        if ai_report.recommended_next_step == RecommendedNextStep.FLAG_SENSOR_DRIFT:
            inc = await transition_incident(
                session,
                incident_id=inc.id,
                expected_version=inc.version,
                to_state=IncidentState.FALSE_POSITIVE,
                actor_type="SYSTEM",
                actor_id="robot_orchestrator",
                details={
                    "reason": "FLAG_SENSOR_DRIFT",
                    "thermal_max_c": report.thermal_max_c,
                    "inspection_report_id": str(row.id),
                },
                extra_updates={"closed_at": datetime.now(UTC)},
            )
        else:
            triage = dict(inc.ai_summary_jsonb or {})
            triage.setdefault(
                "required_role",
                "DUTY_ENGINEER" if inc.severity in ("SEV-1", "SEV-2") else "TECHNICIAN",
            )
            inc = await transition_incident(
                session,
                incident_id=inc.id,
                expected_version=inc.version,
                to_state=IncidentState.AWAITING_APPROVAL,
                actor_type="SYSTEM",
                actor_id="robot_orchestrator",
                details={
                    "recommended_next_step": ai_report.recommended_next_step.value,
                    "inspection_report_id": str(row.id),
                },
                extra_updates={"ai_summary_jsonb": triage},
            )
            await mint_approval_token(session, incident=inc, triage=triage, settings=settings)
        await session.commit()

    return {
        "status": "processed",
        "inspection_report_id": str(row.id),
        "incident_id": str(report.incident_id),
        "incident_state": inc.state if inc else None,
        "recommended_next_step": ai_report.recommended_next_step.value,
    }


async def set_robot_estop(
    session: AsyncSession,
    *,
    robot_code: str,
    active: bool,
    settings: Settings,
    actor_id: str = "dashboard_operator",
) -> dict[str, Any]:
    robot = await session.scalar(select(RobotFleet).where(RobotFleet.robot_code == robot_code))
    if robot is None:
        raise ResourceNotFoundError(f"Robot '{robot_code}' not found.")
    robot.e_stop_active = bool(active)
    robot.status = (
        RobotStatus.E_STOP.value if active else RobotStatus.DOCKED.value
    )
    await session.flush()
    await append_audit_event(
        session,
        actor_type="USER",
        actor_id=actor_id,
        entity_type="robot_fleet",
        entity_id=robot_code,
        action="ROVER_E_STOP_ENGAGED" if active else "ROVER_E_STOP_RELEASED",
        details_jsonb={"e_stop_active": robot.e_stop_active},
    )
    await session.commit()

    await publish_robot_command(
        settings,
        hospital_id="hosp_blr_sim_01",
        robot_code=robot_code,
        command={"command_type": "E_STOP", "active": bool(active)},
    )
    return {
        "robot_code": robot.robot_code,
        "status": robot.status,
        "e_stop_active": robot.e_stop_active,
        "data_origin": DataOrigin.SIMULATED_ROBOT.value,
    }
