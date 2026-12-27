"""Alert correlation & deduplicated incident creation backed by PG partial unique index."""

import logging
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import httpx
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.anomaly.rules import (
    AlertCandidate,
    SamplePoint,
    evaluate_channel_thresholds,
    severity_rank,
)
from apps.core.config import Settings
from apps.core.db.audit import append_audit_event
from apps.core.db.models import (
    TERMINAL_INCIDENT_STATES_SQL,
    Asset,
    Incident,
    IncidentEvidence,
    Sensor,
    SensorReadingRow,
)
from apps.core.incidents.investigation import investigate_and_persist
from apps.core.incidents.state_machine import transition_incident
from apps.core.policy.engine import build_deterministic_triage, mint_approval_token
from apps.core.robot_orchestrator.service import try_dispatch_for_incident
from careops_schemas import (
    DataOrigin,
    IncidentState,
    InvestigationPassType,
    OperatingState,
    QualityFlag,
    RecommendedNextStep,
    Severity,
)

logger = logging.getLogger("careops.anomaly.correlator")
CORRELATION_WINDOW_SEC = 120
_TERMINAL_TUPLE = tuple(s.strip(" '") for s in TERMINAL_INCIDENT_STATES_SQL.split(","))


async def advance_incident_pipeline(
    session: AsyncSession,
    *,
    incident: Incident,
    asset_code: str,
    rule_ids: list[str],
    summary_hint: str | None,
    settings: Settings,
    transport: httpx.AsyncBaseTransport | None = None,
    ro_session: AsyncSession | None = None,
) -> Incident:
    """Advance DETECTED -> TRIAGING -> DISPATCHING_ROVER/AWAITING_APPROVAL across all AI modes."""
    triage = build_deterministic_triage(
        asset_code=asset_code,
        severity=incident.severity,
        rule_ids=rule_ids,
        summary_hint=summary_hint,
    )
    incident = await transition_incident(
        session,
        incident_id=incident.id,
        expected_version=incident.version,
        to_state=IncidentState.TRIAGING,
        actor_type="SYSTEM",
        actor_id="rule_tree_triage" if settings.AI_MODE == "OFF" else "ai_triage_pipeline",
        details={"mode": settings.AI_MODE, "rule_ids": rule_ids},
        extra_updates={"ai_summary_jsonb": triage},
    )

    recommended_step = triage.get("recommended_next_step")
    if settings.AI_MODE != "OFF":
        # Commit TRIAGING + evidence so Node 1's strictly read-only `careops_ai_ro` session
        # can see the incident and its correlated evidence before calling the LLM chain.
        await session.commit()
        try:
            report, _meta = await investigate_and_persist(
                session,
                incident_id=incident.id,
                pass_type=InvestigationPassType.INITIAL,
                settings=settings,
                force_deterministic=False,
                transport=transport,
                ro_session=ro_session,
            )
            recommended_step = report.recommended_next_step.value
            incident = await session.get(Incident, incident.id, with_for_update=True)
            assert incident is not None
            triage = dict(incident.ai_summary_jsonb or triage)
            triage.setdefault(
                "required_role",
                "DUTY_ENGINEER" if incident.severity in ("SEV-1", "SEV-2") else "TECHNICIAN",
            )
        except Exception as exc:
            logger.warning(
                "AI investigation failed for %s (%s); keeping deterministic fallback triage.",
                incident.incident_number,
                exc,
            )
            incident = await session.get(Incident, incident.id, with_for_update=True)
            assert incident is not None
            triage = dict(incident.ai_summary_jsonb or triage)

    # Dual-profile closed-loop: when ROVER-01 is online (robotics profile active) AND the
    # incident warrants inspection, dispatch rover first. Otherwise fall through cleanly
    # to AWAITING_APPROVAL so incidents NEVER stall in DETECTED or TRIAGING.
    rules_upper = " ".join(rule_ids).upper()
    pump_worthy = asset_code.startswith("CHW-PUMP") and (
        "THERMAL" in rules_upper or "VIB" in rules_upper or "ISO" in rules_upper
    )
    wants_rover = (
        recommended_step == RecommendedNextStep.RECOMMEND_ROVER_INSPECTION.value
        or (settings.AI_MODE == "OFF" and pump_worthy)
    )
    if wants_rover:
        asset = await session.get(Asset, incident.asset_id)
        if asset is not None:
            task = await try_dispatch_for_incident(
                session,
                incident=incident,
                asset=asset,
                settings=settings,
            )
            if task is not None:
                return incident

    incident = await transition_incident(
        session,
        incident_id=incident.id,
        expected_version=incident.version,
        to_state=IncidentState.AWAITING_APPROVAL,
        actor_type="SYSTEM",
        actor_id="policy_engine",
        details={"recommended_next_step": recommended_step or triage["recommended_next_step"]},
        extra_updates={"ai_summary_jsonb": triage},
    )
    await mint_approval_token(session, incident=incident, triage=triage, settings=settings)
    return incident


