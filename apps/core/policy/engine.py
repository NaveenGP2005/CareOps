"""Deterministic zero-AI policy engine, token minting, atomic RBAC redemption & inventory."""

import hashlib
import json
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.config import Settings
from apps.core.db.audit import append_audit_event
from apps.core.db.models import (
    Approval,
    Asset,
    Incident,
    InventoryItem,
    MaintenanceAssignmentRow,
    OutboxEvent,
    User,
    Zone,
)
from apps.core.incidents.errors import (
    ApprovalError,
    InventoryInsufficientError,
    ResourceNotFoundError,
)
from apps.core.incidents.state_machine import transition_incident
from careops_schemas import (
    ApprovalDecision,
    IncidentState,
    InvestigationMode,
    MaintenanceStatus,
    RecommendedNextStep,
    RemediationActionType,
    Severity,
)

ROLE_LEVEL: dict[str, int] = {
    "TECHNICIAN": 1,
    "DUTY_ENGINEER": 2,
    "ADMIN": 3,
}


def hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def hash_action(payload: dict[str, Any]) -> str:
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def build_deterministic_triage(
    *,
    asset_code: str,
    severity: Severity | str,
    rule_ids: list[str],
    summary_hint: str | None = None,
) -> dict[str, Any]:
    """Produce deterministic rule-tree triage payload used when `AI_MODE=OFF`."""
    sev = severity if isinstance(severity, Severity) else Severity(severity)
    rules_upper = " ".join(rule_ids).upper()

    if asset_code.startswith("CHW-PUMP") and (
        "ISO" in rules_upper or "VIB" in rules_upper or "THERMAL" in rules_upper
    ):
        action_type = RemediationActionType.SWITCH_TO_STANDBY_AND_REPLACE_BEARING.value
        skus = ["BRG-SKF-6208-2RS"]
        steps = [
            "Switch chilled-water cooling load to standby pump CHW-PUMP-02.",
            f"Isolate and apply LOTO on {asset_code}.",
            "Replace drive-end bearing (SKF 6208-2RS) and verify coupling alignment.",
            "Restart and verify 60s clean telemetry (< 2.00 mm/s, < 60.0°C).",
        ]
        briefing = (
            summary_hint
            or f"Deterministic rule-tree detected bearing/vibration degradation on {asset_code}. "
            "Recommend standby changeover and bearing replacement with human sign-off."
        )
    elif "LEAK" in rules_upper:
        action_type = RemediationActionType.ISOLATE_WATER_LEAK.value
        skus = []
        steps = [
            f"Dispatch technician to isolate nearest header/booster valve at {asset_code}.",
            "Contain floor water ingress and verify electrical bay dryness.",
            "Inspect mechanical seal/gasket and confirm nominal pressure.",
        ]
        briefing = summary_hint or f"Water leak alert triggered on {asset_code}."
    elif "FILTER_DP" in rules_upper or "COOLING_VALVE" in rules_upper:
        action_type = RemediationActionType.CLEAN_FILTER_AND_CHECK_VALVE.value
        skus = []
        steps = [
            f"Inspect pre-filter/HEPA differential pressure bank on {asset_code}.",
            "Clean or replace clogged filter media and check chilled-water control valve.",
        ]
        briefing = summary_hint or f"HVAC filter/valve degradation detected on {asset_code}."
    else:
        action_type = RemediationActionType.MANUAL_PLANT_INSPECTION.value
        skus = []
        steps = [
            f"Perform local non-clinical plant inspection of {asset_code}.",
            "Verify readings with handheld instruments and log corrective work.",
        ]
        briefing = summary_hint or f"Deterministic anomaly rule triggered on {asset_code}."

    required_role = "DUTY_ENGINEER" if sev in (Severity.SEV_1, Severity.SEV_2) else "TECHNICIAN"
    return {
        "investigation_mode": InvestigationMode.DETERMINISTIC_FALLBACK.value,
        "recommended_next_step": RecommendedNextStep.REQUEST_HUMAN_APPROVAL.value,
        "action_type": action_type,
        "spare_parts_skus": skus,
        "required_role": required_role,
        "steps": steps,
        "briefing_summary": briefing[:600],
        "rule_ids": sorted(set(rule_ids)),
    }


