"""Node 1: Deterministic read-only context assembler using `careops_ai_ro` exclusively."""

import json
import math
from statistics import fmean
from typing import Any
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.ai_investigator.retriever import retrieve_sop_chunks
from apps.core.ai_investigator.schemas import ContextBundle, TelemetryStat
from apps.core.db.models import (
    Asset,
    Incident,
    IncidentEvidence,
    InspectionReportRow,
    InventoryItem,
    MaintenanceAssignmentRow,
    Sensor,
    SensorReadingRow,
    Zone,
)
from apps.core.db.session import get_ro_session
from apps.core.incidents.errors import ResourceNotFoundError
from careops_schemas import InvestigationPassType

MAX_PROMPT_TOKENS = 1200


def estimate_tokens(text_value: str) -> int:
    """Conservative ~4 chars/token estimator enforcing strict < 1,200 token budget."""
    return math.ceil(len(text_value) / 4)


def _format_prompt(bundle: ContextBundle, *, max_evidence: int = 8, max_wos: int = 5) -> str:
    payload: dict[str, Any] = {
        "incident": {
            "id": str(bundle.incident_id),
            "number": bundle.incident_number,
            "pass_type": bundle.pass_type.value,
            "severity": bundle.severity,
            "state": bundle.state,
            "asset_code": bundle.asset_code,
            "zone_code": bundle.zone_code,
            "brick_class": bundle.brick_class,
            "iso_group": bundle.iso_group,
            "nabh_tag": bundle.nabh_tag,
            "standby": bundle.standby_asset_code,
        },
        "telemetry_stats": [
            {
                "id": s.sensor_code,
                "metric": s.metric,
                "unit": s.unit,
                "n": s.count,
                "latest": round(s.latest, 2),
                "min": round(s.min_val, 2),
                "max": round(s.max_val, 2),
                "mean": round(s.mean_val, 2),
                "base": round(s.baseline_mean, 2) if s.baseline_mean is not None else None,
                "state": s.operating_state,
                "q": s.quality_flag,
            }
            for s in bundle.telemetry_stats
        ],
        "evidence": bundle.evidence_items[:max_evidence],
        "recent_work_orders": bundle.recent_work_orders[:max_wos],
        "inventory": bundle.compatible_inventory,
        "rover_inspection": bundle.inspection_report,
        "sops": [
            {"id": c.sop_chunk_id, "h": c.heading, "txt": c.content}
            for c in bundle.sop_chunks
        ],
        "known_evidence_ids": sorted(bundle.known_evidence_ids),
    }
    return json.dumps(payload, separators=(",", ":"), ensure_ascii=True)


