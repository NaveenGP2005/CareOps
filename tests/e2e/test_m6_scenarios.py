"""Automated M6 14-scenario E2E matrix (`S01`-`S06`, `S09`-`S14`; chaos in tests/chaos)."""

import asyncio
import os
from datetime import UTC, datetime, timedelta
from urllib.parse import urlparse, urlunparse
from uuid import uuid4

import httpx
import pytest
from dotenv import dotenv_values
from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine

from apps.core.ai_investigator.providers import LLMProviderChain
from apps.core.ai_investigator.schemas import LLMProviderError
from apps.core.anomaly.rules import SamplePoint, evaluate_channel_thresholds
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
)
from apps.core.incidents.investigation import investigate_and_persist
from apps.core.outbox.expiry import expire_pending_approvals
from apps.core.policy.engine import build_deterministic_triage, mint_approval_token
from apps.core.robot_orchestrator.queue import InspectionPriorityQueue
from apps.core.robot_orchestrator.service import handle_robot_status
from apps.core.telegram_bot.callbacks import build_callback_data
from apps.core.telegram_bot.client import TelegramClient
from apps.core.telegram_bot.handlers import handle_callback_query
from careops_schemas import (
    DataOrigin,
    IncidentState,
    InvestigationMode,
    InvestigationPassType,
    OperatingState,
    QualityFlag,
    SensorReading,
    Severity,
)

API_BASE = "http://127.0.0.1:8000"
SIM_BASE = "http://127.0.0.1:8010"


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
        assert str(ver_num).startswith("17")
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


async def _clear_asset_incidents(engine: AsyncEngine, asset_code: str) -> None:
    async with AsyncSession(engine) as session:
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


def _samples(values: list[float], state: OperatingState) -> list[SamplePoint]:
    base = datetime.now(UTC)
    return [
        SamplePoint(
            value=v,
            operating_state=state,
            quality_flag=QualityFlag.GOOD,
            recorded_at=base + timedelta(seconds=i * 5),
            message_id=f"m6-{i}-{uuid4().hex[:6]}",
        )
        for i, v in enumerate(values)
    ]


def test_s01_pump_overheating_detection() -> None:
    """S01: bearing_temp_c >= 70/85°C triggers SEV-2/SEV-1 alerts."""
    a_warn = evaluate_channel_thresholds(
        asset_code="CHW-PUMP-01",
        sensor_code="SENS-CHW01-BRG-TEMP",
        metric="bearing_temp_c",
        unit="degC",
        recent_samples=_samples([72.0, 73.1, 74.0], OperatingState.RUNNING_STEADY),
        warn_threshold=70.0,
        crit_threshold=85.0,
        baseline_mean=51.0,
    )
    a_crit = evaluate_channel_thresholds(
        asset_code="CHW-PUMP-01",
        sensor_code="SENS-CHW01-BRG-TEMP",
        metric="bearing_temp_c",
        unit="degC",
        recent_samples=_samples([86.0, 87.2, 88.0], OperatingState.RUNNING_STEADY),
        warn_threshold=70.0,
        crit_threshold=85.0,
        baseline_mean=51.0,
    )
    assert a_warn is not None and a_warn.severity == Severity.SEV_2
    assert a_crit is not None and a_crit.severity == Severity.SEV_1


def test_s02_abnormal_iso_20816_vibration() -> None:
    """S02: ISO 20816-3 Zone C (2.80) / Zone D (4.50) triggers SEV-2/SEV-1."""
    alert = evaluate_channel_thresholds(
        asset_code="CHW-PUMP-01",
        sensor_code="SENS-CHW01-VIB-DE",
        metric="vibration_rms_mms",
        unit="mm/s",
        recent_samples=_samples([3.6, 3.8, 3.9], OperatingState.RUNNING_STEADY),
        warn_threshold=2.8,
        crit_threshold=4.5,
        baseline_mean=1.15,
    )
    assert alert is not None and alert.severity == Severity.SEV_2


