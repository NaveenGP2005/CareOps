"""Milestone 1 live integration tests against the Docker `core` stack."""

import asyncio
import os
import time
from datetime import UTC, datetime
from urllib.parse import urlparse, urlunparse
from uuid import uuid4

import httpx
import paho.mqtt.client as mqtt
import pytest
from dotenv import dotenv_values
from sqlalchemy import delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine

from apps.core.db.models import DeadLetterEvent, Sensor, SensorReadingRow
from careops_schemas import DataOrigin, OperatingState, QualityFlag, SensorReading, telemetry_topic
from simulation.sensor_simulator.models import FaultProfile

pytestmark = pytest.mark.live_stack
API_BASE = "http://127.0.0.1:8000"
SIM_BASE = "http://127.0.0.1:8010"


def _dotenv() -> dict[str, str | None]:
    return dotenv_values(".env")


def _resolve_db_url() -> str:
    env = _dotenv()
    raw = os.environ.get("DATABASE_URL") or env.get("DATABASE_URL")
    if not raw:
        pytest.fail("DATABASE_URL must be configured")
    parsed = urlparse(raw)
    if parsed.hostname == "careops-db":
        port = os.environ.get("POSTGRES_HOST_PORT") or env.get("POSTGRES_HOST_PORT") or "5433"
        userinfo = f"{parsed.username}:{parsed.password}@" if parsed.username else ""
        return urlunparse(parsed._replace(netloc=f"{userinfo}127.0.0.1:{port}"))
    return raw


def _mqtt_publish_sync(topic: str, payloads: list[str]) -> None:
    env = _dotenv()
    host = os.environ.get("MQTT_HOST") or env.get("MQTT_HOST") or "127.0.0.1"
    port = int(os.environ.get("MQTT_PORT") or env.get("MQTT_PORT") or "1883")
    user = os.environ.get("MQTT_SIM_USER") or env.get("MQTT_SIM_USER") or "careops_sim"
    pw = os.environ.get("MQTT_SIM_PASS") or env.get("MQTT_SIM_PASS") or ""

    client = mqtt.Client(
        callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
        protocol=mqtt.MQTTv5,
    )
    client.username_pw_set(user, pw)
    client.connect(host, port, keepalive=15)
    client.loop_start()
    try:
        for payload in payloads:
            info = client.publish(topic, payload=payload, qos=1)
            info.wait_for_publish(timeout=5.0)
    finally:
        client.loop_stop()
        client.disconnect()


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


async def test_core_services_ready_and_40_channels_persist(db_engine: AsyncEngine) -> None:
    async with httpx.AsyncClient(timeout=5.0) as client:
        ready = await client.get(f"{API_BASE}/api/v1/health/ready")
        assert ready.status_code == 200
        assert ready.json()["checks"] == {"database": "ok", "mqtt": "ok"}

        sim_health = await client.get(f"{SIM_BASE}/health")
        assert sim_health.status_code == 200
        assert sim_health.json()["channels"] == 40
        assert sim_health.json()["mqtt_connected"] is True

    deadline = time.monotonic() + 20.0
    distinct_sensors = 0
    while time.monotonic() < deadline:
        async with AsyncSession(db_engine) as session:
            distinct_sensors = await session.scalar(
                select(func.count(func.distinct(SensorReadingRow.sensor_id))).where(
                    SensorReadingRow.data_origin == DataOrigin.SYNTHETIC_TWIN.value
                )
            )
        if distinct_sensors == 40:
            break
        await asyncio.sleep(1.0)
    assert distinct_sensors == 40


