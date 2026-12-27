"""Live M4 integration tests against Docker PostgreSQL 17 and CareOps Core API."""

import os
from datetime import UTC, datetime, timedelta
from urllib.parse import urlparse, urlunparse
from uuid import uuid4

import httpx
import pytest
from dotenv import dotenv_values
from sqlalchemy import delete, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine

from apps.core.ai_investigator.context_assembler import assemble_context
from apps.core.config import Settings
from apps.core.db.audit import verify_audit_chain
from apps.core.db.models import (
    Approval,
    Asset,
    AuditEvent,
    Incident,
    IncidentEvidence,
    InspectionReportRow,
    MaintenanceAssignmentRow,
    RobotFleet,
    RobotTaskRow,
    Sensor,
    SensorReadingRow,
)
from apps.core.incidents.investigation import investigate_and_persist
from careops_schemas import (
    DataOrigin,
    IncidentState,
    InvestigationMode,
    InvestigationPassType,
    OperatingState,
    QualityFlag,
    RecommendedNextStep,
    RobotTaskStatus,
)

API_BASE = "http://127.0.0.1:8000"


def _resolve_url(env_key: str) -> str:
    env = dotenv_values(".env")
    raw = os.environ.get(env_key) or env.get(env_key)
    if not raw:
        pytest.fail(f"{env_key} must be configured")
    parsed = urlparse(raw)
    if parsed.hostname == "careops-db":
        port = os.environ.get("POSTGRES_HOST_PORT") or env.get("POSTGRES_HOST_PORT") or "5433"
        userinfo = f"{parsed.username}:{parsed.password}@" if parsed.username else ""
        return urlunparse(parsed._replace(netloc=f"{userinfo}127.0.0.1:{port}"))
    return raw


@pytest.fixture
async def rw_engine() -> AsyncEngine:
    engine = create_async_engine(_resolve_url("DATABASE_URL"), pool_pre_ping=True)
    async with engine.connect() as conn:
        ver_num = (await conn.execute(text("SHOW server_version_num"))).scalar_one()
        assert str(ver_num).startswith("17"), (
            f"Expected Docker PostgreSQL 17, got server_version_num={ver_num}"
        )
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest.fixture
async def ro_engine() -> AsyncEngine:
    engine = create_async_engine(_resolve_url("DATABASE_RO_URL"), pool_pre_ping=True)
    try:
        yield engine
    finally:
        await engine.dispose()


async def _prepare_drift_incident(
    session: AsyncSession,
    *,
    asset_code: str = "CHW-PUMP-02",
    with_rover_ir: float | None = None,
) -> Incident:
    asset = await session.scalar(select(Asset).where(Asset.asset_code == asset_code))
    assert asset is not None

    old_ids = (
        await session.scalars(select(Incident.id).where(Incident.asset_id == asset.id))
    ).all()
    if old_ids:
        await session.execute(
            delete(InspectionReportRow).where(InspectionReportRow.incident_id.in_(old_ids))
        )
        await session.execute(
            delete(RobotTaskRow).where(RobotTaskRow.incident_id.in_(old_ids))
        )
        await session.execute(
            delete(MaintenanceAssignmentRow).where(
                MaintenanceAssignmentRow.incident_id.in_(old_ids)
            )
        )
        await session.execute(delete(Approval).where(Approval.incident_id.in_(old_ids)))
        await session.execute(
            delete(IncidentEvidence).where(IncidentEvidence.incident_id.in_(old_ids))
        )
        await session.execute(delete(Incident).where(Incident.id.in_(old_ids)))
    await session.flush()

    now = datetime.now(UTC)
    inc = Incident(
        id=uuid4(),
        incident_number=f"INC-M4-{uuid4().hex[:6].upper()}",
        asset_id=asset.id,
        severity="SEV-2",
        state=IncidentState.AWAITING_APPROVAL.value,
        version=3,
        opened_at=now,
    )
    session.add(inc)
    await session.flush()

    # Seed realistic drift sensor readings: bearing_temp_c=86.0, vib=1.18, curr=50.5
    metric_vals = {
        "bearing_temp_c": 86.0,
        "vibration_rms_mms": 1.18,
        "motor_current_a": 50.5,
    }
    sensors = (await session.scalars(select(Sensor).where(Sensor.asset_id == asset.id))).all()
    for sensor in sensors:
        if sensor.metric in metric_vals:
            ts = now + timedelta(seconds=1)
            session.add(
                SensorReadingRow(
                    sensor_id=sensor.id,
                    recorded_at=ts,
                    value=metric_vals[sensor.metric],
                    operating_state=OperatingState.RUNNING_STEADY.value,
                    quality_flag=QualityFlag.GOOD.value,
                    data_origin=DataOrigin.SYNTHETIC_TWIN.value,
                    message_id=f"m4-{uuid4().hex[:10]}",
                )
            )

    session.add(
        IncidentEvidence(
            id=uuid4(),
            incident_id=inc.id,
            evidence_type="ALERT_EVENT",
            data_origin=DataOrigin.SYNTHETIC_TWIN.value,
            source_ref_id=f"alert-{uuid4().hex[:8]}",
            payload_jsonb={"rule_id": "THERMAL_WARN", "value": 86.0},
            captured_at=now,
        )
    )

    if with_rover_ir is not None:
        robot = await session.scalar(select(RobotFleet).where(RobotFleet.robot_code == "ROVER-01"))
        assert robot is not None
        task = RobotTaskRow(
            id=uuid4(),
            incident_id=inc.id,
            robot_id=robot.id,
            target_asset_id=asset.id,
            policy_decision_id=f"pol-{uuid4().hex[:8]}",
            status=RobotTaskStatus.COMPLETED.value,
            priority=2,
            waypoint_jsonb={"x": 6.4, "y": 2.1, "yaw": 1.57, "frame_id": "map"},
            idempotency_key=f"idem-{uuid4().hex[:12]}",
            dispatched_at=now - timedelta(seconds=60),
            completed_at=now,
        )
        session.add(task)
        await session.flush()
        session.add(
            InspectionReportRow(
                id=uuid4(),
                robot_task_id=task.id,
                incident_id=inc.id,
                data_origin=DataOrigin.SIMULATED_ROBOT.value,
                pose_error_m=0.07,
                thermal_max_c=with_rover_ir,
                thermal_delta_c=with_rover_ir - 30.0,
                acoustic_score=0.14,
                leak_detected=False,
                artifact_uris_jsonb={},
                captured_at=now,
            )
        )

    await session.commit()
    return inc


