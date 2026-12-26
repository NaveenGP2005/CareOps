"""Dev-only simulator fault-injection proxy endpoints (keeps simulator isolated on iot net)."""

from typing import Any

import httpx
from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field

from apps.core.config import get_settings

router = APIRouter(prefix="/api/v1/dev", tags=["dev-simulator"])


class DevFaultInjectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    profile: str = Field(min_length=1, max_length=64)
    asset_id: str = Field(default="CHW-PUMP-01", min_length=1, max_length=64)
    advance_ticks: int = Field(default=0, ge=0, le=200)
    drift_bias_c: float = Field(default=35.0, ge=-100.0, le=100.0)


def _require_dev_sim_url() -> str:
    settings = get_settings()
    if settings.CAREOPS_ENV not in ("local", "dev", "test"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Dev fault-injection proxy is disabled outside local/dev/test.",
        )
    if not settings.SIMULATOR_BASE_URL:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="SIMULATOR_BASE_URL is not configured.",
        )
    return settings.SIMULATOR_BASE_URL.rstrip("/")


@router.get("/simulator/state")
async def get_simulator_state() -> dict[str, Any]:
    base = _require_dev_sim_url()
    async with httpx.AsyncClient(timeout=5.0) as client:
        resp = await client.get(f"{base}/state")
    if resp.status_code >= 400:
        raise HTTPException(status_code=resp.status_code, detail=resp.text)
    return resp.json()


@router.post("/faults/inject")
async def inject_fault(req: DevFaultInjectRequest) -> dict[str, Any]:
    base = _require_dev_sim_url()
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.post(f"{base}/faults/inject", json=req.model_dump())
    if resp.status_code >= 400:
        raise HTTPException(status_code=resp.status_code, detail=resp.text)
    return resp.json()


@router.post("/faults/reset")
async def reset_faults() -> dict[str, Any]:
    base = _require_dev_sim_url()
    async with httpx.AsyncClient(timeout=5.0) as client:
        resp = await client.post(f"{base}/faults/reset")
    if resp.status_code >= 400:
        raise HTTPException(status_code=resp.status_code, detail=resp.text)
    return resp.json()