async def _load_bundle_with_session(
    session: AsyncSession,
    *,
    incident_id: UUID,
    pass_type: InvestigationPassType,
) -> ContextBundle:
    db_role = str((await session.execute(text("SELECT current_user"))).scalar_one())

    incident = await session.get(Incident, incident_id)
    if incident is None:
        raise ResourceNotFoundError(f"Incident {incident_id} not found.")

    asset = await session.get(Asset, incident.asset_id)
    if asset is None:
        raise ResourceNotFoundError(f"Asset for incident {incident_id} not found.")
    zone = await session.get(Zone, asset.zone_id)
    standby_asset = (
        await session.get(Asset, asset.standby_asset_id)
        if asset.standby_asset_id is not None
        else None
    )

    sensors = (
        await session.scalars(
            select(Sensor)
            .where(Sensor.asset_id == asset.id, Sensor.is_active.is_(True))
            .order_by(Sensor.sensor_code.asc())
        )
    ).all()

    known_ids: set[str] = set()
    telemetry_stats: list[TelemetryStat] = []
    for sensor in sensors:
        if sensor.metric == "operating_state":
            continue
        rows = (
            await session.scalars(
                select(SensorReadingRow)
                .where(SensorReadingRow.sensor_id == sensor.id)
                .order_by(SensorReadingRow.recorded_at.desc())
                .limit(20)
            )
        ).all()
        if not rows:
            continue
        vals = [float(r.value) for r in rows]
        telemetry_stats.append(
            TelemetryStat(
                sensor_code=sensor.sensor_code,
                metric=sensor.metric,
                unit=sensor.unit,
                count=len(vals),
                latest=vals[0],
                min_val=min(vals),
                max_val=max(vals),
                mean_val=fmean(vals),
                baseline_mean=sensor.baseline_mean,
                warn_threshold=sensor.warn_threshold,
                crit_threshold=sensor.crit_threshold,
                operating_state=rows[0].operating_state,
                quality_flag=rows[0].quality_flag,
            )
        )
        known_ids.add(sensor.sensor_code)

    ev_rows = (
        await session.scalars(
            select(IncidentEvidence)
            .where(IncidentEvidence.incident_id == incident.id)
            .order_by(IncidentEvidence.captured_at.desc())
            .limit(12)
        )
    ).all()
    evidence_items: list[dict[str, Any]] = []
    for ev in ev_rows:
        ev_id = str(ev.id)
        known_ids.add(ev_id)
        if ev.source_ref_id:
            known_ids.add(ev.source_ref_id)
        evidence_items.append(
            {
                "id": ev_id,
                "type": ev.evidence_type,
                "ref": ev.source_ref_id,
                "rule": ev.payload_jsonb.get("rule_id"),
                "val": ev.payload_jsonb.get("value"),
            }
        )

    wo_rows = (
        await session.scalars(
            select(MaintenanceAssignmentRow)
            .where(MaintenanceAssignmentRow.asset_id == asset.id)
            .order_by(MaintenanceAssignmentRow.started_at.desc().nullslast())
            .limit(5)
        )
    ).all()
    recent_wos: list[dict[str, Any]] = []
    for wo in wo_rows:
        known_ids.add(wo.work_order_code)
        recent_wos.append(
            {
                "code": wo.work_order_code,
                "status": wo.status,
                "action": wo.action_type,
                "note": (wo.notes or "")[:90],
            }
        )

    inv_items: list[dict[str, Any]] = []
    if zone is not None:
        inv_rows = (
            await session.scalars(
                select(InventoryItem).where(InventoryItem.hospital_id == zone.hospital_id)
            )
        ).all()
        for inv in inv_rows:
            compat = inv.compatible_asset_types or []
            if not compat or asset.brick_class in compat:
                known_ids.add(inv.sku)
                inv_items.append(
                    {
                        "sku": inv.sku,
                        "avail": inv.qty_available,
                        "resv": inv.qty_reserved,
                    }
                )

    insp_row = await session.scalar(
        select(InspectionReportRow)
        .where(InspectionReportRow.incident_id == incident.id)
        .order_by(InspectionReportRow.captured_at.desc())
        .limit(1)
    )
    insp_dict: dict[str, Any] | None = None
    if insp_row is not None:
        insp_id = str(insp_row.id)
        known_ids.add(insp_id)
        insp_dict = {
            "id": insp_id,
            "data_origin": insp_row.data_origin,
            "pose_error_m": round(insp_row.pose_error_m, 3),
            "thermal_max_c": round(insp_row.thermal_max_c, 2),
            "thermal_delta_c": round(insp_row.thermal_delta_c, 2),
            "acoustic_score": round(insp_row.acoustic_score, 3),
            "leak_detected": insp_row.leak_detected,
        }

    # Build deterministic query string for local BM25 SOP retrieval.
    rule_terms = " ".join(str(e.get("rule") or "") for e in evidence_items)
    metric_terms = " ".join(s.metric for s in telemetry_stats)
    drift_hint = "sensor thermal drift rover IR" if insp_dict is not None else ""
    sop_query = f"{asset.asset_code} {asset.brick_class} {rule_terms} {metric_terms} {drift_hint}"
    sop_chunks = retrieve_sop_chunks(sop_query, top_k=3, max_chunk_chars=260)
    for chunk in sop_chunks:
        known_ids.add(chunk.sop_chunk_id)

    bundle = ContextBundle(
        incident_id=incident.id,
        incident_number=incident.incident_number,
        pass_type=pass_type,
        severity=incident.severity,
        state=incident.state,
        asset_code=asset.asset_code,
        zone_code=zone.code if zone else "UNKNOWN",
        brick_class=asset.brick_class,
        iso_group=asset.iso_group,
        nabh_tag=asset.nabh_tag,
        standby_asset_code=standby_asset.asset_code if standby_asset else None,
        db_role=db_role,
        telemetry_stats=telemetry_stats,
        evidence_items=evidence_items,
        recent_work_orders=recent_wos,
        compatible_inventory=inv_items,
        inspection_report=insp_dict,
        sop_chunks=sop_chunks,
        known_evidence_ids=frozenset(known_ids),
    )

    # Progressively tighten verbose lists if prompt approaches 1,200 token budget.
    prompt_text = _format_prompt(bundle, max_evidence=6, max_wos=5)
    tokens = estimate_tokens(prompt_text)
    if tokens >= MAX_PROMPT_TOKENS:
        prompt_text = _format_prompt(bundle, max_evidence=3, max_wos=3)
        tokens = estimate_tokens(prompt_text)
    if tokens >= MAX_PROMPT_TOKENS:
        prompt_text = prompt_text[: (MAX_PROMPT_TOKENS - 1) * 4]
        tokens = estimate_tokens(prompt_text)

    return ContextBundle(
        incident_id=bundle.incident_id,
        incident_number=bundle.incident_number,
        pass_type=bundle.pass_type,
        severity=bundle.severity,
        state=bundle.state,
        asset_code=bundle.asset_code,
        zone_code=bundle.zone_code,
        brick_class=bundle.brick_class,
        iso_group=bundle.iso_group,
        nabh_tag=bundle.nabh_tag,
        standby_asset_code=bundle.standby_asset_code,
        db_role=bundle.db_role,
        telemetry_stats=bundle.telemetry_stats,
        evidence_items=bundle.evidence_items,
        recent_work_orders=bundle.recent_work_orders,
        compatible_inventory=bundle.compatible_inventory,
        inspection_report=bundle.inspection_report,
        sop_chunks=bundle.sop_chunks,
        known_evidence_ids=bundle.known_evidence_ids,
        prompt_text=prompt_text,
        prompt_tokens_est=tokens,
    )


async def assemble_context(
    *,
    incident_id: UUID,
    pass_type: InvestigationPassType,
    ro_session: AsyncSession | None = None,
) -> ContextBundle:
    """Assemble Node 1 context strictly via `DATABASE_RO_URL` (`careops_ai_ro`)."""
    if ro_session is not None:
        return await _load_bundle_with_session(
            ro_session, incident_id=incident_id, pass_type=pass_type
        )
    async with get_ro_session() as session:
        return await _load_bundle_with_session(
            session, incident_id=incident_id, pass_type=pass_type
        )