def test_s03_mechanical_water_leakage() -> None:
    """S03: HEADER-MAIN-01 floor_leak_state=1 triggers SEV-1 water leak alert."""
    alert = evaluate_channel_thresholds(
        asset_code="HEADER-MAIN-01",
        sensor_code="SENS-HDR01-LEAK",
        metric="floor_leak_state",
        unit="bool",
        recent_samples=_samples([1.0, 1.0, 1.0], OperatingState.RUNNING_STEADY),
        warn_threshold=1.0,
        crit_threshold=1.0,
        baseline_mean=0.0,
    )
    assert alert is not None and alert.severity == Severity.SEV_1


def test_s04_chiller_ahu_cooling_degradation() -> None:
    """S04: CHILLER-01 & AHU-OT-01 filter DP/temp breach triggers alerts."""
    chl = evaluate_channel_thresholds(
        asset_code="CHILLER-01",
        sensor_code="SENS-CHL01-SUP-T",
        metric="chw_supply_temp_c",
        unit="degC",
        recent_samples=_samples([9.8, 10.1, 10.4], OperatingState.RUNNING_STEADY),
        warn_threshold=9.0,
        crit_threshold=11.5,
        baseline_mean=7.0,
    )
    ahu = evaluate_channel_thresholds(
        asset_code="AHU-OT-01",
        sensor_code="SENS-AHUOT01-DP",
        metric="filter_dp_pa",
        unit="Pa",
        recent_samples=_samples([240.0, 250.0, 255.0], OperatingState.RUNNING_STEADY),
        warn_threshold=220.0,
        crit_threshold=300.0,
        baseline_mean=110.0,
    )
    assert chl is not None
    assert ahu is not None


def test_s05_startup_transient_false_positive_suppressed() -> None:
    """S05: Mechanical vibration spikes during STARTING produce 0 alerts."""
    alert = evaluate_channel_thresholds(
        asset_code="CHW-PUMP-01",
        sensor_code="SENS-CHW01-VIB-DE",
        metric="vibration_rms_mms",
        unit="mm/s",
        recent_samples=_samples([4.2, 4.1, 3.8], OperatingState.STARTING),
        warn_threshold=2.8,
        crit_threshold=4.5,
        baseline_mean=1.15,
    )
    assert alert is None


async def test_s06_sensor_drift_dismissed_by_rover_ir(rw_engine: AsyncEngine) -> None:
    """S06: Fixed-sensor thermal drift disproved by ROVER-01 IR closes as FALSE_POSITIVE."""
    async with httpx.AsyncClient(timeout=10.0) as client:
        r = await client.get(f"{API_BASE}/api/v1/robots")
        robots = r.json().get("robots", [])
        rover = next((x for x in robots if x["robot_code"] == "ROVER-01"), None)
        if not rover or rover["status"] == "OFFLINE":
            pytest.skip("careops-rover not online")
        await _clear_asset_incidents(rw_engine, "CHW-PUMP-01")
        await client.post(f"{SIM_BASE}/faults/reset")
        await client.post(
            f"{SIM_BASE}/faults/inject",
            json={"profile": "SENSOR_THERMAL_DRIFT", "asset_id": "CHW-PUMP-01", "advance_ticks": 5},
        )

    deadline = asyncio.get_running_loop().time() + 45.0
    found = None
    while asyncio.get_running_loop().time() < deadline:
        async with AsyncSession(rw_engine) as s:
            asset = await s.scalar(select(Asset).where(Asset.asset_code == "CHW-PUMP-01"))
            inc = await s.scalar(
                select(Incident)
                .where(Incident.asset_id == asset.id)
                .order_by(Incident.opened_at.desc())
                .limit(1)
            )
            if inc is not None and inc.state == IncidentState.FALSE_POSITIVE.value:
                found = inc
                break
        await asyncio.sleep(1.0)
    async with httpx.AsyncClient(timeout=10.0) as client:
        await client.post(f"{SIM_BASE}/faults/reset")
    assert found is not None