async def test_50x_duplicate_mqtt_replay_inserts_zero_duplicates(db_engine: AsyncEngine) -> None:
    ts = datetime(2026, 12, 26, 23, 50, 5, tzinfo=UTC)
    msg_id = f"msg_replay_{uuid4().hex[:10]}"
    reading = SensorReading(
        message_id=msg_id,
        data_origin=DataOrigin.SYNTHETIC_TWIN,
        hospital_id="hosp_blr_sim_01",
        zone_id="ROOM_MECH_A",
        asset_id="CHW-PUMP-01",
        sensor_id="SENS-CHW01-VIB-DE",
        metric="vibration_rms_mms",
        value=1.23,
        unit="mm/s",
        operating_state=OperatingState.RUNNING_STEADY,
        quality_flag=QualityFlag.GOOD,
        recorded_at=ts,
    )
    topic = telemetry_topic(reading.hospital_id, reading.zone_id, reading.asset_id)
    _mqtt_publish_sync(topic, [reading.model_dump_json()] * 50)

    deadline = time.monotonic() + 10.0
    count = 0
    while time.monotonic() < deadline:
        async with AsyncSession(db_engine) as session:
            sensor_id = await session.scalar(
                select(Sensor.id).where(Sensor.sensor_code == "SENS-CHW01-VIB-DE")
            )
            count = await session.scalar(
                select(func.count())
                .select_from(SensorReadingRow)
                .where(
                    SensorReadingRow.sensor_id == sensor_id,
                    SensorReadingRow.recorded_at == ts,
                )
            )
        if count >= 1:
            break
        await asyncio.sleep(0.5)

    # Allow any trailing duplicates in broker queue to flush through worker.
    await asyncio.sleep(1.5)
    async with AsyncSession(db_engine) as session:
        sensor_id = await session.scalar(
            select(Sensor.id).where(Sensor.sensor_code == "SENS-CHW01-VIB-DE")
        )
        final_count = await session.scalar(
            select(func.count())
            .select_from(SensorReadingRow)
            .where(
                SensorReadingRow.sensor_id == sensor_id,
                SensorReadingRow.recorded_at == ts,
            )
        )
        assert final_count == 1
        await session.execute(
            delete(SensorReadingRow).where(
                SensorReadingRow.sensor_id == sensor_id,
                SensorReadingRow.recorded_at == ts,
            )
        )
        await session.commit()


async def test_malformed_mqtt_goes_to_dlq_without_halting_ingestion(
    db_engine: AsyncEngine,
) -> None:
    marker = f"malformed_m1_{uuid4().hex[:8]}"
    bad_payload = f"{{not-valid-json-{marker}"
    ts = datetime(2026, 12, 26, 23, 51, 5, tzinfo=UTC)
    good_reading = SensorReading(
        message_id=f"msg_after_dlq_{marker}",
        data_origin=DataOrigin.SYNTHETIC_TWIN,
        hospital_id="hosp_blr_sim_01",
        zone_id="ROOM_MECH_A",
        asset_id="CHW-PUMP-01",
        sensor_id="SENS-CHW01-VIB-DE",
        metric="vibration_rms_mms",
        value=1.28,
        unit="mm/s",
        operating_state=OperatingState.RUNNING_STEADY,
        quality_flag=QualityFlag.GOOD,
        recorded_at=ts,
    )
    topic = telemetry_topic("hosp_blr_sim_01", "ROOM_MECH_A", "CHW-PUMP-01")
    _mqtt_publish_sync(topic, [bad_payload, good_reading.model_dump_json()])

    deadline = time.monotonic() + 10.0
    dlq_found = False
    good_found = False
    while time.monotonic() < deadline:
        async with AsyncSession(db_engine) as session:
            dlq_row = await session.scalar(
                select(DeadLetterEvent).where(DeadLetterEvent.raw_payload.contains(marker))
            )
            dlq_found = dlq_row is not None
            sensor_id = await session.scalar(
                select(Sensor.id).where(Sensor.sensor_code == "SENS-CHW01-VIB-DE")
            )
            good_count = await session.scalar(
                select(func.count())
                .select_from(SensorReadingRow)
                .where(
                    SensorReadingRow.sensor_id == sensor_id,
                    SensorReadingRow.recorded_at == ts,
                )
            )
            good_found = good_count == 1
        if dlq_found and good_found:
            break
        await asyncio.sleep(0.5)

    assert dlq_found is True
    assert good_found is True

    async with AsyncSession(db_engine) as session:
        sensor_id = await session.scalar(
            select(Sensor.id).where(Sensor.sensor_code == "SENS-CHW01-VIB-DE")
        )
        await session.execute(
            delete(DeadLetterEvent).where(DeadLetterEvent.raw_payload.contains(marker))
        )
        await session.execute(
            delete(SensorReadingRow).where(
                SensorReadingRow.sensor_id == sensor_id,
                SensorReadingRow.recorded_at == ts,
            )
        )
        await session.commit()


