"""Telemetry-gated recovery verification (`VERIFYING_RECOVERY` -> `CLOSED`)."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.config import Settings
from apps.core.db.audit import append_audit_event
from apps.core.db.models import (
    Asset,
    Incident,
    IncidentEvidence,
    InventoryItem,
    MaintenanceAssignmentRow,
    Sensor,
    SensorReadingRow,
    Zone,
)
from apps.core.incidents.postmortem import build_postmortem
from apps.core.incidents.state_machine import transition_incident
from apps.core.outbox.service import enqueue_outbox_event
from careops_schemas import DataOrigin, IncidentState, QualityFlag

RECOVERY_VIB_MAX_MMS = 2.00
RECOVERY_TEMP_MAX_C = 60.0
MAX_FAILED_WINDOWS = 3
DEFAULT_MAX_SAMPLE_GAP_SEC = 15.0
DEFAULT_MAX_STALENESS_SEC = 120.0


@dataclass(frozen=True, slots=True)
class RecoveryTick:
    recorded_at: datetime
    vibration_rms_mms: float | None
    bearing_temp_c: float | None
    all_readings_good: bool


@dataclass(frozen=True, slots=True)
class RecoveryResult:
    human_signoff_by: str | None
    window_required_sec: int
    required_good_readings: int
    consecutive_good_readings: int
    elapsed_window_sec: float
    window_started_at: datetime | None
    failed_window_count: int
    missing_metric_count: int
    gap_violations: int
    stale: bool
    rejection_reason: str | None
    should_revert: bool
    verified: bool
    vibration_rms_mms: float | None
    bearing_temp_c: float | None
    all_readings_good: bool
    evaluated_at: datetime


def _ensure_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def evaluate_recovery_samples(
    ticks: Sequence[RecoveryTick],
    *,
    human_signoff_by: str | None,
    window_required_sec: int = 60,
    required_good_readings: int = 12,
    vib_max_mms: float = RECOVERY_VIB_MAX_MMS,
    temp_max_c: float = RECOVERY_TEMP_MAX_C,
    max_failed_windows: int = MAX_FAILED_WINDOWS,
    maintenance_completed_at: datetime | None = None,
    max_sample_gap_sec: float = DEFAULT_MAX_SAMPLE_GAP_SEC,
    max_staleness_sec: float | None = DEFAULT_MAX_STALENESS_SEC,
    now: datetime | None = None,
) -> RecoveryResult:
    """Strict recovery-window evaluator requiring true elapsed span & complete metrics."""
    eval_now = _ensure_utc(now) if now is not None else datetime.now(UTC)
    cutoff = _ensure_utc(maintenance_completed_at) if maintenance_completed_at is not None else None

    consecutive = 0
    failed_windows = 0
    missing_metrics = 0
    gap_violations = 0
    window_start_ts: datetime | None = None
    last_good_ts: datetime | None = None
    last_vib: float | None = None
    last_temp: float | None = None
    last_good = False
    last_ts = eval_now

    for tick in sorted(ticks, key=lambda t: _ensure_utc(t.recorded_at)):
        ts = _ensure_utc(tick.recorded_at)
        if cutoff is not None and ts < cutoff:
            # Ignore readings predating maintenance sign-off / completion.
            continue

        last_ts = ts
        last_vib = tick.vibration_rms_mms
        last_temp = tick.bearing_temp_c

        both_present = tick.vibration_rms_mms is not None and tick.bearing_temp_c is not None
        if not both_present:
            missing_metrics += 1
            last_good = False
            if consecutive > 0:
                failed_windows += 1
            consecutive = 0
            window_start_ts = None
            last_good_ts = None
            continue

        assert tick.vibration_rms_mms is not None and tick.bearing_temp_c is not None
        vib_ok = tick.vibration_rms_mms < vib_max_mms
        temp_ok = tick.bearing_temp_c < temp_max_c
        clean = tick.all_readings_good and vib_ok and temp_ok
        last_good = clean

        if not clean:
            if consecutive > 0:
                failed_windows += 1
            consecutive = 0
            window_start_ts = None
            last_good_ts = None
            continue

        if last_good_ts is not None and (ts - last_good_ts).total_seconds() > max_sample_gap_sec:
            gap_violations += 1
            failed_windows += 1
            consecutive = 1
            window_start_ts = ts
            last_good_ts = ts
            continue

        if consecutive == 0:
            window_start_ts = ts
        consecutive += 1
        last_good_ts = ts

    elapsed_sec = (
        max(0.0, (last_good_ts - window_start_ts).total_seconds())
        if window_start_ts is not None and last_good_ts is not None
        else 0.0
    )
    stale = False
    if max_staleness_sec is not None and last_good_ts is not None:
        # Readings slightly in the future (demo replay) are not stale; only old readings are.
        age_sec = (eval_now - last_good_ts).total_seconds()
        stale = age_sec > max_staleness_sec

    should_revert = failed_windows >= max_failed_windows
    rejection_reason: str | None = None
    if not human_signoff_by:
        rejection_reason = "missing_human_signoff"
    elif should_revert:
        rejection_reason = "max_failed_windows_exceeded"
    elif consecutive == 0:
        rejection_reason = (
            "missing_required_metrics" if missing_metrics > 0 else "no_clean_recovery_ticks"
        )
    elif stale:
        rejection_reason = "recovery_telemetry_stale"
    elif consecutive < required_good_readings:
        rejection_reason = (
            f"insufficient_clean_ticks ({consecutive}/{required_good_readings})"
        )
    elif elapsed_sec < float(window_required_sec):
        rejection_reason = (
            f"insufficient_elapsed_duration ({elapsed_sec:.1f}s < {window_required_sec}s)"
        )

    verified = rejection_reason is None
    return RecoveryResult(
        human_signoff_by=human_signoff_by,
        window_required_sec=window_required_sec,
        required_good_readings=required_good_readings,
        consecutive_good_readings=consecutive,
        elapsed_window_sec=round(elapsed_sec, 2),
        window_started_at=window_start_ts,
        failed_window_count=failed_windows,
        missing_metric_count=missing_metrics,
        gap_violations=gap_violations,
        stale=stale,
        rejection_reason=rejection_reason,
        should_revert=should_revert,
        verified=verified,
        vibration_rms_mms=last_vib,
        bearing_temp_c=last_temp,
        all_readings_good=last_good,
        evaluated_at=last_ts,
    )


async def _load_recovery_ticks(
    session: AsyncSession, asset_id: UUID, since: datetime
) -> list[RecoveryTick]:
    rows = (
        await session.execute(
            select(
                SensorReadingRow.recorded_at,
                Sensor.metric,
                SensorReadingRow.value,
                SensorReadingRow.quality_flag,
            )
            .join(Sensor, Sensor.id == SensorReadingRow.sensor_id)
            .where(
                Sensor.asset_id == asset_id,
                SensorReadingRow.recorded_at > since,
                Sensor.metric.in_(("vibration_rms_mms", "bearing_temp_c")),
            )
            .order_by(SensorReadingRow.recorded_at.asc())
        )
    ).all()

    grouped: dict[datetime, dict[str, Any]] = {}
    for ts, metric, value, qflag in rows:
        entry = grouped.setdefault(
            ts, {"vib": None, "temp": None, "good": True}
        )
        if qflag != QualityFlag.GOOD.value:
            entry["good"] = False
        if metric == "vibration_rms_mms":
            entry["vib"] = value
        elif metric == "bearing_temp_c":
            entry["temp"] = value

    return [
        RecoveryTick(
            recorded_at=ts,
            vibration_rms_mms=data["vib"],
            bearing_temp_c=data["temp"],
            all_readings_good=bool(data["good"]),
        )
        for ts, data in sorted(grouped.items(), key=lambda item: item[0])
    ]


def recovery_to_dict(res: RecoveryResult, *, incident_id: UUID, work_order_code: str) -> dict:
    return {
        "incident_id": str(incident_id),
        "work_order_code": work_order_code,
        "data_origin": DataOrigin.SYNTHETIC_TWIN.value,
        "human_signoff_by": res.human_signoff_by,
        "window_required_sec": res.window_required_sec,
        "elapsed_window_sec": res.elapsed_window_sec,
        "window_started_at": (
            res.window_started_at.astimezone(UTC).isoformat() if res.window_started_at else None
        ),
        "consecutive_good_readings": res.consecutive_good_readings,
        "required_good_readings": res.required_good_readings,
        "vibration_rms_mms": res.vibration_rms_mms,
        "bearing_temp_c": res.bearing_temp_c,
        "all_readings_good": res.all_readings_good,
        "failed_window_count": res.failed_window_count,
        "missing_metric_count": res.missing_metric_count,
        "gap_violations": res.gap_violations,
        "stale": res.stale,
        "rejection_reason": res.rejection_reason,
        "verified": res.verified,
        "should_revert": res.should_revert,
        "evaluated_at": res.evaluated_at.astimezone(UTC).isoformat(),
    }


async def evaluate_incident_recovery(
    session: AsyncSession,
    *,
    incident_id: UUID,
    settings: Settings,
) -> dict[str, Any] | None:
    """Evaluate recovery gate for one `VERIFYING_RECOVERY` incident; close/revert if triggered."""
    incident = await session.get(Incident, incident_id, with_for_update=True)
    if incident is None or incident.state != IncidentState.VERIFYING_RECOVERY.value:
        return None

    wo = await session.scalar(
        select(MaintenanceAssignmentRow)
        .where(MaintenanceAssignmentRow.incident_id == incident.id)
        .order_by(MaintenanceAssignmentRow.started_at.desc())
        .limit(1)
    )
    summary = dict(incident.ai_summary_jsonb or {})
    human_signoff_by: str | None = summary.get("human_signoff_by")
    since = incident.mitigated_at or (wo.completed_at if wo else None) or incident.opened_at
    required_ticks = settings.recovery_required_ticks

    ticks = await _load_recovery_ticks(session, incident.asset_id, since)
    res = evaluate_recovery_samples(
        ticks,
        human_signoff_by=human_signoff_by,
        window_required_sec=settings.RECOVERY_WINDOW_SEC,
        required_good_readings=required_ticks,
        maintenance_completed_at=since,
        max_sample_gap_sec=settings.RECOVERY_MAX_GAP_SEC,
        max_staleness_sec=settings.RECOVERY_MAX_STALENESS_SEC,
    )
    payload = recovery_to_dict(
        res, incident_id=incident.id, work_order_code=(wo.work_order_code if wo else "N/A")
    )
    summary["recovery"] = payload
    incident.ai_summary_jsonb = summary

    if res.should_revert:
        summary["human_signoff_by"] = None
        incident.ai_summary_jsonb = summary
        await transition_incident(
            session,
            incident_id=incident.id,
            expected_version=incident.version,
            to_state=IncidentState.MAINTENANCE_IN_PROGRESS,
            actor_type="SYSTEM",
            actor_id="recovery_gate",
            details={
                "reason": "max_failed_recovery_windows_exceeded",
                "failed_window_count": res.failed_window_count,
            },
            extra_updates={"mitigated_at": None},
        )
        return payload

    if res.verified:
        now = datetime.now(UTC)
        asset = await session.get(Asset, incident.asset_id)
        zone = await session.get(Zone, asset.zone_id) if asset else None
        ev_rows = (
            await session.scalars(
                select(IncidentEvidence)
                .where(IncidentEvidence.incident_id == incident.id)
                .order_by(IncidentEvidence.captured_at.asc())
            )
        ).all()
        ev_dicts = [
            {
                "evidence_type": ev.evidence_type,
                "captured_at": ev.captured_at.isoformat(),
                "source_ref_id": ev.source_ref_id,
                "payload_jsonb": ev.payload_jsonb,
            }
            for ev in ev_rows
        ]
        reserved_skus: list[str] = list(summary.get("reserved_skus") or [])
        triage_snapshot = {
            k: v for k, v in summary.items() if k not in ("postmortem", "recovery")
        }
        pm_md, pm_json = build_postmortem(
            incident_number=incident.incident_number,
            incident_id=str(incident.id),
            asset_code=asset.asset_code if asset else "UNKNOWN",
            zone_code=zone.code if zone else "UNKNOWN",
            nabh_tag=asset.nabh_tag if asset else None,
            severity=incident.severity,
            opened_at=incident.opened_at,
            acknowledged_at=incident.acknowledged_at,
            mitigated_at=incident.mitigated_at,
            closed_at=now,
            triage_summary=triage_snapshot,
            evidence_items=ev_dicts,
            work_order_code=wo.work_order_code if wo else None,
            assigned_technician=wo.assigned_technician if wo else None,
            human_signoff_by=human_signoff_by,
            reserved_skus=reserved_skus,
            recovery_status=payload,
        )
        summary["postmortem"] = pm_json
        if zone is not None:
            for sku in reserved_skus:
                await session.execute(
                    update(InventoryItem)
                    .where(
                        InventoryItem.hospital_id == zone.hospital_id,
                        InventoryItem.sku == sku,
                        InventoryItem.qty_reserved >= 1,
                    )
                    .values(qty_reserved=InventoryItem.qty_reserved - 1)
                )
        await transition_incident(
            session,
            incident_id=incident.id,
            expected_version=incident.version,
            to_state=IncidentState.CLOSED,
            actor_type="SYSTEM",
            actor_id="recovery_gate",
            details={
                "consecutive_good_readings": res.consecutive_good_readings,
                "human_signoff_by": human_signoff_by,
                "work_order_code": wo.work_order_code if wo else None,
            },
            extra_updates={
                "closed_at": now,
                "postmortem_md": pm_md,
                "ai_summary_jsonb": summary,
            },
        )
        await append_audit_event(
            session,
            actor_type="SYSTEM",
            actor_id="recovery_gate",
            entity_type="postmortem",
            entity_id=incident.incident_number,
            action="POSTMORTEM_GENERATED",
            details_jsonb={
                "incident_id": str(incident.id),
                "nabh_tag": asset.nabh_tag if asset else None,
            },
        )
        await enqueue_outbox_event(
            session,
            event_type="INCIDENT_CLOSED_POSTMORTEM",
            payload_jsonb={
                "incident_id": str(incident.id),
                "incident_number": incident.incident_number,
                "asset_code": asset.asset_code if asset else None,
                "severity": incident.severity,
                "closed_at": now.isoformat(),
                "work_order_code": wo.work_order_code if wo else None,
            },
        )

    return payload


async def evaluate_verifying_recoveries_for_assets(
    session: AsyncSession,
    *,
    asset_ids: set[UUID],
    settings: Settings,
) -> None:
    if not asset_ids:
        return
    inc_ids = (
        await session.scalars(
            select(Incident.id).where(
                Incident.asset_id.in_(asset_ids),
                Incident.state == IncidentState.VERIFYING_RECOVERY.value,
            )
        )
    ).all()
    for inc_id in inc_ids:
        await evaluate_incident_recovery(session, incident_id=inc_id, settings=settings)