async def advance_incident_zero_ai(
    session: AsyncSession,
    *,
    incident: Incident,
    asset_code: str,
    rule_ids: list[str],
    summary_hint: str | None,
    settings: Settings,
) -> Incident:
    """Backward-compatible wrapper forwarding to mode-agnostic `advance_incident_pipeline`."""
    return await advance_incident_pipeline(
        session,
        incident=incident,
        asset_code=asset_code,
        rule_ids=rule_ids,
        summary_hint=summary_hint,
        settings=settings,
    )


async def _find_open_incident(session: AsyncSession, asset_id: UUID) -> Incident | None:
    return await session.scalar(
        select(Incident)
        .where(
            Incident.asset_id == asset_id,
            Incident.state.not_in(_TERMINAL_TUPLE),
        )
        .with_for_update()
    )


async def evaluate_and_correlate_for_sensors(
    session: AsyncSession,
    *,
    sensor_ids: set[UUID],
    settings: Settings,
    data_origin: DataOrigin = DataOrigin.SYNTHETIC_TWIN,
) -> list[Incident]:
    """Evaluate recent readings for `sensor_ids` and correlate alerts into incidents."""
    if not sensor_ids:
        return []

    sensor_rows = (
        await session.execute(
            select(Sensor, Asset.asset_code)
            .join(Asset, Asset.id == Sensor.asset_id)
            .where(Sensor.id.in_(sensor_ids), Sensor.is_active.is_(True))
        )
    ).all()

    alerts_by_asset: dict[UUID, list[AlertCandidate]] = {}
    asset_codes: dict[UUID, str] = {}

    for sensor, asset_code in sensor_rows:
        asset_codes[sensor.asset_id] = asset_code
        recent_rows = (
            await session.scalars(
                select(SensorReadingRow)
                .where(SensorReadingRow.sensor_id == sensor.id)
                .order_by(SensorReadingRow.recorded_at.desc())
                .limit(3)
            )
        ).all()
        if not recent_rows:
            continue

        # Order oldest -> newest for the pure rule evaluator.
        samples = [
            SamplePoint(
                value=r.value,
                operating_state=OperatingState(r.operating_state),
                quality_flag=QualityFlag(r.quality_flag),
                recorded_at=r.recorded_at,
                message_id=r.message_id,
            )
            for r in reversed(recent_rows)
        ]

        alert = evaluate_channel_thresholds(
            asset_code=asset_code,
            sensor_code=sensor.sensor_code,
            metric=sensor.metric,
            unit=sensor.unit,
            recent_samples=samples,
            warn_threshold=sensor.warn_threshold,
            crit_threshold=sensor.crit_threshold,
            baseline_mean=sensor.baseline_mean,
        )
        if alert is not None:
            alerts_by_asset.setdefault(sensor.asset_id, []).append(alert)

    touched: list[Incident] = []
    for asset_id, alerts in alerts_by_asset.items():
        asset_code = asset_codes[asset_id]
        # Highest severity alert first so new incident opens at peak severity.
        alerts_sorted = sorted(alerts, key=lambda a: severity_rank(a.severity), reverse=True)
        peak_alert = alerts_sorted[0]
        now_utc = datetime.now(UTC)

        incident = await _find_open_incident(session, asset_id)
        if incident is None:
            try:
                async with session.begin_nested():
                    incident = Incident(
                        id=uuid4(),
                        incident_number=f"INC-{now_utc.year}-{uuid4().hex[:6].upper()}",
                        asset_id=asset_id,
                        severity=peak_alert.severity.value,
                        state=IncidentState.DETECTED.value,
                        version=1,
                        opened_at=peak_alert.triggered_at,
                    )
                    session.add(incident)
                    await session.flush()
                    await append_audit_event(
                        session,
                        actor_type="SYSTEM",
                        actor_id="anomaly_engine",
                        entity_type="incident",
                        entity_id=str(incident.id),
                        action="INCIDENT_DETECTED",
                        details_jsonb={
                            "asset_code": asset_code,
                            "severity": peak_alert.severity.value,
                            "rule_id": peak_alert.rule_id,
                            "value": peak_alert.value,
                        },
                    )
            except IntegrityError:
                # Concurrent worker won the partial unique index race; attach evidence to it.
                incident = await _find_open_incident(session, asset_id)
                if incident is None:
                    raise

            # Newly created incident: advance triage/AI/rover/approval pipeline regardless of
            # AI_MODE so incidents never stall in DETECTED.
            if incident.state == IncidentState.DETECTED.value:
                for al in alerts_sorted:
                    session.add(
                        IncidentEvidence(
                            id=uuid4(),
                            incident_id=incident.id,
                            evidence_type="ALERT_EVENT",
                            data_origin=data_origin.value,
                            source_ref_id=al.source_message_id or al.sensor_code,
                            payload_jsonb={
                                "rule_id": al.rule_id,
                                "sensor_code": al.sensor_code,
                                "metric": al.metric,
                                "value": al.value,
                                "threshold": al.threshold,
                                "severity": al.severity.value,
                                "message": al.message,
                            },
                            captured_at=al.triggered_at,
                        )
                    )
                await session.flush()
                incident = await advance_incident_pipeline(
                    session,
                    incident=incident,
                    asset_code=asset_code,
                    rule_ids=[a.rule_id for a in alerts_sorted],
                    summary_hint=peak_alert.message,
                    settings=settings,
                )
                touched.append(incident)
                continue

        # Existing open incident: correlate within 120s window (or keep open incident locked).
        within_window = (
            peak_alert.triggered_at - incident.opened_at
            <= timedelta(seconds=CORRELATION_WINDOW_SEC)
        )
        for al in alerts_sorted:
            # Avoid duplicating exact same source_message_id evidence row.
            if al.source_message_id is not None:
                dup = await session.scalar(
                    select(IncidentEvidence.id).where(
                        IncidentEvidence.incident_id == incident.id,
                        IncidentEvidence.source_ref_id == al.source_message_id,
                    )
                )
                if dup is not None:
                    continue
            session.add(
                IncidentEvidence(
                    id=uuid4(),
                    incident_id=incident.id,
                    evidence_type="ALERT_EVENT",
                    data_origin=data_origin.value,
                    source_ref_id=al.source_message_id or al.sensor_code,
                    payload_jsonb={
                        "rule_id": al.rule_id,
                        "sensor_code": al.sensor_code,
                        "metric": al.metric,
                        "value": al.value,
                        "threshold": al.threshold,
                        "severity": al.severity.value,
                        "correlated_in_window": within_window,
                        "message": al.message,
                    },
                    captured_at=al.triggered_at,
                )
            )

        if severity_rank(peak_alert.severity) > severity_rank(Severity(incident.severity)):
            incident.severity = peak_alert.severity.value
            incident.version += 1
            await session.flush()
            await append_audit_event(
                session,
                actor_type="SYSTEM",
                actor_id="anomaly_engine",
                entity_type="incident",
                entity_id=str(incident.id),
                action="INCIDENT_SEVERITY_ESCALATED",
                details_jsonb={
                    "asset_code": asset_code,
                    "new_severity": peak_alert.severity.value,
                    "rule_id": peak_alert.rule_id,
                    "version": incident.version,
                },
            )
        touched.append(incident)

    return touched

