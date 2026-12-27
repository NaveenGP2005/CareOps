"""Live M5 closed-loop integration test (requires `--profile core --profile robotics`)."""

import asyncio
import os
from urllib.parse import urlparse, urlunparse

import httpx
import pytest
from dotenv import dotenv_values
from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine

from apps.core.db.models import (
    Approval,
    Asset,
    Incident,
    IncidentEvidence,
    InspectionReportRow,
    MaintenanceAssignmentRow,
    RobotTaskRow,
)
from careops_schemas import IncidentState

pytestmark = pytest.mark.live_stack
API_BASE = "http://127.0.0.1:8000"


def _resolve_db_url() -> str:
    env = dotenv_values(".env")
    raw = os.environ.get("DATABASE_URL") or env.get("DATABASE_URL")
    if not raw:
        pytest.fail("DATABASE_URL must be configured")
    parsed = urlparse(raw)
    if parsed.hostname == "careops-db":
        port = os.environ.get("POSTGRES_HOST_PORT") or env.get("POSTGRES_HOST_PORT") or "5433"
        userinfo = f"{parsed.username}:{parsed.password}@" if parsed.username else ""
        return urlunparse(parsed._replace(netloc=f"{userinfo}127.0.0.1:{port}"))
    return raw


@pytest.fixture
async def db_engine() -> AsyncEngine:
    engine = create_async_engine(_resolve_db_url(), pool_pre_ping=True)
    async with engine.connect() as conn:
        ver_num = (await conn.execute(text("SHOW server_version_num"))).scalar_one()
        assert str(ver_num).startswith("17"), (
            f"Expected Docker PostgreSQL 17, got server_version_num={ver_num}"
        )
    try:
        yield engine
    finally:
        await engine.dispose()


async def _rover_is_online() -> bool:
    async with httpx.AsyncClient(timeout=5.0) as client:
        resp = await client.get(f"{API_BASE}/api/v1/robots")
    if resp.status_code != 200:
        return False
    robots = resp.json().get("robots", [])
    rover = next((r for r in robots if r["robot_code"] == "ROVER-01"), None)
    return bool(rover and rover["status"] != "OFFLINE" and not rover["e_stop_active"])


async def _clear_pump_incidents(db_engine: AsyncEngine, asset_code: str = "CHW-PUMP-01") -> None:
    async with AsyncSession(db_engine) as session:
        asset = await session.scalar(select(Asset).where(Asset.asset_code == asset_code))
        if asset is None:
            return
        ids = (
            await session.scalars(select(Incident.id).where(Incident.asset_id == asset.id))
        ).all()
        if ids:
            await session.execute(
                delete(InspectionReportRow).where(InspectionReportRow.incident_id.in_(ids))
            )
            await session.execute(delete(RobotTaskRow).where(RobotTaskRow.incident_id.in_(ids)))
            await session.execute(
                delete(MaintenanceAssignmentRow).where(
                    MaintenanceAssignmentRow.incident_id.in_(ids)
                )
            )
            await session.execute(delete(Approval).where(Approval.incident_id.in_(ids)))
            await session.execute(
                delete(IncidentEvidence).where(IncidentEvidence.incident_id.in_(ids))
            )
            await session.execute(delete(Incident).where(Incident.id.in_(ids)))
        await session.commit()


async def _wait_for_incident_state(
    db_engine: AsyncEngine,
    asset_code: str,
    target_states: set[str],
    *,
    timeout_sec: float = 45.0,
    require_inspection_report: bool = False,
) -> Incident:
    deadline = asyncio.get_running_loop().time() + timeout_sec
    while asyncio.get_running_loop().time() < deadline:
        async with AsyncSession(db_engine) as session:
            asset = await session.scalar(select(Asset).where(Asset.asset_code == asset_code))
            if asset is not None:
                stmt = select(Incident).where(
                    Incident.asset_id == asset.id,
                    Incident.state.in_(target_states),
                )
                if require_inspection_report:
                    stmt = stmt.join(
                        InspectionReportRow, InspectionReportRow.incident_id == Incident.id
                    )
                inc = await session.scalar(stmt.order_by(Incident.opened_at.desc()).limit(1))
                if inc is not None:
                    return inc
        await asyncio.sleep(1.0)
    raise AssertionError(f"Timed out waiting for {asset_code} incident in {target_states}")


