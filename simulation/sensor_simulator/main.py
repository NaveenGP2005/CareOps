"""Standalone FastAPI control plane (:8010) + MQTT QoS 1 publisher for the digital twin."""

import asyncio
import contextlib
import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime

import aiomqtt
from fastapi import FastAPI, HTTPException, status

from careops_schemas import DataOrigin, SensorReading, telemetry_topic
from simulation.sensor_simulator.catalog import CHANNELS
from simulation.sensor_simulator.models import (
    FaultInjectRequest,
    FaultInjectResponse,
    HealthResponse,
    SimulatorStateResponse,
)
from simulation.sensor_simulator.physics import PlantRoomSimulator

logger = logging.getLogger("careops.simulator")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")


class _SimulatorRuntime:
    def __init__(self) -> None:
        seed = int(os.environ.get("SIM_SEED", "42"))
        tick_seconds = float(os.environ.get("SIM_TICK_SECONDS", "5"))
        self.sim = PlantRoomSimulator(seed=seed, tick_seconds=tick_seconds)
        self.mqtt_host = os.environ.get("MQTT_HOST", "careops-mqtt")
        self.mqtt_port = int(os.environ.get("MQTT_PORT", "1883"))
        self.mqtt_user = os.environ.get("MQTT_SIM_USER") or os.environ.get("MQTT_USER")
        self.mqtt_pass = os.environ.get("MQTT_SIM_PASS") or os.environ.get("MQTT_PASS")
        self.mqtt_connected = False
        self.wake_event = asyncio.Event()
        self._stop_event = asyncio.Event()
        self._lock = asyncio.Lock()

    def stop(self) -> None:
        self._stop_event.set()
        self.wake_event.set()

    async def publish_readings(
        self, client: aiomqtt.Client, readings: list[SensorReading]
    ) -> None:
        for reading in readings:
            topic = telemetry_topic(reading.hospital_id, reading.zone_id, reading.asset_id)
            await client.publish(topic, payload=reading.model_dump_json(), qos=1)

    async def run_loop(self) -> None:
        backoff_sec = 1.0
        while not self._stop_event.is_set():
            try:
                async with aiomqtt.Client(
                    hostname=self.mqtt_host,
                    port=self.mqtt_port,
                    username=self.mqtt_user,
                    password=self.mqtt_pass,
                    protocol=aiomqtt.ProtocolVersion.V5,
                ) as client:
                    self.mqtt_connected = True
                    backoff_sec = 1.0
                    logger.info(
                        "Simulator connected to MQTT %s:%s (user=%s, tick=%ss, channels=%d)",
                        self.mqtt_host,
                        self.mqtt_port,
                        self.mqtt_user,
                        self.sim.tick_seconds,
                        len(CHANNELS),
                    )
                    while not self._stop_event.is_set():
                        async with self._lock:
                            readings = self.sim.step(now=datetime.now(UTC))
                        await self.publish_readings(client, readings)
                        self.wake_event.clear()
                        with contextlib.suppress(TimeoutError):
                            await asyncio.wait_for(
                                self.wake_event.wait(), timeout=self.sim.tick_seconds
                            )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.mqtt_connected = False
                logger.warning("Simulator MQTT error: %s; reconnecting in %.1fs", exc, backoff_sec)
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self._stop_event.wait(), timeout=backoff_sec)
                backoff_sec = min(30.0, backoff_sec * 2.0)
        self.mqtt_connected = False


runtime = _SimulatorRuntime()


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    task = asyncio.create_task(runtime.run_loop())
    try:
        yield
    finally:
        runtime.stop()
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


app = FastAPI(
    title="CareOps Digital Twin Simulator",
    version="0.1.0",
    lifespan=lifespan,
)


@app.get("/health", response_model=HealthResponse, tags=["health"])
async def health() -> HealthResponse:
    return HealthResponse(
        status="healthy",
        service="careops-simulator",
        data_origin=DataOrigin.SYNTHETIC_TWIN,
        tick_count=runtime.sim.tick_count,
        mqtt_connected=runtime.mqtt_connected,
        channels=len(CHANNELS),
    )


@app.get("/state", response_model=SimulatorStateResponse, tags=["state"])
async def get_state() -> SimulatorStateResponse:
    async with runtime._lock:
        return runtime.sim.snapshot()


@app.post("/faults/inject", response_model=FaultInjectResponse, tags=["faults"])
async def inject_fault(req: FaultInjectRequest) -> FaultInjectResponse:
    async with runtime._lock:
        try:
            runtime.sim.inject_fault(
                req.profile,
                asset_id=req.asset_id,
                drift_bias_c=req.drift_bias_c,
            )
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(exc),
            ) from exc
        for _ in range(req.advance_ticks):
            runtime.sim.step()
        # Keep live published timestamps anchored to wall-clock UTC after fast-forwarding physics.
        runtime.sim.sim_time = datetime.now(UTC)
        snap = runtime.sim.snapshot()
    runtime.wake_event.set()
    return FaultInjectResponse(
        status="applied",
        data_origin=DataOrigin.SYNTHETIC_TWIN,
        profile=req.profile,
        asset_id=req.asset_id,
        advanced_ticks=req.advance_ticks,
        state=snap,
    )


@app.post("/faults/reset", response_model=SimulatorStateResponse, tags=["faults"])
async def reset_faults() -> SimulatorStateResponse:
    async with runtime._lock:
        runtime.sim.reset_all()
        runtime.sim.sim_time = datetime.now(UTC)
        snap = runtime.sim.snapshot()
    runtime.wake_event.set()
    return snap