async def mint_approval_token(
    session: AsyncSession,
    *,
    incident: Incident,
    triage: dict[str, Any],
    settings: Settings,
) -> tuple[Approval, str]:
    """Mint single-use SHA-256 hashed approval token; store raw token in outbox_events only."""
    # 18 random bytes -> 24 URL-safe chars (144-bit entropy) so `apv:A:<token>` is 30 bytes (<=64).
    raw_token = secrets.token_urlsafe(18)
    token_hash = hash_token(raw_token)
    action_hash = hash_action(
        {
            "incident_id": str(incident.id),
            "action_type": triage["action_type"],
            "spare_parts_skus": triage.get("spare_parts_skus", []),
        }
    )
    sev = Severity(incident.severity)
    ttl_sec = (
        settings.APPROVAL_TTL_SEV1_SEC
        if sev == Severity.SEV_1
        else settings.APPROVAL_TTL_SEV2_SEC
    )
    expires_at = datetime.now(UTC) + timedelta(seconds=ttl_sec)
    required_role = triage.get("required_role", "DUTY_ENGINEER")

    approval = Approval(
        id=uuid4(),
        incident_id=incident.id,
        token_hash=token_hash,
        proposed_action_hash=action_hash,
        required_role=required_role,
        status="PENDING",
        expires_at=expires_at,
    )
    session.add(approval)
    await session.flush()

    session.add(
        OutboxEvent(
            id=uuid4(),
            event_type="APPROVAL_REQUESTED",
            payload_jsonb={
                "incident_id": str(incident.id),
                "approval_id": str(approval.id),
                "token": raw_token,
                "required_role": required_role,
                "expires_at": expires_at.isoformat(),
                "action_type": triage["action_type"],
            },
            status="PENDING",
            attempts=0,
        )
    )
    await session.flush()

    await append_audit_event(
        session,
        actor_type="SYSTEM",
        actor_id="policy_engine",
        entity_type="approval",
        entity_id=str(approval.id),
        action="APPROVAL_TOKEN_MINTED",
        details_jsonb={
            "incident_id": str(incident.id),
            "required_role": required_role,
            "expires_at": expires_at.isoformat(),
            "proposed_action_hash": action_hash,
        },
    )
    return approval, raw_token


