"""Regression tests proving `AI_MODE=CLOUD_WITH_FALLBACK` never stalls in `DETECTED`."""

import json
import os
from datetime import UTC, datetime
from urllib.parse import urlparse, urlunparse
from uuid import uuid4

import httpx
import pytest
from dotenv import dotenv_values
from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine

from apps.core.anomaly.correlator import advance_incident_pipeline
from apps.core.config import Settings
from apps.core.db.audit import verify_audit_chain
from apps.core.db.models import (
    Approval,
    Asset,
    Incident,
    IncidentEvidence,
    InspectionReportRow,
    MaintenanceAssignmentRow,
    RobotTaskRow,
)
from careops_schemas import (
    AIInvestigationReport,
    DataOrigin,
    IncidentState,
    InvestigationMode,
    InvestigationPassType,
    RecommendedNextStep,
    RemediationActionType,
)


def _resolve_url(env_key: str) -> str:
    env = dotenv_values(".env")
    raw = os.environ.get(env_key) or env.get(env_key)
    if not raw:
        pytest.fail(f"{env_key} must be configured")
    parsed = urlparse(raw)
    if parsed.hostname == "careops-db":
        port = os.environ.get("POSTGRES_HOST_PORT") or env.get("POSTGRES_HOST_PORT") or "5433"
        userinfo = f"{parsed.username}:{parsed.password}@" if parsed.username else ""
        return urlunparse(parsed._replace(netloc=f"{userinfo}127.0.0.1:{port}"))
    return raw


@pytest.fixture
async def rw_engine() -> AsyncEngine:
    engine = create_async_engine(_resolve_url("DATABASE_URL"), pool_pre_ping=True)
    async with engine.connect() as conn:
        ver_num = (await conn.execute(text("SHOW server_version_num"))).scalar_one()
        assert str(ver_num).startswith("17"), (
            f"Expected PostgreSQL 17, got server_version_num={ver_num}"
        )
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest.fixture
async def ro_engine() -> AsyncEngine:
    engine = create_async_engine(_resolve_url("DATABASE_RO_URL"), pool_pre_ping=True)
    try:
        yield engine
    finally:
        await engine.dispose()


async def _create_detected_incident(
    session: AsyncSession,
    *,
    asset_code: str = "PANEL-MDB-01",
) -> tuple[Incident, str]:
    asset = await session.scalar(select(Asset).where(Asset.asset_code == asset_code))
    assert asset is not None

    old_ids = (
        await session.scalars(select(Incident.id).where(Incident.asset_id == asset.id))
    ).all()
    if old_ids:
        await session.execute(
            delete(InspectionReportRow).where(InspectionReportRow.incident_id.in_(old_ids))
        )
        await session.execute(delete(RobotTaskRow).where(RobotTaskRow.incident_id.in_(old_ids)))
        await session.execute(
            delete(MaintenanceAssignmentRow).where(
                MaintenanceAssignmentRow.incident_id.in_(old_ids)
            )
        )
        await session.execute(delete(Approval).where(Approval.incident_id.in_(old_ids)))
        await session.execute(
            delete(IncidentEvidence).where(IncidentEvidence.incident_id.in_(old_ids))
        )
        await session.execute(delete(Incident).where(Incident.id.in_(old_ids)))

    now = datetime.now(UTC)
    inc = Incident(
        id=uuid4(),
        incident_number=f"INC-PAR-{uuid4().hex[:6].upper()}",
        asset_id=asset.id,
        severity="SEV-2",
        state=IncidentState.DETECTED.value,
        version=1,
        opened_at=now,
    )
    session.add(inc)
    await session.flush()

    ev = IncidentEvidence(
        id=uuid4(),
        incident_id=inc.id,
        evidence_type="ALERT_EVENT",
        data_origin=DataOrigin.SYNTHETIC_TWIN.value,
        source_ref_id=f"alert-{uuid4().hex[:8]}",
        payload_jsonb={"rule_id": "MDB_TEMP_WARN", "value": 68.0},
        captured_at=now,
    )
    session.add(ev)
    await session.flush()
    return inc, str(ev.id)