async def test_node1_enforces_careops_ai_ro_readonly(
    rw_engine: AsyncEngine, ro_engine: AsyncEngine
) -> None:
    async with AsyncSession(rw_engine, expire_on_commit=False) as rw:
        inc = await _prepare_drift_incident(rw, asset_code="CHW-PUMP-02")

    async with AsyncSession(ro_engine, expire_on_commit=False) as ro:
        bundle = await assemble_context(
            incident_id=inc.id,
            pass_type=InvestigationPassType.INITIAL,
            ro_session=ro,
        )
        assert bundle.db_role == "careops_ai_ro"
        assert bundle.prompt_tokens_est < 1200

        with pytest.raises(DBAPIError):
            await ro.execute(
                text(
                    "UPDATE incidents SET severity = 'SEV-1' WHERE id = :id"
                ),
                {"id": str(inc.id)},
            )
            await ro.commit()


async def test_gemini_503_and_429_failover_cleanly(
    rw_engine: AsyncEngine, ro_engine: AsyncEngine
) -> None:
    async with AsyncSession(rw_engine, expire_on_commit=False) as rw:
        inc = await _prepare_drift_incident(rw, asset_code="CHW-PUMP-02")

    for status_code in (503, 429):
        def _fail(_req: httpx.Request, _code: int = status_code) -> httpx.Response:
            return httpx.Response(_code, json={"error": "upstream unavailable"})

        settings = Settings(
            _env_file=None,
            AI_MODE="CLOUD_WITH_FALLBACK",
            GEMINI_API_KEY="mock-key",
        )
        async with (
            AsyncSession(rw_engine, expire_on_commit=False) as rw,
            AsyncSession(ro_engine, expire_on_commit=False) as ro,
        ):
            report, meta = await investigate_and_persist(
                rw,
                incident_id=inc.id,
                pass_type=InvestigationPassType.INITIAL,
                settings=settings,
                transport=httpx.MockTransport(_fail),
                ro_session=ro,
            )
        assert report.investigation_mode == InvestigationMode.DETERMINISTIC_FALLBACK
        assert meta["db_role"] == "careops_ai_ro"


@pytest.mark.live_stack
async def test_api_investigate_off_mode_persists_report_and_audit(
    rw_engine: AsyncEngine,
) -> None:
    async with AsyncSession(rw_engine, expire_on_commit=False) as rw:
        inc = await _prepare_drift_incident(rw, asset_code="CHW-PUMP-02")

    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(
            f"{API_BASE}/api/v1/incidents/{inc.id}/investigate",
            json={"pass_type": "INITIAL", "force_deterministic": False},
        )
    assert resp.status_code == 200
    assert resp.headers.get("X-CareOps-DB-Role") == "careops_ai_ro"
    body = resp.json()
    assert body["investigation_mode"] == InvestigationMode.DETERMINISTIC_FALLBACK.value
    assert body["recommended_next_step"] == RecommendedNextStep.RECOMMEND_ROVER_INSPECTION.value

    async with AsyncSession(rw_engine, expire_on_commit=False) as rw:
        ev = await rw.scalar(
            select(IncidentEvidence).where(
                IncidentEvidence.incident_id == inc.id,
                IncidentEvidence.evidence_type == "AI_REPORT",
            )
        )
        assert ev is not None
        audit_row = await rw.scalar(
            select(AuditEvent).where(
                AuditEvent.entity_id == str(inc.id),
                AuditEvent.action == "AI_INVESTIGATION_COMPLETED",
            )
        )
        assert audit_row is not None
        ok, err = await verify_audit_chain(rw)
        assert ok is True, err


@pytest.mark.live_stack
async def test_pass2_rover_ir_disproves_drift_via_api(rw_engine: AsyncEngine) -> None:
    async with AsyncSession(rw_engine, expire_on_commit=False) as rw:
        inc = await _prepare_drift_incident(
            rw, asset_code="CHW-PUMP-02", with_rover_ir=52.0
        )

    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(
            f"{API_BASE}/api/v1/incidents/{inc.id}/investigate",
            json={"pass_type": "POST_INSPECTION", "force_deterministic": False},
        )
    assert resp.status_code == 200
    body = resp.json()
    assert body["pass_type"] == "POST_INSPECTION"
    assert body["recommended_next_step"] == RecommendedNextStep.FLAG_SENSOR_DRIFT.value

