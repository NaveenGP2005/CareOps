"""REST API endpoints for robots, dispatch tasks, E-Stop, telemetry, and reports."""

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from fastapi import APIRouter, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from apps.core.config import get_settings
from apps.core.db.audit import append_audit_event
from apps.core.db.models import Asset, Incident, RobotFleet, RobotTaskRow
from apps.core.db.session import get_rw_session
from apps.core.incidents.errors import ResourceNotFoundError
from apps.core.robot_orchestrator.publisher import publish_robot_command
from apps.core.robot_orchestrator.service import (
    handle_inspection_report,
    handle_robot_telemetry,
    set_robot_estop,
    try_dispatch_for_incident,
)
from careops_schemas import DataOrigin, RobotTaskStatus

router = APIRouter(prefix="/api/v1", tags=["robotics"])


class CreateRobotTaskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    incident_id: UUID
    asset_code: str = Field(min_length=1, max_length=64)
    robot_code: str = Field(default="ROVER-01", min_length=1, max_length=64)
    waypoint_override: dict[str, Any] | None = None
    idempotency_key: str | None = Field(default=None, max_length=128)


class EStopRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    active: bool
    actor_id: str = Field(default="dashboard_operator", min_length=1, max_length=64)


@router.get("/robots")
async def list_robots() -> dict[str, Any]:
    async with get_rw_session() as session:
        rows = (await session.scalars(select(RobotFleet).order_by(RobotFleet.robot_code))).all()
        items = [
            {
                "id": str(r.id),
                "robot_code": r.robot_code,
                "status": r.status,
                "battery_pct": r.battery_pct,
                "pose": r.pose_jsonb,
                "e_stop_active": r.e_stop_active,
                "last_heartbeat_at": (
                    r.last_heartbeat_at.isoformat() if r.last_heartbeat_at else None
                ),
                "data_origin": DataOrigin.SIMULATED_ROBOT.value,
            }
            for r in rows
        ]
    return {"data_origin": DataOrigin.SIMULATED_ROBOT.value, "robots": items}


@router.post("/robots/{robot_code}/telemetry")
async def post_robot_telemetry(robot_code: str, payload: dict[str, Any]) -> dict[str, Any]:
    payload = {**payload, "robot_code": robot_code}
    async with get_rw_session() as session:
        robot = await handle_robot_telemetry(session, payload)
        if robot is None:
            raise ResourceNotFoundError(f"Robot '{robot_code}' not found.")
        await session.commit()
        return {
            "robot_code": robot.robot_code,
            "status": robot.status,
            "battery_pct": robot.battery_pct,
            "pose": robot.pose_jsonb,
            "e_stop_active": robot.e_stop_active,
            "data_origin": DataOrigin.SIMULATED_ROBOT.value,
        }


@router.post("/robots/{robot_code}/e-stop")
async def post_robot_estop(robot_code: str, req: EStopRequest) -> dict[str, Any]:
    settings = get_settings()
    async with get_rw_session() as session:
        return await set_robot_estop(
            session,
            robot_code=robot_code,
            active=req.active,
            settings=settings,
            actor_id=req.actor_id,
        )


@router.post("/robot-tasks", status_code=status.HTTP_201_CREATED)
async def create_robot_task(req: CreateRobotTaskRequest) -> dict[str, Any]:
    settings = get_settings()
    async with get_rw_session() as session:
        inc = await session.get(Incident, req.incident_id)
        if inc is None:
            raise ResourceNotFoundError(f"Incident {req.incident_id} not found.")
        asset = await session.scalar(select(Asset).where(Asset.asset_code == req.asset_code))
        if asset is None:
            raise ResourceNotFoundError(f"Asset '{req.asset_code}' not found.")
        task = await try_dispatch_for_incident(
            session,
            incident=inc,
            asset=asset,
            settings=settings,
            robot_code=req.robot_code,
            waypoint_override=req.waypoint_override,
            idempotency_key=req.idempotency_key,
            raise_on_deny=True,
        )
        await session.commit()
        assert task is not None
        return {
            "robot_task_id": str(task.id),
            "incident_id": str(task.incident_id),
            "status": task.status,
            "priority": task.priority,
            "policy_decision_id": task.policy_decision_id,
            "waypoint": task.waypoint_jsonb,
            "data_origin": DataOrigin.SIMULATED_ROBOT.value,
        }


@router.post("/robot-tasks/{task_id}/cancel")
async def cancel_robot_task(task_id: UUID) -> dict[str, Any]:
    settings = get_settings()
    async with get_rw_session() as session:
        task = await session.get(RobotTaskRow, task_id)
        if task is None:
            raise ResourceNotFoundError(f"RobotTask {task_id} not found.")
        task.status = RobotTaskStatus.CANCELLED.value
        task.completed_at = datetime.now(UTC)
        robot = await session.get(RobotFleet, task.robot_id)
        await append_audit_event(
            session,
            actor_type="USER",
            actor_id="dashboard_operator",
            entity_type="robot_task",
            entity_id=str(task.id),
            action="ROBOT_TASK_CANCELLED",
            details_jsonb={"incident_id": str(task.incident_id)},
        )
        await session.commit()
    if robot is not None:
        await publish_robot_command(
            settings,
            hospital_id="hosp_blr_sim_01",
            robot_code=robot.robot_code,
            command={"command_type": "CANCEL", "robot_task_id": str(task_id)},
        )
    return {
        "robot_task_id": str(task_id),
        "status": RobotTaskStatus.CANCELLED.value,
        "data_origin": DataOrigin.SIMULATED_ROBOT.value,
    }


@router.post("/robot-tasks/{task_id}/report")
async def post_robot_task_report(task_id: UUID, payload: dict[str, Any]) -> dict[str, Any]:
    settings = get_settings()
    payload = {**payload, "robot_task_id": str(task_id)}
    async with get_rw_session() as session:
        return await handle_inspection_report(session, payload, settings)

