"""Control-layer persistence for validated `AIInvestigationReport` outputs."""

from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.ai_investigator.graph import run_investigation
from apps.core.config import Settings
from apps.core.db.audit import append_audit_event
from apps.core.db.models import Incident, IncidentEvidence
from apps.core.incidents.errors import ResourceNotFoundError
from careops_schemas import AIInvestigationReport, DataOrigin, InvestigationPassType


async def investigate_and_persist(
    rw_session: AsyncSession,
    *,
    incident_id: UUID,
    pass_type: InvestigationPassType,
    settings: Settings,
    force_deterministic: bool = False,
    transport: httpx.AsyncBaseTransport | None = None,
    ro_session: AsyncSession | None = None,
) -> tuple[AIInvestigationReport, dict[str, Any]]:
    """Run read-only 4-node investigation, then persist report strictly via Control Layer."""
    report, meta = await run_investigation(
        incident_id=incident_id,
        pass_type=pass_type,
        settings=settings,
        force_deterministic=force_deterministic,
        transport=transport,
        ro_session=ro_session,
    )

    incident = await rw_session.get(Incident, incident_id, with_for_update=True)
    if incident is None:
        raise ResourceNotFoundError(f"Incident {incident_id} not found.")

    report_json = report.model_dump(mode="json")
    now = datetime.now(UTC)

    summary = dict(incident.ai_summary_jsonb or {})
    summary["ai_report"] = report_json
    summary["investigation_mode"] = report.investigation_mode.value
    summary["recommended_next_step"] = report.recommended_next_step.value
    summary["briefing_summary"] = report.briefing_summary
    summary["action_type"] = report.proposed_remediation.action_type.value
    summary["spare_parts_skus"] = list(report.proposed_remediation.spare_parts_skus)
    summary["steps"] = list(report.proposed_remediation.steps)
    incident.ai_summary_jsonb = summary

    ev = IncidentEvidence(
        id=uuid4(),
        incident_id=incident.id,
        evidence_type="AI_REPORT",
        data_origin=DataOrigin.SYNTHETIC_TWIN.value,
        source_ref_id=f"{report.investigation_mode.value}:{pass_type.value}",
        payload_jsonb={
            "pass_type": pass_type.value,
            "investigation_mode": report.investigation_mode.value,
            "recommended_next_step": report.recommended_next_step.value,
            "briefing_summary": report.briefing_summary,
            "meta": meta,
        },
        captured_at=now,
    )
    rw_session.add(ev)
    await rw_session.flush()

    await append_audit_event(
        rw_session,
        actor_type="SYSTEM",
        actor_id="control_layer_ai_persist",
        entity_type="incident",
        entity_id=str(incident.id),
        action="AI_INVESTIGATION_COMPLETED",
        details_jsonb={
            "incident_number": incident.incident_number,
            "pass_type": pass_type.value,
            "investigation_mode": report.investigation_mode.value,
            "recommended_next_step": report.recommended_next_step.value,
            "db_role": meta["db_role"],
            "provider_used": meta["provider_used"],
            "retries_used": meta["retries_used"],
            "prompt_tokens_est": meta["prompt_tokens_est"],
            "evidence_id": str(ev.id),
        },
    )
    await rw_session.commit()
    return report, meta