async def _wait_for_rover_docked(timeout_sec: float = 25.0) -> None:
    deadline = asyncio.get_running_loop().time() + timeout_sec
    async with httpx.AsyncClient(timeout=5.0) as client:
        while asyncio.get_running_loop().time() < deadline:
            r = await client.get(f"{API_BASE}/api/v1/robots")
            rover = next((x for x in r.json()["robots"] if x["robot_code"] == "ROVER-01"), None)
            if rover and rover["status"] in ("DOCKED", "IDLE"):
                return
            await asyncio.sleep(1.0)


async def test_sensor_drift_disproved_by_rover_closes_false_positive(
    db_engine: AsyncEngine,
) -> None:
    if not await _rover_is_online():
        pytest.skip("careops-rover (--profile robotics) is not running")

    await _clear_pump_incidents(db_engine, "CHW-PUMP-01")
    await _wait_for_rover_docked()

    async with httpx.AsyncClient(timeout=15.0) as client:
        await client.post(f"{API_BASE}/api/v1/dev/faults/reset")
        resp = await client.post(
            f"{API_BASE}/api/v1/dev/faults/inject",
            json={"profile": "SENSOR_THERMAL_DRIFT", "asset_id": "CHW-PUMP-01", "advance_ticks": 5},
        )
        assert resp.status_code == 200

    inc = await _wait_for_incident_state(
        db_engine, "CHW-PUMP-01", {IncidentState.FALSE_POSITIVE.value}, timeout_sec=75.0
    )
    async with AsyncSession(db_engine) as session:
        ir = await session.scalar(
            select(InspectionReportRow).where(InspectionReportRow.incident_id == inc.id)
        )
        assert ir is not None
        assert ir.data_origin == "SIMULATED_ROBOT"
        assert ir.thermal_max_c < 60.0
        wo_count = (
            await session.scalars(
                select(MaintenanceAssignmentRow).where(
                    MaintenanceAssignmentRow.incident_id == inc.id
                )
            )
        ).all()
        assert len(wo_count) == 0

    async with httpx.AsyncClient(timeout=10.0) as client:
        await client.post(f"{API_BASE}/api/v1/dev/faults/reset")


async def test_real_bearing_degradation_confirms_hotspot_and_awaits_approval(
    db_engine: AsyncEngine,
) -> None:
    if not await _rover_is_online():
        pytest.skip("careops-rover (--profile robotics) is not running")

    await _clear_pump_incidents(db_engine, "CHW-PUMP-01")
    await _wait_for_rover_docked()

    async with httpx.AsyncClient(timeout=15.0) as client:
        await client.post(f"{API_BASE}/api/v1/dev/faults/reset")
        resp = await client.post(
            f"{API_BASE}/api/v1/dev/faults/inject",
            json={
                "profile": "GRADUAL_BEARING_DEGRADATION",
                "asset_id": "CHW-PUMP-01",
                "advance_ticks": 75,
            },
        )
        assert resp.status_code == 200

    inc = await _wait_for_incident_state(
        db_engine,
        "CHW-PUMP-01",
        {IncidentState.AWAITING_APPROVAL.value},
        timeout_sec=75.0,
        require_inspection_report=True,
    )
    async with AsyncSession(db_engine) as session:
        ir = await session.scalar(
            select(InspectionReportRow).where(InspectionReportRow.incident_id == inc.id)
        )
        assert ir is not None
        assert ir.data_origin == "SIMULATED_ROBOT"
        assert ir.thermal_max_c >= 70.0

    async with httpx.AsyncClient(timeout=10.0) as client:
        await client.post(f"{API_BASE}/api/v1/dev/faults/reset")

