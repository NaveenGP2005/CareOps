"""Minimal FastAPI entrypoint for CareOps Core (Phase 0 health probes only)."""

import asyncio
from typing import Annotated
from urllib.parse import urlparse

from fastapi import Depends, FastAPI, Response, status

from apps.core.config import Settings, get_settings
from careops_schemas import DataOrigin


def _parse_db_host_port(database_url: str) -> tuple[str, int] | None:
    parsed = urlparse(database_url)
    if not parsed.hostname:
        return None
    return parsed.hostname, parsed.port or 5432


async def _check_tcp(host: str, port: int, timeout_sec: float = 1.5) -> bool:
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout=timeout_sec)
        writer.close()
        await writer.wait_closed()
        return True
    except OSError:
        return False


def create_app() -> FastAPI:
    """Construct the CareOps Core FastAPI application."""
    app = FastAPI(
        title="CareOps Core API",
        version="0.1.0",
        description="Deterministic Hospital Infrastructure SRE Control Plane (Phase 0).",
    )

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
            target = _parse_db_host_port(settings.DATABASE_URL.get_secret_value())
            if target is None:
                checks["database"] = "invalid_config"
            else:
                checks["database"] = "ok" if await _check_tcp(*target) else "unreachable"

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

