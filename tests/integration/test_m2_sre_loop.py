"""Milestone 2 end-to-end integration test against the live Docker stack (AI_MODE=OFF)."""

import asyncio
import os
import time
from datetime import UTC, datetime, timedelta
from urllib.parse import urlparse, urlunparse

import httpx
import pytest
from dotenv import dotenv_values
from sqlalchemy import delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine

from apps.core.db.audit import verify_audit_chain
from apps.core.db.models import (
    Approval,
    Asset,
    Incident,
    IncidentEvidence,
    InspectionReportRow,
    InventoryItem,
    MaintenanceAssignmentRow,
    RobotTaskRow,
    Sensor,
    SensorReadingRow,
)
from careops_schemas import DataOrigin, IncidentState, OperatingState, QualityFlag, SensorReading

pytestmark = pytest.mark.live_stack
API_BASE = "http://127.0.0.1:8000"
SIM_BASE = "http://127.0.0.1:8010"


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


async def _cleanup_pump_incidents(db_engine: AsyncEngine) -> None:
    """Clean up open/test incidents on CHW-PUMP-01 so the test starts from a clean slate.

    Note: `audit_events` is strictly append-only and never deleted.
    """
    async with AsyncSession(db_engine) as session:
        pump_id = await session.scalar(select(Asset.id).where(Asset.asset_code == "CHW-PUMP-01"))
        if pump_id is None:
            return
        inc_ids = (
            await session.scalars(select(Incident.id).where(Incident.asset_id == pump_id))
        ).all()
        if inc_ids:
            await session.execute(
                delete(InspectionReportRow).where(InspectionReportRow.incident_id.in_(inc_ids))
            )
            await session.execute(delete(RobotTaskRow).where(RobotTaskRow.incident_id.in_(inc_ids)))
            await session.execute(
                delete(MaintenanceAssignmentRow).where(
                    MaintenanceAssignmentRow.incident_id.in_(inc_ids)
                )
            )
            await session.execute(
                delete(Approval).where(Approval.incident_id.in_(inc_ids))
            )
            await session.execute(
                delete(IncidentEvidence).where(IncidentEvidence.incident_id.in_(inc_ids))
            )
            await session.execute(delete(Incident).where(Incident.id.in_(inc_ids)))
        await session.execute(
            InventoryItem.__table__.update()
            .where(InventoryItem.sku == "BRG-SKF-6208-2RS")
            .values(qty_available=4, qty_reserved=0)
        )
        await session.commit()