async def test_cloud_with_fallback_valid_llm_advances_past_detected(
    rw_engine: AsyncEngine,
    ro_engine: AsyncEngine,
) -> None:
    async with AsyncSession(rw_engine, expire_on_commit=False) as rw:
        inc, ev_id = await _create_detected_incident(rw, asset_code="PANEL-MDB-01")
        await rw.commit()

    valid_report = AIInvestigationReport(
        incident_id=inc.id,
        pass_type=InvestigationPassType.INITIAL,
        investigation_mode=InvestigationMode.LLM_LANGGRAPH,
        hypotheses=[
            {
                "cause": "Main distribution board thermal loading anomaly",
                "confidence": 0.89,
                "supporting_evidence_ids": [ev_id],
                "reasoning": "Alert evidence confirms elevated MDB panel condition.",
            }
        ],
        uncertainty_statement="Physical thermal check recommended prior to breaker work.",
        recommended_next_step=RecommendedNextStep.REQUEST_HUMAN_APPROVAL,
        proposed_remediation={
            "action_type": RemediationActionType.MANUAL_PLANT_INSPECTION.value,
            "steps": ["Perform non-contact IR inspection of busbars and tighten lugs."],
            "spare_parts_skus": [],
        },
        briefing_summary="Valid mocked Gemini investigation requesting human approval.",
    ).model_dump(mode="json")

    def _gemini_ok(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {"content": {"parts": [{"text": json.dumps(valid_report)}]}}
                ]
            },
        )

    cfg = Settings(
        _env_file=None,
        AI_MODE="CLOUD_WITH_FALLBACK",
        GEMINI_API_KEY="mock-key",
    )
    async with (
        AsyncSession(rw_engine, expire_on_commit=False) as rw,
        AsyncSession(ro_engine, expire_on_commit=False) as ro,
    ):
        inc_row = await rw.get(Incident, inc.id)
        assert inc_row is not None
        out = await advance_incident_pipeline(
            rw,
            incident=inc_row,
            asset_code="PANEL-MDB-01",
            rule_ids=["MDB_TEMP_WARN"],
            summary_hint="Panel temperature warning",
            settings=cfg,
            transport=httpx.MockTransport(_gemini_ok),
            ro_session=ro,
        )
        await rw.commit()

    assert out.state == IncidentState.AWAITING_APPROVAL.value
    assert out.ai_summary_jsonb is not None
    assert out.ai_summary_jsonb.get("investigation_mode") == InvestigationMode.LLM_LANGGRAPH.value

    async with AsyncSession(rw_engine) as rw:
        apv = await rw.scalar(select(Approval).where(Approval.incident_id == inc.id))
        assert apv is not None and apv.proposed_action_jsonb is not None
        ok, err = await verify_audit_chain(rw)
        assert ok is True, err


@pytest.mark.parametrize("status_code", [503, 404])
async def test_cloud_with_fallback_http_error_advances_via_deterministic_fallback(
    rw_engine: AsyncEngine,
    ro_engine: AsyncEngine,
    status_code: int,
) -> None:
    async with AsyncSession(rw_engine, expire_on_commit=False) as rw:
        inc, _ev_id = await _create_detected_incident(rw, asset_code="PANEL-MDB-01")
        await rw.commit()

    def _gemini_err(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(status_code, json={"error": f"simulated {status_code}"})

    cfg = Settings(
        _env_file=None,
        AI_MODE="CLOUD_WITH_FALLBACK",
        GEMINI_API_KEY="mock-key",
    )
    async with (
        AsyncSession(rw_engine, expire_on_commit=False) as rw,
        AsyncSession(ro_engine, expire_on_commit=False) as ro,
    ):
        inc_row = await rw.get(Incident, inc.id)
        assert inc_row is not None
        out = await advance_incident_pipeline(
            rw,
            incident=inc_row,
            asset_code="PANEL-MDB-01",
            rule_ids=["MDB_TEMP_WARN"],
            summary_hint="Panel temperature warning",
            settings=cfg,
            transport=httpx.MockTransport(_gemini_err),
            ro_session=ro,
        )
        await rw.commit()

    assert out.state != IncidentState.DETECTED.value
    assert out.state in (
        IncidentState.AWAITING_APPROVAL.value,
        IncidentState.INSPECTING.value,
    )
    assert out.ai_summary_jsonb is not None
    assert (
        out.ai_summary_jsonb.get("investigation_mode")
        == InvestigationMode.DETERMINISTIC_FALLBACK.value
    )
