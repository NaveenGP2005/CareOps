"""Self-healing chaos tests covering Blueprint scenarios S07 (MQTT restart) and S08 (DB 503)."""

import asyncio
import subprocess
from datetime import UTC, datetime
from uuid import uuid4

import httpx
from fastapi.testclient import TestClient

from apps.core.main import create_app
from careops_schemas import DataOrigin, OperatingState, QualityFlag, SensorReading

API_BASE = "http://127.0.0.1:8000"


async def test_s07_mqtt_broker_restart_recovery_and_http_fallback() -> None:
    """S07: Restart careops-mqtt, verify HTTP 202 fallback stays alive and broker heals."""
    res = subprocess.run(
        ["docker", "restart", "careops-mqtt"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stderr

    # HTTP fallback must continue accepting readings while MQTT recovers.
    payload = [
        SensorReading(
            message_id=f"s07-{uuid4().hex[:10]}",
            data_origin=DataOrigin.SYNTHETIC_TWIN,
            hospital_id="hosp_blr_sim_01",
            zone_id="ROOM_ELEC_C",
            asset_id="ENV-PLANT-AMB",
            sensor_id="SENS-ENV01-AMB-T",
            metric="ambient_temp_c",
            value=30.1,
            unit="degC",
            operating_state=OperatingState.RUNNING_STEADY,
            quality_flag=QualityFlag.GOOD,
            recorded_at=datetime.now(UTC),
        ).model_dump(mode="json")
    ]
    async with httpx.AsyncClient(timeout=10.0) as client:
        fb = await client.post(f"{API_BASE}/api/v1/telemetry/readings", json=payload)
        assert fb.status_code == 202

        # Wait for careops-core-api readiness (db + mqtt) to report 200 again.
        deadline = asyncio.get_running_loop().time() + 30.0
        ready_ok = False
        while asyncio.get_running_loop().time() < deadline:
            r = await client.get(f"{API_BASE}/api/v1/health/ready")
            if r.status_code == 200 and r.json()["checks"]["mqtt"] == "ok":
                ready_ok = True
                break
            await asyncio.sleep(1.0)
    assert ready_ok is True


async def test_s08_db_transient_outage_returns_503_then_recovers(monkeypatch) -> None:
    """S08: Simulated DB outage yields clean 503 readiness, live DB reports 200."""
    app = create_app()

    async def _down(_timeout_sec: float = 2.0) -> str:
        return "unreachable"

    monkeypatch.setattr("apps.core.main._check_database", _down)
    client = TestClient(app)
    r_down = client.get("/api/v1/health/ready")
    assert r_down.status_code == 503
    assert r_down.json()["checks"]["database"] == "unreachable"

    # Confirm live CareOps container remains healthy on real PostgreSQL 17.
    async with httpx.AsyncClient(timeout=10.0) as live:
        r_live = await live.get(f"{API_BASE}/api/v1/health/ready")
    assert r_live.status_code == 200
    assert r_live.json()["checks"]["database"] == "ok"