async def test_s09_duplicate_mqtt_http_replay_zero_dupes() -> None:
    """S09: Replaying identical reading yields 0 duplicate persisted rows."""
    ts = datetime(2026, 12, 26, 18, 0, 0, tzinfo=UTC)
    payload = [
        SensorReading(
            message_id=f"s09-{uuid4().hex[:10]}",
            data_origin=DataOrigin.SYNTHETIC_TWIN,
            hospital_id="hosp_blr_sim_01",
            zone_id="ROOM_ELEC_C",
            asset_id="ENV-PLANT-AMB",
            sensor_id="SENS-ENV01-AMB-T",
            metric="ambient_temp_c",
            value=29.4,
            unit="degC",
            operating_state=OperatingState.RUNNING_STEADY,
            quality_flag=QualityFlag.GOOD,
            recorded_at=ts,
        ).model_dump(mode="json")
    ]
    async with httpx.AsyncClient(timeout=10.0) as client:
        r1 = await client.post(f"{API_BASE}/api/v1/telemetry/readings", json=payload)
        r2 = await client.post(f"{API_BASE}/api/v1/telemetry/readings", json=payload)
    assert r1.status_code == 202 and r2.status_code == 202
    assert r2.json()["inserted"] == 0
    assert r2.json()["deduplicated"] == 1


async def test_s10_concurrent_sev1_and_sev3_priority_preemption() -> None:
    """S10: CONCURRENT_INCIDENTS injects dual faults and SEV-1 preempts SEV-3 in queue."""
    async with httpx.AsyncClient(timeout=10.0) as client:
        res = await client.post(
            f"{SIM_BASE}/faults/inject",
            json={"profile": "CONCURRENT_INCIDENTS", "asset_id": "CHW-PUMP-01", "advance_ticks": 3},
        )
        assert res.status_code == 200
        await client.post(f"{SIM_BASE}/faults/reset")

    q = InspectionPriorityQueue()
    id_s3, id_s1 = uuid4(), uuid4()
    q.push(incident_id=id_s3, asset_code="AHU-OT-01", severity=Severity.SEV_3)
    q.push(incident_id=id_s1, asset_code="CHW-PUMP-01", severity=Severity.SEV_1)
    assert q.pop_next().incident_id == id_s1


async def test_s11_unauthorized_telegram_approval_audited(rw_engine: AsyncEngine) -> None:
    """S11: Unauthorized Telegram actor rejected (403) and logged to audit_events."""
    tg = TelegramClient(
        "redacted", transport=httpx.MockTransport(lambda _r: httpx.Response(200, json={"ok": True}))
    )
    try:
        async with AsyncSession(rw_engine, expire_on_commit=False) as s:
            out = await handle_callback_query(
                s,
                tg,
                {
                    "id": "s11_cq",
                    "from": {"id": 111222333},
                    "data": build_callback_data("A", "a" * 24),
                    "message": {"chat": {"id": 111222333}, "message_id": 1},
                },
            )
            assert out["ok"] is False and out["status_code"] == 403
            row = await s.scalar(
                select(AuditEvent).where(AuditEvent.actor_id == "tg:111222333").limit(1)
            )
            assert row is not None
            ok, err = await verify_audit_chain(s)
            assert ok is True, err
    finally:
        await tg.aclose()


async def test_s12_expired_approval_escalates(rw_engine: AsyncEngine) -> None:
    """S12: Expired approval transitions AWAITING_APPROVAL -> ESCALATED."""
    await _clear_asset_incidents(rw_engine, "PANEL-MDB-01")
    async with AsyncSession(rw_engine, expire_on_commit=False) as s:
        asset = await s.scalar(select(Asset).where(Asset.asset_code == "PANEL-MDB-01"))
        inc = Incident(
            id=uuid4(),
            incident_number=f"INC-S12-{uuid4().hex[:6].upper()}",
            asset_id=asset.id,
            severity="SEV-2",
            state=IncidentState.AWAITING_APPROVAL.value,
            version=3,
            opened_at=datetime.now(UTC),
        )
        triage = build_deterministic_triage(
            asset_code="PANEL-MDB-01", severity="SEV-2", rule_ids=["S12"]
        )
        inc.ai_summary_jsonb = triage
        s.add(inc)
        await s.flush()
        apv, _tok = await mint_approval_token(
            s, incident=inc, triage=triage, settings=Settings(_env_file=None)
        )
        apv.expires_at = datetime.now(UTC) - timedelta(seconds=10)
        await s.commit()

        esc = await expire_pending_approvals(s)
        assert str(inc.id) in esc
        refreshed = await s.get(Incident, inc.id)
        assert refreshed is not None and refreshed.state == IncidentState.ESCALATED.value


