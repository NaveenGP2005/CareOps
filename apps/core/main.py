"""CareOps Core FastAPI application (health probes + HTTP telemetry fallback)."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI, Response, status
from sqlalchemy import text

from apps.core.api.telemetry import router as telemetry_router
from apps.core.config import Settings, get_settings
from apps.core.db.session import dispose_engines, get_rw_engine
from careops_schemas import DataOrigin


async def _check_tcp(host: str, port: int, timeout_sec: float = 1.5) -> bool:
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout=timeout_sec)
        writer.close()
        await writer.wait_closed()
        return True
    except OSError:
        return False


async def _check_database(timeout_sec: float = 2.0) -> str:
    try:
        engine = get_rw_engine()

        async def _ping() -> None:
            async with engine.connect() as conn:
                await conn.execute(text("SELECT 1"))

        await asyncio.wait_for(_ping(), timeout=timeout_sec)
        return "ok"
    except Exception:
        return "unreachable"


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    try:
        yield
    finally:
        await dispose_engines()


def create_app() -> FastAPI:
    """Construct the CareOps Core FastAPI application."""
    app = FastAPI(
        title="CareOps Core API",
        version="0.1.0",
        description="Deterministic Hospital Infrastructure SRE Control Plane (Milestone 1).",
        lifespan=lifespan,
    )
    app.include_router(telemetry_router)

    @app.get("/api/v1/health/live", tags=["health"])
    async def health_live(
        settings: Annotated[Settings, Depends(get_settings)],
    ) -> dict[str, object]:
        return {
            "status": "live",
            "service": "careops-core",
            "env": settings.CAREOPS_ENV,
            "ai_mode": settings.AI_MODE,
            "voice_enabled": settings.VOICE_ENABLED,
            "data_origin": DataOrigin.SYNTHETIC_TWIN,
        }

    @app.get("/api/v1/health/ready", tags=["health"])
    async def health_ready(
        response: Response,
        settings: Annotated[Settings, Depends(get_settings)],
    ) -> dict[str, object]:
        checks: dict[str, str] = {}

        if settings.DATABASE_URL is None:
            checks["database"] = "unconfigured"
        else:
            checks["database"] = await _check_database()

        if not settings.MQTT_HOST:
            checks["mqtt"] = "unconfigured"
        else:
            ok = await _check_tcp(settings.MQTT_HOST, settings.MQTT_PORT)
            checks["mqtt"] = "ok" if ok else "unreachable"

        ready = all(state == "ok" for state in checks.values())
        if not ready:
            response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE

        return {
            "status": "ready" if ready else "not_ready",
            "service": "careops-core",
            "checks": checks,
            "data_origin": DataOrigin.SYNTHETIC_TWIN,
        }

    return app


app = create_app()
