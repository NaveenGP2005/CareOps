"""Integration tests verifying frozen canonical `proposed_action_jsonb` & SHA-256 tamper check."""

import os
from datetime import UTC, datetime
from urllib.parse import urlparse, urlunparse
from uuid import uuid4

import pytest
from dotenv import dotenv_values
from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine

from apps.core.config import Settings
from apps.core.db.audit import verify_audit_chain
from apps.core.db.models import (
    Approval,
    Asset,
    AuditEvent,
    Incident,
    IncidentEvidence,
    InspectionReportRow,
    InventoryItem,
    MaintenanceAssignmentRow,
    RobotTaskRow,
)
from apps.core.incidents.errors import ApprovalError
from apps.core.policy.engine import (
    build_deterministic_triage,
    canonical_action_package,
    hash_action,
    mint_approval_token,
    redeem_approval_token,
)
from careops_schemas import ApprovalDecision, IncidentState, RemediationActionType


def _resolve_db_url() -> str:
    env = dotenv_values(".env")
    raw = os.environ.get("DATABASE_URL") or env.get("DATABASE_URL")
    if not raw:
        pytest.fail("DATABASE_URL must be configured")
    parsed = urlparse(raw)
    if parsed.hostname == "careops-db":
        port = os.environ.get("POSTGRES_HOST_PORT") or env.get("POSTGRES_HOST_PORT") or "5433"
        userinfo = f"{parsed.username}:{parsed.password}@" if parsed.username else ""
        return urlunparse(parsed._replace(netloc=f"{userinfo}127.0.0.1:{port}"))
    return raw


@pytest.fixture
async def db_engine() -> AsyncEngine:
    engine = create_async_engine(_resolve_db_url(), pool_pre_ping=True)
    async with engine.connect() as conn:
        ver_num = (await conn.execute(text("SHOW server_version_num"))).scalar_one()
        assert str(ver_num).startswith("17"), (
            f"Expected Docker PostgreSQL 17, got server_version_num={ver_num}"
        )
    try:
        yield engine
    finally:
        await engine.dispose()


async def _prepare_incident_with_approval(
    db_engine: AsyncEngine, asset_code: str = "CHW-PUMP-02"
) -> tuple[Incident, Approval, str]:
    async with AsyncSession(db_engine, expire_on_commit=False) as session:
        asset = await session.scalar(select(Asset).where(Asset.asset_code == asset_code))
        assert asset is not None
        old_ids = (
            await session.scalars(select(Incident.id).where(Incident.asset_id == asset.id))
        ).all()
        if old_ids:
            await session.execute(
                delete(InspectionReportRow).where(InspectionReportRow.incident_id.in_(old_ids))
            )
            await session.execute(
                delete(RobotTaskRow).where(RobotTaskRow.incident_id.in_(old_ids))
            )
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
        await session.flush()

        inc = Incident(
            id=uuid4(),
            incident_number=f"INC-HASH-{uuid4().hex[:6].upper()}",
            asset_id=asset.id,
            severity="SEV-2",
            state=IncidentState.AWAITING_APPROVAL.value,
            version=3,
            opened_at=datetime.now(UTC),
        )
        triage = build_deterministic_triage(
            asset_code=asset_code,
            severity="SEV-2",
            rule_ids=["ISO_20816_3_ZONE_C"],
        )
        inc.ai_summary_jsonb = triage
        session.add(inc)
        await session.flush()

        apv, raw_token = await mint_approval_token(
            session,
            incident=inc,
            triage=triage,
            settings=Settings(_env_file=None, APPROVAL_TTL_SEV2_SEC=1800),
        )
        await session.commit()
        return inc, apv, raw_token


