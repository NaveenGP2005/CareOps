"""Standalone MQTT telemetry ingestion worker (`careops/v1/+/+/+/telemetry`, QoS 1)."""

import asyncio
import contextlib
import logging
import signal
import time
from pathlib import Path

import aiomqtt

from apps.core.config import get_settings
from apps.core.db.session import dispose_engines, get_rw_session_factory
from apps.core.ingestion.service import TelemetryIngestionService

logger = logging.getLogger("careops.ingestion.worker")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")

TELEMETRY_SUBSCRIPTION = "careops/v1/+/+/+/telemetry"
HEARTBEAT_FILE = Path("/tmp/ingestion_healthy")


def _touch_heartbeat() -> None:
    with contextlib.suppress(OSError):
        HEARTBEAT_FILE.write_text(f"{time.time():.3f}\n", encoding="utf-8")


async def _heartbeat_loop(stop_event: asyncio.Event, connected: asyncio.Event) -> None:
    while not stop_event.is_set():
        if connected.is_set():
            _touch_heartbeat()
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop_event.wait(), timeout=5.0)


async def run_worker() -> None:
    settings = get_settings()
    if not settings.MQTT_HOST:
        raise RuntimeError("MQTT_HOST must be configured for the ingestion worker.")

    mqtt_pass = settings.MQTT_PASS.get_secret_value() if settings.MQTT_PASS else None
    service = TelemetryIngestionService(get_rw_session_factory())

    stop_event = asyncio.Event()
    connected = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(NotImplementedError):
            loop.add_signal_handler(sig, stop_event.set)

    hb_task = asyncio.create_task(_heartbeat_loop(stop_event, connected))
    backoff_sec = 1.0

    try:
        while not stop_event.is_set():
            try:
                async with aiomqtt.Client(
                    hostname=settings.MQTT_HOST,
                    port=settings.MQTT_PORT,
                    username=settings.MQTT_USER,
                    password=mqtt_pass,
                    protocol=aiomqtt.ProtocolVersion.V5,
                ) as client:
                    await client.subscribe(TELEMETRY_SUBSCRIPTION, qos=1)
                    connected.set()
                    _touch_heartbeat()
                    backoff_sec = 1.0
                    logger.info(
                        "Ingestion worker subscribed to %s on %s:%s (QoS 1)",
                        TELEMETRY_SUBSCRIPTION,
                        settings.MQTT_HOST,
                        settings.MQTT_PORT,
                    )
                    async for message in client.messages:
                        if stop_event.is_set():
                            break
                        res = await service.ingest_raw_payload(message.payload, source="mqtt")
                        _touch_heartbeat()
                        if res.dead_lettered:
                            logger.warning(
                                "Dead-lettered malformed MQTT payload on %s", message.topic
                            )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                connected.clear()
                logger.warning(
                    "Ingestion worker error: %s; reconnecting in %.1fs", exc, backoff_sec
                )
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(stop_event.wait(), timeout=backoff_sec)
                backoff_sec = min(30.0, backoff_sec * 2.0)
    finally:
        connected.clear()
        stop_event.set()
        hb_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await hb_task
        with contextlib.suppress(OSError):
            HEARTBEAT_FILE.unlink()
        await dispose_engines()


if __name__ == "__main__":
    asyncio.run(run_worker())

