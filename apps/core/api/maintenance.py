"""Maintenance work order completion endpoint triggering the Recovery Verification Gate."""

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from apps.core.config import get_settings
from apps.core.db.session import get_rw_session
from apps.core.incidents.maintenance import complete_work_order_service

router = APIRouter(prefix="/api/v1/maintenance", tags=["maintenance"])


class CompleteWorkOrderRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    human_signoff_by: str = Field(min_length=1, max_length=128)
    notes: str | None = Field(default=None, max_length=1000)


@router.post("/{work_order_code}/complete")
async def complete_work_order(
    work_order_code: str,
    req: CompleteWorkOrderRequest,
) -> dict[str, Any]:
    settings = get_settings()
    async with get_rw_session() as session:
        return await complete_work_order_service(
            session,
            work_order_code=work_order_code,
            human_signoff_by=req.human_signoff_by,
            notes=req.notes,
            decided_via="DASHBOARD",
            settings=settings,
        )