@pytest.mark.parametrize("tamper_field", ["remediation_steps", "spare_parts", "action_type"])
async def test_tampered_proposed_action_jsonb_rejected_with_409_and_audited(
    db_engine: AsyncEngine,
    tamper_field: str,
) -> None:
    inc, apv, raw_token = await _prepare_incident_with_approval(db_engine)
    assert apv.proposed_action_jsonb is not None
    expected_pkg = canonical_action_package(
        incident_id=inc.id,
        asset_code="CHW-PUMP-02",
        action_type=apv.proposed_action_jsonb["action_type"],
        remediation_steps=apv.proposed_action_jsonb["remediation_steps"],
        spare_parts=apv.proposed_action_jsonb["spare_parts"],
    )
    assert apv.proposed_action_hash == hash_action(expected_pkg)

    async with AsyncSession(db_engine, expire_on_commit=False) as session:
        row = await session.get(Approval, apv.id)
        assert row is not None and row.proposed_action_jsonb is not None
        tampered = dict(row.proposed_action_jsonb)
        if tamper_field == "remediation_steps":
            tampered["remediation_steps"] = [*tampered["remediation_steps"], "Skip LOTO"]
        elif tamper_field == "spare_parts":
            tampered["spare_parts"] = [{"sku": "BRG-SKF-6208-2RS", "qty": 3}]
        else:
            tampered["action_type"] = RemediationActionType.ISOLATE_WATER_LEAK.value
        row.proposed_action_jsonb = tampered
        await session.commit()

    async with AsyncSession(db_engine, expire_on_commit=False) as session:
        with pytest.raises(ApprovalError) as exc_info:
            await redeem_approval_token(
                session,
                raw_token=raw_token,
                decision=ApprovalDecision.APPROVE,
                username="eng_anita",
                incident_id=inc.id,
            )
        assert exc_info.value.status_code == 409

    async with AsyncSession(db_engine, expire_on_commit=False) as session:
        refreshed_inc = await session.get(Incident, inc.id)
        assert refreshed_inc is not None
        assert refreshed_inc.state == IncidentState.AWAITING_APPROVAL.value
        audit_row = await session.scalar(
            select(AuditEvent)
            .where(
                AuditEvent.entity_id == str(apv.id),
                AuditEvent.action == "APPROVAL_ACTION_HASH_MISMATCH",
            )
            .limit(1)
        )
        assert audit_row is not None
        ok, err = await verify_audit_chain(session)
        assert ok is True, err


async def test_redemption_executes_frozen_snapshot_ignoring_mutated_ai_summary(
    db_engine: AsyncEngine,
) -> None:
    inc, apv, raw_token = await _prepare_incident_with_approval(db_engine)
    assert apv.proposed_action_jsonb is not None
    frozen_action = apv.proposed_action_jsonb["action_type"]

    async with AsyncSession(db_engine, expire_on_commit=False) as session:
        await session.execute(
            InventoryItem.__table__.update()
            .where(InventoryItem.sku == "BRG-SKF-6208-2RS")
            .values(qty_available=4, qty_reserved=0)
        )
        inc_row = await session.get(Incident, inc.id)
        assert inc_row is not None
        mutated = dict(inc_row.ai_summary_jsonb or {})
        mutated["action_type"] = RemediationActionType.ISOLATE_WATER_LEAK.value
        mutated["spare_parts_skus"] = []
        inc_row.ai_summary_jsonb = mutated
        await session.commit()

    async with AsyncSession(db_engine, expire_on_commit=False) as session:
        out = await redeem_approval_token(
            session,
            raw_token=raw_token,
            decision=ApprovalDecision.APPROVE,
            username="eng_anita",
            incident_id=inc.id,
        )
        assert out["approval_status"] == "APPROVED"
        assert "BRG-SKF-6208-2RS" in out["reserved_skus"]
        wo = await session.scalar(
            select(MaintenanceAssignmentRow).where(
                MaintenanceAssignmentRow.work_order_code == out["work_order_code"]
            )
        )
        assert wo is not None
        assert wo.action_type == frozen_action

    # Restore baseline inventory
    async with AsyncSession(db_engine, expire_on_commit=False) as session:
        await session.execute(
            InventoryItem.__table__.update()
            .where(InventoryItem.sku == "BRG-SKF-6208-2RS")
            .values(qty_available=4, qty_reserved=0)
        )
        await session.commit()