async def redeem_approval_token(
    session: AsyncSession,
    *,
    raw_token: str,
    decision: ApprovalDecision,
    username: str | None = None,
    telegram_user_id: int | None = None,
    incident_id: UUID | None = None,
    decided_via: str = "DASHBOARD",
    comment: str | None = None,
    assigned_technician: str = "tech_ravi",
) -> dict[str, Any]:
    """Atomically verify RBAC & incident binding, redeem token, create WO, and reserve parts."""
    if telegram_user_id is not None:
        user = await session.scalar(
            select(User).where(User.telegram_user_id == telegram_user_id)
        )
        actor_label = f"tg:{telegram_user_id}"
    elif username is not None:
        user = await session.scalar(select(User).where(User.username == username))
        actor_label = username
    else:
        raise ApprovalError("Either username or telegram_user_id is required.", status_code=403)

    if user is None or not user.is_active:
        await append_audit_event(
            session,
            actor_type="USER",
            actor_id=actor_label,
            entity_type="approval",
            entity_id="unknown",
            action="APPROVAL_UNAUTHORIZED_ACTOR",
            details_jsonb={"decided_via": decided_via},
        )
        await session.commit()
        raise ApprovalError(
            f"Actor '{actor_label}' is unauthorized or inactive.",
            status_code=403,
        )

    thash = hash_token(raw_token)
    existing = await session.scalar(select(Approval).where(Approval.token_hash == thash))
    if existing is None:
        raise ApprovalError("Approval token not found.", status_code=404)

    if incident_id is not None and existing.incident_id != incident_id:
        await append_audit_event(
            session,
            actor_type="USER",
            actor_id=user.username,
            entity_type="approval",
            entity_id=str(existing.id),
            action="APPROVAL_INCIDENT_MISMATCH",
            details_jsonb={
                "token_incident_id": str(existing.incident_id),
                "requested_incident_id": str(incident_id),
                "decided_via": decided_via,
            },
        )
        await session.commit()
        raise ApprovalError(
            "Approval token is not valid for the specified incident.",
            status_code=403,
        )

    req_level = ROLE_LEVEL.get(existing.required_role, 99)
    user_level = ROLE_LEVEL.get(user.role, 0)
    if user_level < req_level:
        await append_audit_event(
            session,
            actor_type="USER",
            actor_id=user.username,
            entity_type="approval",
            entity_id=str(existing.id),
            action="APPROVAL_RBAC_DENIED",
            details_jsonb={
                "incident_id": str(existing.incident_id),
                "user_role": user.role,
                "required_role": existing.required_role,
            },
        )
        await session.commit()
        raise ApprovalError(
            f"Role '{user.role}' cannot decide approval requiring '{existing.required_role}'.",
            status_code=403,
            extra={"user_role": user.role, "required_role": existing.required_role},
        )

    now = datetime.now(UTC)
    new_status = (
        "APPROVED"
        if decision == ApprovalDecision.APPROVE
        else "REJECTED"
        if decision == ApprovalDecision.REJECT
        else "ESCALATED"
    )

    where_clauses = [
        Approval.token_hash == thash,
        Approval.status == "PENDING",
        Approval.expires_at > now,
    ]
    if incident_id is not None:
        where_clauses.append(Approval.incident_id == incident_id)

    redeemed = (
        await session.execute(
            update(Approval)
            .where(*where_clauses)
            .values(
                status=new_status,
                decided_by_user_id=user.id,
                decided_via=decided_via,
                decided_at=now,
                comment=comment,
            )
            .returning(Approval.id)
        )
    ).scalar_one_or_none()

    if redeemed is None:
        # Refresh row state after atomic race loss so concurrent callers see actual status.
        await session.refresh(existing)
        if existing.status != "PENDING":
            await append_audit_event(
                session,
                actor_type="USER",
                actor_id=user.username,
                entity_type="approval",
                entity_id=str(existing.id),
                action="APPROVAL_REPLAY_REJECTED",
                details_jsonb={
                    "incident_id": str(existing.incident_id),
                    "current_status": existing.status,
                    "decided_via": decided_via,
                },
            )
            await session.commit()
            raise ApprovalError(
                f"Approval token has already been redeemed (status={existing.status}).",
                status_code=409,
                extra={"status": existing.status},
            )
        raise ApprovalError(
            "Approval token has expired.",
            status_code=410,
            extra={"expires_at": existing.expires_at.isoformat()},
        )

    incident = await session.get(Incident, existing.incident_id)
    if incident is None:
        raise ResourceNotFoundError(f"Incident {existing.incident_id} not found.")

    await append_audit_event(
        session,
        actor_type="USER",
        actor_id=user.username,
        entity_type="approval",
        entity_id=str(existing.id),
        action=f"APPROVAL_{new_status}",
        details_jsonb={
            "incident_id": str(incident.id),
            "decided_via": decided_via,
            "comment": comment,
        },
    )

    work_order_code: str | None = None
    reserved_skus: list[str] = []

    if decision == ApprovalDecision.APPROVE:
        incident = await transition_incident(
            session,
            incident_id=incident.id,
            expected_version=incident.version,
            to_state=IncidentState.APPROVED,
            actor_type="USER",
            actor_id=user.username,
            details={"approval_id": str(existing.id), "via": decided_via},
            extra_updates={"acknowledged_at": now},
        )
        incident = await transition_incident(
            session,
            incident_id=incident.id,
            expected_version=incident.version,
            to_state=IncidentState.MAINTENANCE_IN_PROGRESS,
            actor_type="SYSTEM",
            actor_id="policy_engine",
            details={"approval_id": str(existing.id)},
        )

        asset = await session.get(Asset, incident.asset_id)
        zone = await session.get(Zone, asset.zone_id) if asset else None
        triage = incident.ai_summary_jsonb or {}
        skus: list[str] = list(triage.get("spare_parts_skus") or [])
        action_type = triage.get(
            "action_type", RemediationActionType.MANUAL_PLANT_INSPECTION.value
        )

        if zone is not None:
            for sku in skus:
                res = (
                    await session.execute(
                        update(InventoryItem)
                        .where(
                            InventoryItem.hospital_id == zone.hospital_id,
                            InventoryItem.sku == sku,
                            InventoryItem.qty_available >= 1,
                        )
                        .values(
                            qty_available=InventoryItem.qty_available - 1,
                            qty_reserved=InventoryItem.qty_reserved + 1,
                        )
                        .returning(InventoryItem.sku)
                    )
                ).scalar_one_or_none()
                if res is None:
                    raise InventoryInsufficientError(
                        f"Spare part '{sku}' is out of stock or unavailable.",
                        extra={"sku": sku},
                    )
                reserved_skus.append(sku)

        work_order_code = f"WO-{now.year}-{uuid4().hex[:6].upper()}"
        wo = MaintenanceAssignmentRow(
            id=uuid4(),
            work_order_code=work_order_code,
            asset_id=incident.asset_id,
            incident_id=incident.id,
            approval_id=existing.id,
            assigned_technician=assigned_technician,
            action_type=action_type,
            status=MaintenanceStatus.IN_PROGRESS.value,
            notes=(
                f"Authorized via {decided_via} by {user.username}. "
                f"Reserved parts: {', '.join(reserved_skus) or 'None'}."
            ),
            started_at=now,
        )
        session.add(wo)
        await session.flush()

        # Save reserved SKUs on summary for postmortem consumption tracking.
        updated_summary = dict(incident.ai_summary_jsonb or {})
        updated_summary["reserved_skus"] = reserved_skus
        incident.ai_summary_jsonb = updated_summary

        await append_audit_event(
            session,
            actor_type="SYSTEM",
            actor_id="policy_engine",
            entity_type="maintenance_assignment",
            entity_id=work_order_code,
            action="WORK_ORDER_CREATED",
            details_jsonb={
                "incident_id": str(incident.id),
                "approval_id": str(existing.id),
                "reserved_skus": reserved_skus,
                "assigned_technician": assigned_technician,
            },
        )
    elif decision == ApprovalDecision.REJECT:
        incident = await transition_incident(
            session,
            incident_id=incident.id,
            expected_version=incident.version,
            to_state=IncidentState.REJECTED,
            actor_type="USER",
            actor_id=user.username,
            details={"approval_id": str(existing.id), "comment": comment},
            extra_updates={"closed_at": now},
        )
    elif decision == ApprovalDecision.ESCALATE:
        incident = await transition_incident(
            session,
            incident_id=incident.id,
            expected_version=incident.version,
            to_state=IncidentState.ESCALATED,
            actor_type="USER",
            actor_id=user.username,
            details={"approval_id": str(existing.id), "comment": comment},
        )

    await session.commit()
    return {
        "approval_id": str(existing.id),
        "approval_status": new_status,
        "incident_id": str(incident.id),
        "incident_state": incident.state,
        "incident_version": incident.version,
        "work_order_code": work_order_code,
        "reserved_skus": reserved_skus,
        "decided_by": user.username,
        "decided_via": decided_via,
    }
