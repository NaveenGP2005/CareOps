"""Direct PostgreSQL 17 + Mosquitto 2.x integration test (cross-platform Windows + Linux CI)."""

import os
import threading
from datetime import UTC, datetime
from urllib.parse import urlparse, urlunparse
from uuid import uuid4

import paho.mqtt.client as mqtt
import pytest
from dotenv import dotenv_values
from sqlalchemy import delete, func, select, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from apps.core.db.models import Sensor, SensorReadingRow
from apps.core.ingestion.service import TelemetryIngestionService
from careops_schemas import (
    DataOrigin,
    OperatingState,
    QualityFlag,
    SensorReading,
    telemetry_topic,
)


def _env(key: str, default: str = "") -> str:
    dotenv = dotenv_values(".env")
    return os.environ.get(key) or dotenv.get(key) or default


def _resolve_db_url() -> str:
    raw = _env("DATABASE_URL")
    if not raw:
        pytest.fail("DATABASE_URL must be configured")
    parsed = urlparse(raw)
    if parsed.hostname == "careops-db":
        port = _env("POSTGRES_HOST_PORT", "5433")
        userinfo = f"{parsed.username}:{parsed.password}@" if parsed.username else ""
        return urlunparse(parsed._replace(netloc=f"{userinfo}127.0.0.1:{port}"))
    return raw


@pytest.fixture
async def db_engine() -> AsyncEngine:
    engine = create_async_engine(_resolve_db_url(), pool_pre_ping=True)
    async with engine.connect() as conn:
        ver_num = (await conn.execute(text("SHOW server_version_num"))).scalar_one()
        assert str(ver_num).startswith("17"), (
            f"Expected PostgreSQL 17, got server_version_num={ver_num}"
        )
    try:
        yield engine
    finally:
        await engine.dispose()


def _mqtt_roundtrip(
    *,
    host: str,
    port: int,
    core_user: str,
    core_pass: str,
    sim_user: str,
    sim_pass: str,
    topic: str,
    payload: str,
    marker: bytes,
) -> list[bytes]:
    received: list[bytes] = []
    sub_ready = threading.Event()
    got_both = threading.Event()

    sub = mqtt.Client(
        callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
        protocol=mqtt.MQTTv5,
    )
    sub.username_pw_set(core_user, core_pass)

    def _on_subscribe(_client, _ud, _mid, _reason_codes, _props) -> None:
        sub_ready.set()

    def _on_message(_client, _ud, msg) -> None:
        if marker in msg.payload:
            received.append(msg.payload)
            if len(received) >= 2:
                got_both.set()

    sub.on_subscribe = _on_subscribe
    sub.on_message = _on_message
    sub.connect(host, port, keepalive=15)
    sub.loop_start()
    sub.subscribe(topic, qos=1)
    assert sub_ready.wait(timeout=5.0), "MQTT subscriber failed to confirm subscription"

    pub = mqtt.Client(
        callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
        protocol=mqtt.MQTTv5,
    )
    pub.username_pw_set(sim_user, sim_pass)
    pub.connect(host, port, keepalive=15)
    pub.loop_start()
    try:
        for _ in range(2):
            info = pub.publish(topic, payload=payload, qos=1)
            info.wait_for_publish(timeout=5.0)
        got_both.wait(timeout=5.0)
    finally:
        pub.loop_stop()
        pub.disconnect()
        sub.loop_stop()
        sub.disconnect()
    return received


async def test_mqtt_auth_pubsub_and_idempotent_ingestion(db_engine: AsyncEngine) -> None:
    host = _env("MQTT_HOST", "127.0.0.1")
    if host == "careops-mqtt":
        host = "127.0.0.1"
    port = int(_env("MQTT_PORT", "1883"))
    core_user = _env("MQTT_USER", "careops_core")
    core_pass = _env("MQTT_PASS")
    sim_user = _env("MQTT_SIM_USER", "careops_sim")
    sim_pass = _env("MQTT_SIM_PASS")

    ts = datetime(2026, 12, 26, 22, 15, 0, tzinfo=UTC)
    reading = SensorReading(
        message_id=f"mqtt_ci_{uuid4().hex[:10]}",
        data_origin=DataOrigin.SYNTHETIC_TWIN,
        hospital_id="hosp_blr_sim_01",
        zone_id="ROOM_ELEC_C",
        asset_id="ENV-PLANT-AMB",
        sensor_id="SENS-ENV01-AMB-T",
        metric="ambient_temp_c",
        value=28.5,
        unit="degC",
        operating_state=OperatingState.RUNNING_STEADY,
        quality_flag=QualityFlag.GOOD,
        recorded_at=ts,
    )
    topic = telemetry_topic(reading.hospital_id, reading.zone_id, reading.asset_id)
    received = _mqtt_roundtrip(
        host=host,
        port=port,
        core_user=core_user,
        core_pass=core_pass,
        sim_user=sim_user,
        sim_pass=sim_pass,
        topic=topic,
        payload=reading.model_dump_json(),
        marker=reading.message_id.encode("utf-8"),
    )
    assert len(received) == 2

    # Ensure deterministic direct-service check even when a live `careops-ingestion` container
    # is concurrently subscribed to the same broker in local Docker environments.
    async with AsyncSession(db_engine) as session:
        sid_pre = await session.scalar(
            select(Sensor.id).where(Sensor.sensor_code == "SENS-ENV01-AMB-T")
        )
        await session.execute(
            delete(SensorReadingRow).where(
                SensorReadingRow.sensor_id == sid_pre,
                SensorReadingRow.recorded_at == ts,
            )
        )
        await session.commit()

    factory = async_sessionmaker(db_engine, expire_on_commit=False)
    service = TelemetryIngestionService(factory)
    r1 = await service.ingest_raw_payload(received[0], source="mqtt")
    r2 = await service.ingest_raw_payload(received[1], source="mqtt")
    assert r1.inserted == 1
    assert r2.inserted == 0
    assert r2.deduplicated == 1

    async with AsyncSession(db_engine) as session:
        sid = await session.scalar(
            select(Sensor.id).where(Sensor.sensor_code == "SENS-ENV01-AMB-T")
        )
        cnt = await session.scalar(
            select(func.count())
            .select_from(SensorReadingRow)
            .where(SensorReadingRow.sensor_id == sid, SensorReadingRow.recorded_at == ts)
        )
        assert cnt == 1
        await session.execute(
            delete(SensorReadingRow).where(
                SensorReadingRow.sensor_id == sid,
                SensorReadingRow.recorded_at == ts,
            )
        )
        await session.commit()
