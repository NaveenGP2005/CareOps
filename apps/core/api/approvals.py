"""Atomic RBAC approval redemption endpoint (`POST /api/v1/approvals/{token}/decide`)."""

from typing import Any
from uuid import UUID

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from apps.core.db.session import get_rw_session
from apps.core.policy.engine import redeem_approval_token
from careops_schemas import ApprovalDecision, DataOrigin

router = APIRouter(prefix="/api/v1/approvals", tags=["approvals"])


class ApprovalDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: ApprovalDecision
    username: str = Field(min_length=1, max_length=64)
    incident_id: UUID | None = None
    decided_via: str = Field(default="DASHBOARD", min_length=1, max_length=32)
    comment: str | None = Field(default=None, max_length=500)
    assigned_technician: str = Field(default="tech_ravi", min_length=1, max_length=64)


@router.post("/{token}/decide")
async def decide_approval(token: str, req: ApprovalDecisionRequest) -> dict[str, Any]:
    async with get_rw_session() as session:
        result = await redeem_approval_token(
            session,
            raw_token=token,
            decision=req.decision,
            username=req.username,
            incident_id=req.incident_id,
            decided_via=req.decided_via,
            comment=req.comment,
            assigned_technician=req.assigned_technician,
        )
    return {
        "data_origin": DataOrigin.SYNTHETIC_TWIN.value,
        **result,
    }