async def test_m2_zero_ai_full_closed_loop(db_engine: AsyncEngine) -> None:
    async with httpx.AsyncClient(timeout=10.0) as client:
        # Reset simulator and clean prior CHW-PUMP-01 incidents.
        assert (await client.post(f"{SIM_BASE}/faults/reset")).status_code == 200
        await _cleanup_pump_incidents(db_engine)

        # 1. STARTUP_TRANSIENT must create 0 incidents (ensure simulator publishes fresh baseline
        #    and clear any leftover faulted pump readings from earlier tests first).
        async with AsyncSession(db_engine) as session:
            pump_sids = (
                await session.scalars(
                    select(Sensor.id)
                    .join(Asset, Asset.id == Sensor.asset_id)
                    .where(Asset.asset_code == "CHW-PUMP-01")
                )
            ).all()
            if pump_sids:
                await session.execute(
                    delete(SensorReadingRow).where(SensorReadingRow.sensor_id.in_(pump_sids))
                )
            await session.commit()

        r_start = await client.post(
            f"{SIM_BASE}/faults/inject",
            json={
                "profile": "STARTUP_TRANSIENT",
                "asset_id": "CHW-PUMP-01",
                "advance_ticks": 0,
            },
        )
        assert r_start.status_code == 200
        await asyncio.sleep(2.5)
        async with AsyncSession(db_engine) as session:
            pump_id = await session.scalar(
                select(Asset.id).where(Asset.asset_code == "CHW-PUMP-01")
            )
            cnt_after_startup = await session.scalar(
                select(func.count()).select_from(Incident).where(Incident.asset_id == pump_id)
            )
        assert cnt_after_startup == 0

        # 2. Inject GRADUAL_BEARING_DEGRADATION -> expect EXACTLY 1 deduplicated incident.
        r_fault = await client.post(
            f"{SIM_BASE}/faults/inject",
            json={
                "profile": "GRADUAL_BEARING_DEGRADATION",
                "asset_id": "CHW-PUMP-01",
                "advance_ticks": 70,
            },
        )
        assert r_fault.status_code == 200

        # Feed 3 deterministic RUNNING_STEADY high-vibration ticks via HTTP fallback as well
        # so detection triggers reliably even between simulator ticks.
        base_ts = datetime.now(UTC)
        batch = []
        for idx in range(3):
            ts = base_ts + timedelta(seconds=5 * idx)
            batch.append(
                SensorReading(
                    message_id=f"m2_fault_{idx}_{int(base_ts.timestamp())}",
                    data_origin=DataOrigin.SYNTHETIC_TWIN,
                    hospital_id="hosp_blr_sim_01",
                    zone_id="ROOM_MECH_A",
                    asset_id="CHW-PUMP-01",
                    sensor_id="SENS-CHW01-VIB-DE",
                    metric="vibration_rms_mms",
                    value=3.95,
                    unit="mm/s",
                    operating_state=OperatingState.RUNNING_STEADY,
                    quality_flag=QualityFlag.GOOD,
                    recorded_at=ts,
                ).model_dump(mode="json")
            )
        ingest = await client.post(f"{API_BASE}/api/v1/telemetry/readings", json=batch)
        assert ingest.status_code == 202

        # Locate the single open incident (wait briefly if ROVER-01 is inspecting under robotics).
        deadline = time.monotonic() + 35.0
        inc = None
        while time.monotonic() < deadline:
            inc_list = (
                await client.get(f"{API_BASE}/api/v1/incidents?asset_code=CHW-PUMP-01")
            ).json()["incidents"]
            assert len(inc_list) == 1
            inc = inc_list[0]
            if inc["state"] == IncidentState.AWAITING_APPROVAL.value:
                break
            await asyncio.sleep(1.0)
        assert inc is not None
        inc_id = inc["id"]
        assert inc["state"] == IncidentState.AWAITING_APPROVAL.value
        token = inc["pending_approval"]["demo_token"]
        assert token

        # 3. Premature closure attempt must fail (RFC 7807 409).
        close_early = await client.post(f"{API_BASE}/api/v1/incidents/{inc_id}/close")
        assert close_early.status_code == 409
        assert "application/problem+json" in close_early.headers.get("content-type", "")

        # 4. Unauthorized RBAC user (tech_ravi) rejected (403).
        deny = await client.post(
            f"{API_BASE}/api/v1/approvals/{token}/decide",
            json={"decision": "APPROVE", "username": "tech_ravi"},
        )
        assert deny.status_code == 403

        # 5. Authorized approval (eng_anita) creates WO & reserves BRG-SKF-6208-2RS atomically.
        approve = await client.post(
            f"{API_BASE}/api/v1/approvals/{token}/decide",
            json={"decision": "APPROVE", "username": "eng_anita"},
        )
        assert approve.status_code == 200
        app_body = approve.json()
        assert app_body["incident_state"] == IncidentState.MAINTENANCE_IN_PROGRESS.value
        wo_code = app_body["work_order_code"]
        assert wo_code
        expected_reserved = len(app_body["reserved_skus"])
        if "BRG-SKF-6208-2RS" in app_body["reserved_skus"]:
            async with AsyncSession(db_engine) as session:
                inv = await session.scalar(
                    select(InventoryItem).where(InventoryItem.sku == "BRG-SKF-6208-2RS")
                )
                assert inv is not None
                assert inv.qty_available == 3
                assert inv.qty_reserved == 1
        else:
            # Under live LLM_LANGGRAPH mode the model may propose a zero-parts calibration check.
            assert expected_reserved == 0

        # 6. Token replay rejected (409).
        replay = await client.post(
            f"{API_BASE}/api/v1/approvals/{token}/decide",
            json={"decision": "APPROVE", "username": "eng_anita"},
        )
        assert replay.status_code == 409

        # 7. Complete work order -> VERIFYING_RECOVERY (still blocks premature close).
        comp = await client.post(
            f"{API_BASE}/api/v1/maintenance/{wo_code}/complete",
            json={"human_signoff_by": "eng_anita", "notes": "Bearing replaced."},
        )
        assert comp.status_code == 200
        assert comp.json()["incident_state"] == IncidentState.VERIFYING_RECOVERY.value

        close_mid = await client.post(f"{API_BASE}/api/v1/incidents/{inc_id}/close")
        assert close_mid.status_code == 409

        # 8. Stream 13 clean recovery ticks (5s apart => genuine 60s span) -> CLOSED + postmortem.
        await client.post(f"{SIM_BASE}/faults/reset")
        rec_start = datetime.now(UTC) + timedelta(seconds=10)
        rec_batch = []
        for idx in range(13):
            ts = rec_start + timedelta(seconds=5 * idx)
            rec_batch.append(
                SensorReading(
                    message_id=f"m2_rec_vib_{idx}_{int(rec_start.timestamp())}",
                    data_origin=DataOrigin.SYNTHETIC_TWIN,
                    hospital_id="hosp_blr_sim_01",
                    zone_id="ROOM_MECH_A",
                    asset_id="CHW-PUMP-01",
                    sensor_id="SENS-CHW01-VIB-DE",
                    metric="vibration_rms_mms",
                    value=1.18,
                    unit="mm/s",
                    operating_state=OperatingState.RUNNING_STEADY,
                    quality_flag=QualityFlag.GOOD,
                    recorded_at=ts,
                ).model_dump(mode="json")
            )
            rec_batch.append(
                SensorReading(
                    message_id=f"m2_rec_tmp_{idx}_{int(rec_start.timestamp())}",
                    data_origin=DataOrigin.SYNTHETIC_TWIN,
                    hospital_id="hosp_blr_sim_01",
                    zone_id="ROOM_MECH_A",
                    asset_id="CHW-PUMP-01",
                    sensor_id="SENS-CHW01-BRG-TEMP",
                    metric="bearing_temp_c",
                    value=52.0,
                    unit="degC",
                    operating_state=OperatingState.RUNNING_STEADY,
                    quality_flag=QualityFlag.GOOD,
                    recorded_at=ts,
                ).model_dump(mode="json")
            )
        r_rec = await client.post(f"{API_BASE}/api/v1/telemetry/readings", json=rec_batch)
        assert r_rec.status_code == 202

        # Verify closed + populated NABH postmortem.
        deadline = time.monotonic() + 5.0
        final_inc = None
        while time.monotonic() < deadline:
            final_inc = (await client.get(f"{API_BASE}/api/v1/incidents/{inc_id}")).json()
            if final_inc["state"] == IncidentState.CLOSED.value:
                break
            await asyncio.sleep(0.5)
        assert final_inc is not None
        assert final_inc["state"] == IncidentState.CLOSED.value
        assert final_inc["postmortem_available"] is True

        pm = await client.get(f"{API_BASE}/api/v1/incidents/{inc_id}/postmortem")
        assert pm.status_code == 200
        assert "SYNTHETIC_TWIN" in pm.json()["markdown"]
        assert "FMS.7.b" in pm.json()["markdown"]

        # Verify SHA-256 audit hash-chain integrity end-to-end.
        async with AsyncSession(db_engine) as session:
            ok, err = await verify_audit_chain(session)
            assert ok is True, err

        # Cleanup synthetic test readings pushed with future timestamps.
        async with AsyncSession(db_engine) as session:
            sids = (
                await session.scalars(
                    select(Sensor.id).where(
                        Sensor.sensor_code.in_(("SENS-CHW01-VIB-DE", "SENS-CHW01-BRG-TEMP"))
                    )
                )
            ).all()
            await session.execute(
                delete(SensorReadingRow).where(
                    SensorReadingRow.sensor_id.in_(sids),
                    SensorReadingRow.recorded_at >= rec_start,
                )
            )
            await session.commit()