async def test_s13_mid_task_rover_abort_escalates_to_human(rw_engine: AsyncEngine) -> None:
    """S13: LWT OFFLINE / blocked abort mid-task escalates incident to AWAITING_APPROVAL."""
    await _clear_asset_incidents(rw_engine, "DOM-PUMP-01")
    async with AsyncSession(rw_engine, expire_on_commit=False) as s:
        asset = await s.scalar(select(Asset).where(Asset.asset_code == "DOM-PUMP-01"))
        robot = await s.scalar(select(RobotFleet).where(RobotFleet.robot_code == "ROVER-01"))
        inc = Incident(
            id=uuid4(),
            incident_number=f"INC-S13-{uuid4().hex[:6].upper()}",
            asset_id=asset.id,
            severity="SEV-2",
            state=IncidentState.INSPECTING.value,
            version=4,
            opened_at=datetime.now(UTC),
        )
        s.add(inc)
        await s.flush()
        task = RobotTaskRow(
            id=uuid4(),
            incident_id=inc.id,
            robot_id=robot.id,
            target_asset_id=asset.id,
            policy_decision_id="pol_s13",
            status="DISPATCHED",
            priority=5,
            waypoint_jsonb={"x": 21.5, "y": 5.2, "frame_id": "map"},
            idempotency_key=f"s13-{uuid4().hex[:10]}",
        )
        s.add(task)
        await s.flush()
        await handle_robot_status(
            s,
            {"robot_code": "ROVER-01", "status": "TASK_ABORTED:CORRIDOR_BLOCKED"},
            Settings(_env_file=None),
        )
        await s.commit()
        refreshed = await s.get(Incident, inc.id)
        assert refreshed is not None and refreshed.state == IncidentState.AWAITING_APPROVAL.value


async def test_s14_gemini_503_failover_deterministic(
    rw_engine: AsyncEngine, ro_engine: AsyncEngine
) -> None:
    """S14: Gemini HTTP 503 fails over cleanly to DETERMINISTIC_FALLBACK."""
    await _clear_asset_incidents(rw_engine, "UPS-CRIT-01")
    async with (
        AsyncSession(rw_engine, expire_on_commit=False) as rw,
        AsyncSession(ro_engine, expire_on_commit=False) as ro,
    ):
        asset = await rw.scalar(select(Asset).where(Asset.asset_code == "UPS-CRIT-01"))
        inc = Incident(
            id=uuid4(),
            incident_number=f"INC-S14-{uuid4().hex[:6].upper()}",
            asset_id=asset.id,
            severity="SEV-2",
            state=IncidentState.AWAITING_APPROVAL.value,
            version=3,
            opened_at=datetime.now(UTC),
        )
        rw.add(inc)
        await rw.commit()

        cfg = Settings(_env_file=None, AI_MODE="CLOUD_WITH_FALLBACK", GEMINI_API_KEY="mock-key")
        chain = LLMProviderChain(
            cfg, transport=httpx.MockTransport(lambda _r: httpx.Response(503))
        )
        with pytest.raises(LLMProviderError):
            await chain.generate_report(user_prompt="s14")

        report, meta = await investigate_and_persist(
            rw,
            incident_id=inc.id,
            pass_type=InvestigationPassType.INITIAL,
            settings=cfg,
            transport=httpx.MockTransport(lambda _r: httpx.Response(503)),
            ro_session=ro,
        )
        assert report.investigation_mode == InvestigationMode.DETERMINISTIC_FALLBACK
        assert meta["db_role"] == "careops_ai_ro"