async def test_http_fallback_returns_202_and_deduplicates(db_engine: AsyncEngine) -> None:
    ts = datetime(2026, 12, 26, 23, 52, 5, tzinfo=UTC)
    payload = SensorReading(
        message_id=f"msg_http_{uuid4().hex[:10]}",
        data_origin=DataOrigin.SYNTHETIC_TWIN,
        hospital_id="hosp_blr_sim_01",
        zone_id="ROOM_MECH_A",
        asset_id="CHW-PUMP-01",
        sensor_id="SENS-CHW01-BRG-TEMP",
        metric="bearing_temp_c",
        value=52.1,
        unit="degC",
        operating_state=OperatingState.RUNNING_STEADY,
        quality_flag=QualityFlag.GOOD,
        recorded_at=ts,
    ).model_dump(mode="json")

    async with httpx.AsyncClient(timeout=5.0) as client:
        r1 = await client.post(f"{API_BASE}/api/v1/telemetry/readings", json=payload)
        assert r1.status_code == 202
        assert r1.json()["inserted"] == 1
        assert r1.json()["deduplicated"] == 0

        r2 = await client.post(f"{API_BASE}/api/v1/telemetry/readings", json=payload)
        assert r2.status_code == 202
        assert r2.json()["inserted"] == 0
        assert r2.json()["deduplicated"] == 1

    async with AsyncSession(db_engine) as session:
        sensor_id = await session.scalar(
            select(Sensor.id).where(Sensor.sensor_code == "SENS-CHW01-BRG-TEMP")
        )
        await session.execute(
            delete(SensorReadingRow).where(
                SensorReadingRow.sensor_id == sensor_id,
                SensorReadingRow.recorded_at == ts,
            )
        )
        await session.commit()


async def test_all_7_fault_profiles_via_simulator_http_api(db_engine: AsyncEngine) -> None:
    profiles_and_ticks = (
        (FaultProfile.NORMAL, 1),
        (FaultProfile.GRADUAL_BEARING_DEGRADATION, 70),
        (FaultProfile.SUDDEN_BREAKDOWN, 1),
        (FaultProfile.SENSOR_THERMAL_DRIFT, 2),
        (FaultProfile.STARTUP_TRANSIENT, 1),
        (FaultProfile.EQUIPMENT_RECOVERY, 15),
        (FaultProfile.CONCURRENT_INCIDENTS, 1),
    )

    async with httpx.AsyncClient(timeout=5.0) as client:
        try:
            for profile, advance in profiles_and_ticks:
                resp = await client.post(
                    f"{SIM_BASE}/faults/inject",
                    json={
                        "profile": profile.value,
                        "asset_id": "CHW-PUMP-01",
                        "advance_ticks": advance,
                    },
                )
                assert resp.status_code == 200, f"{profile}: {resp.text}"
                body = resp.json()
                assert body["profile"] == profile.value
                pump = body["state"]["assets"]["CHW-PUMP-01"]

                if profile == FaultProfile.GRADUAL_BEARING_DEGRADATION:
                    assert pump["latent_health_d"] >= 0.8
                    assert pump["vibration_rms_mms"] >= 3.5
                elif profile == FaultProfile.SUDDEN_BREAKDOWN:
                    assert pump["vibration_rms_mms"] >= 6.0
                elif profile == FaultProfile.SENSOR_THERMAL_DRIFT:
                    assert pump["sensor_bias_c"] == 35.0
                    assert pump["sensor_bearing_temp_c"] - pump["true_bearing_temp_c"] >= 34.5
                elif profile == FaultProfile.STARTUP_TRANSIENT:
                    assert pump["operating_state"] == "STARTING"
                    assert pump["vibration_rms_mms"] >= 3.8
                elif profile == FaultProfile.EQUIPMENT_RECOVERY:
                    assert pump["sensor_bias_c"] == 0.0
                    assert pump["vibration_rms_mms"] < 2.0
                elif profile == FaultProfile.CONCURRENT_INCIDENTS:
                    assert pump["vibration_rms_mms"] >= 6.0
                    ahu = body["state"]["assets"]["AHU-OT-01"]
                    assert ahu["extra_metrics"]["filter_dp_pa"] > 220.0

            # Allow simulator's immediate publish for CONCURRENT_INCIDENTS to persist.
            deadline = time.monotonic() + 8.0
            latest_vib = None
            while time.monotonic() < deadline:
                async with AsyncSession(db_engine) as session:
                    vib_id = await session.scalar(
                        select(Sensor.id).where(Sensor.sensor_code == "SENS-CHW01-VIB-DE")
                    )
                    latest_vib = await session.scalar(
                        select(SensorReadingRow.value)
                        .where(SensorReadingRow.sensor_id == vib_id)
                        .order_by(SensorReadingRow.recorded_at.desc())
                        .limit(1)
                    )
                if latest_vib is not None and latest_vib >= 6.0:
                    break
                await asyncio.sleep(0.5)
            assert latest_vib is not None and latest_vib >= 6.0
        finally:
            reset = await client.post(f"{SIM_BASE}/faults/reset")
            assert reset.status_code == 200

