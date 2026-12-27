"""CareOps Core FastAPI application (Milestone 2 — Zero-AI Deterministic SRE Control Plane)."""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI, Response, status
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text

from apps.core.api.approvals import router as approvals_router
from apps.core.api.artifacts import router as artifacts_router
from apps.core.api.assets import router as assets_router
from apps.core.api.dev_faults import router as dev_faults_router
from apps.core.api.errors import register_error_handlers
from apps.core.api.incidents import router as incidents_router
from apps.core.api.maintenance import router as maintenance_router
from apps.core.api.robots import router as robots_router
from apps.core.api.telegram import router as telegram_router
from apps.core.api.telemetry import router as telemetry_router
from apps.core.api.ws import router as ws_router
from apps.core.config import Settings, get_settings
from apps.core.db.session import dispose_engines, get_rw_engine, get_rw_session
from apps.core.observability import (
    configure_observability,
    render_metrics_from_db,
    trace_context_middleware,
)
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
    settings = get_settings()
    configure_observability()
    # Prevent httpx from logging full Telegram Bot API URLs containing TELEGRAM_BOT_TOKEN.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    app = FastAPI(
        title="CareOps Core API",
        version="1.0.0",
        description="Deterministic Hospital Infrastructure SRE Control Plane (M6 Release).",
        lifespan=lifespan,
    )

    app.middleware("http")(trace_context_middleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    register_error_handlers(app)

    app.include_router(telemetry_router)
    app.include_router(assets_router)
    app.include_router(incidents_router)
    app.include_router(approvals_router)
    app.include_router(maintenance_router)
    app.include_router(robots_router)
    app.include_router(artifacts_router)
    app.include_router(telegram_router)
    app.include_router(dev_faults_router)
    app.include_router(ws_router)

    @app.get("/api/v1/health/live", tags=["health"])
    async def health_live(
        cfg: Annotated[Settings, Depends(get_settings)],
    ) -> dict[str, object]:
        return {
            "status": "live",
            "service": "careops-core",
            "env": cfg.CAREOPS_ENV,
            "ai_mode": cfg.AI_MODE,
            "voice_enabled": cfg.VOICE_ENABLED,
            "data_origin": DataOrigin.SYNTHETIC_TWIN,
        }

    @app.get("/api/v1/health/ready", tags=["health"])
    async def health_ready(
        response: Response,
        cfg: Annotated[Settings, Depends(get_settings)],
    ) -> dict[str, object]:
        checks: dict[str, str] = {}

        if cfg.DATABASE_URL is None:
            checks["database"] = "unconfigured"
        else:
            checks["database"] = await _check_database()

        if not cfg.MQTT_HOST:
            checks["mqtt"] = "unconfigured"
        else:
            ok = await _check_tcp(cfg.MQTT_HOST, cfg.MQTT_PORT)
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

    @app.get("/metrics", tags=["observability"])
    async def prometheus_metrics() -> Response:
        async with get_rw_session() as session:
            body, content_type = await render_metrics_from_db(session)
        return Response(content=body, media_type=content_type)

    return app


app = create_app()
