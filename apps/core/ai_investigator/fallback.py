"""Deterministic rule-tree fallback producing a grounded `AIInvestigationReport`."""

from apps.core.ai_investigator.schemas import ContextBundle
from careops_schemas import (
    AIHypothesis,
    AIInvestigationReport,
    InvestigationMode,
    ProposedRemediation,
    RecommendedNextStep,
    RemediationActionType,
)


def _pick_evidence_ids(context: ContextBundle, *preferred_prefixes: str) -> list[str]:
    selected: list[str] = []
    for item in context.evidence_items:
        ev_id = str(item.get("id", ""))
        if ev_id and ev_id in context.known_evidence_ids:
            selected.append(ev_id)
            break
    if context.inspection_report is not None:
        insp_id = str(context.inspection_report.get("id", ""))
        if insp_id in context.known_evidence_ids:
            selected.append(insp_id)
    for stat in context.telemetry_stats:
        if stat.sensor_code in context.known_evidence_ids and (
            not preferred_prefixes
            or any(stat.metric.startswith(p) for p in preferred_prefixes)
        ):
            selected.append(stat.sensor_code)
    for chunk in context.sop_chunks[:1]:
        if chunk.sop_chunk_id in context.known_evidence_ids:
            selected.append(chunk.sop_chunk_id)
    if not selected and context.known_evidence_ids:
        selected.append(sorted(context.known_evidence_ids)[0])
    # Deduplicate preserving order
    return list(dict.fromkeys(selected))[:5]


def build_rule_tree_report(
    context: ContextBundle,
    *,
    fallback_reason: str | None = None,
) -> AIInvestigationReport:
    """Emit a strictly grounded deterministic `AIInvestigationReport` (zero LLM calls)."""
    vib = context.get_metric_stat("vibration_rms_mms")
    btemp = context.get_metric_stat("bearing_temp_c")
    curr = context.get_metric_stat("motor_current_a")
    insp = context.inspection_report

    vib_high = vib is not None and vib.latest >= 2.80
    temp_high = btemp is not None and btemp.latest >= 70.0
    curr_nom = curr is None or curr.latest < 56.0
    vib_nom = vib is None or vib.latest < 2.00

    rules_text = " ".join(str(e.get("rule") or "") for e in context.evidence_items).upper()
    reason_suffix = f" (Fallback: {fallback_reason})" if fallback_reason else ""

    # Case 1: Pass 2 rover IR disproves elevated fixed-sensor bearing temperature.
    if (
        insp is not None
        and temp_high
        and float(insp.get("thermal_max_c", 99.0)) < 60.0
        and vib_nom
        and curr_nom
    ):
        ev_ids = _pick_evidence_ids(context, "bearing_temp", "vibration", "motor_current")
        ir_c = float(insp["thermal_max_c"])
        fixed_c = btemp.latest if btemp is not None else 0.0
        return AIInvestigationReport(
            incident_id=context.incident_id,
            pass_type=context.pass_type,
            investigation_mode=InvestigationMode.DETERMINISTIC_FALLBACK,
            hypotheses=[
                AIHypothesis(
                    cause="Fixed bearing temperature sensor thermal drift",
                    confidence=0.92,
                    supporting_evidence_ids=ev_ids,
                    reasoning=(
                        f"Fixed bearing sensor reads {fixed_c:.1f} C while rover IR measured "
                        f"{ir_c:.1f} C with nominal vibration and current."
                    )[:500],
                )
            ],
            uncertainty_statement=(
                "Verify fixed RTD calibration locally before closing as false positive."
            ),
            recommended_next_step=RecommendedNextStep.FLAG_SENSOR_DRIFT,
            proposed_remediation=ProposedRemediation(
                action_type=RemediationActionType.INSPECT_SENSOR_CALIBRATION,
                steps=[
                    f"Inspect fixed bearing RTD/thermocouple wiring on {context.asset_code}.",
                    "Cross-check against handheld IR thermometer and recalibrate or replace "
                    "sensor.",
                    "Confirm nominal readings and close incident as FALSE_POSITIVE.",
                ],
                spare_parts_skus=[],
            ),
            briefing_summary=(
                f"Rover IR ({ir_c:.1f} C) disproved fixed-sensor heat reading "
                f"({fixed_c:.1f} C) on {context.asset_code}. Recommend sensor calibration."
                f"{reason_suffix}"
            )[:600],
        )

    # Case 2: Pass 2 rover confirms genuine mechanical/thermal fault.
    if insp is not None and (
        float(insp.get("thermal_max_c", 0.0)) >= 65.0
        or float(insp.get("acoustic_score", 0.0)) >= 0.65
    ):
        ev_ids = _pick_evidence_ids(context, "bearing_temp", "vibration")
        ir_c = float(insp["thermal_max_c"])
        ac = float(insp["acoustic_score"])
        skus = [i["sku"] for i in context.compatible_inventory if i.get("sku")][:1]
        return AIInvestigationReport(
            incident_id=context.incident_id,
            pass_type=context.pass_type,
            investigation_mode=InvestigationMode.DETERMINISTIC_FALLBACK,
            hypotheses=[
                AIHypothesis(
                    cause="Confirmed drive-end bearing degradation",
                    confidence=0.91,
                    supporting_evidence_ids=ev_ids,
                    reasoning=(
                        f"Rover inspection verified thermal hotspot at {ir_c:.1f} C and "
                        f"acoustic anomaly score {ac:.2f} on {context.asset_code}."
                    )[:500],
                )
            ],
            uncertainty_statement=(
                "Exact internal race spalling extent requires teardown during authorized LOTO."
            ),
            recommended_next_step=RecommendedNextStep.REQUEST_HUMAN_APPROVAL,
            proposed_remediation=ProposedRemediation(
                action_type=RemediationActionType.SWITCH_TO_STANDBY_AND_REPLACE_BEARING,
                steps=[
                    f"Switch load to standby ({context.standby_asset_code or 'CHW-PUMP-02'}).",
                    f"Apply LOTO isolation on {context.asset_code}.",
                    "Replace drive-end bearing and verify coupling alignment.",
                    "Confirm 60s clean recovery window (< 2.00 mm/s, < 60.0 C).",
                ],
                spare_parts_skus=skus,
            ),
            briefing_summary=(
                f"Independent rover IR ({ir_c:.1f} C) and acoustic ({ac:.2f}) confirm bearing "
                f"degradation on {context.asset_code}. Requesting human approval.{reason_suffix}"
            )[:600],
        )

    # Case 3: Ambiguous single-sensor thermal spike on Pass 1 -> dispatch rover.
    if temp_high and vib_nom and curr_nom and insp is None:
        ev_ids = _pick_evidence_ids(context, "bearing_temp", "vibration")
        fixed_c = btemp.latest if btemp is not None else 0.0
        return AIInvestigationReport(
            incident_id=context.incident_id,
            pass_type=context.pass_type,
            investigation_mode=InvestigationMode.DETERMINISTIC_FALLBACK,
            hypotheses=[
                AIHypothesis(
                    cause="Ambiguous bearing temperature elevation (possible sensor drift)",
                    confidence=0.62,
                    supporting_evidence_ids=ev_ids,
                    reasoning=(
                        f"Bearing temperature reads {fixed_c:.1f} C while vibration and current "
                        "remain nominal; non-contact IR inspection needed."
                    )[:500],
                )
            ],
            uncertainty_statement=(
                "Single-sensor anomaly cannot distinguish fixed RTD drift from early heating."
            ),
            recommended_next_step=RecommendedNextStep.RECOMMEND_ROVER_INSPECTION,
            proposed_remediation=ProposedRemediation(
                action_type=RemediationActionType.INSPECT_SENSOR_CALIBRATION,
                steps=[
                    f"Dispatch ROVER-01 for non-contact IR and acoustic check at "
                    f"{context.asset_code}.",
                    "Compare rover IR surface temperature against fixed bearing sensor.",
                ],
                spare_parts_skus=[],
            ),
            briefing_summary=(
                f"Ambiguous bearing heat spike ({fixed_c:.1f} C) on {context.asset_code} "
                f"with nominal vibration/current. Recommend rover inspection.{reason_suffix}"
            )[:600],
        )

    # Case 4: Multi-sensor bearing degradation on CHW pump.
    if context.asset_code.startswith("CHW-PUMP") and (vib_high or temp_high):
        ev_ids = _pick_evidence_ids(context, "vibration", "bearing_temp", "motor_current")
        conf = 0.88 if (vib_high and temp_high) else 0.76
        next_step = (
            RecommendedNextStep.REQUEST_HUMAN_APPROVAL
            if conf >= 0.85
            else RecommendedNextStep.RECOMMEND_ROVER_INSPECTION
        )
        vib_val = vib.latest if vib is not None else 0.0
        temp_val = btemp.latest if btemp is not None else 0.0
        skus = [i["sku"] for i in context.compatible_inventory if i.get("sku")][:1]
        return AIInvestigationReport(
            incident_id=context.incident_id,
            pass_type=context.pass_type,
            investigation_mode=InvestigationMode.DETERMINISTIC_FALLBACK,
            hypotheses=[
                AIHypothesis(
                    cause="Progressive drive-end bearing wear",
                    confidence=conf,
                    supporting_evidence_ids=ev_ids,
                    reasoning=(
                        f"{context.asset_code} shows vibration {vib_val:.2f} mm/s and "
                        f"bearing temp {temp_val:.1f} C matching ISO 20816-3 degradation."
                    )[:500],
                )
            ],
            uncertainty_statement=(
                "Confirm physical housing heat and acoustics via inspection before teardown."
            ),
            recommended_next_step=next_step,
            proposed_remediation=ProposedRemediation(
                action_type=RemediationActionType.SWITCH_TO_STANDBY_AND_REPLACE_BEARING,
                steps=[
                    f"Switch cooling load to standby "
                    f"({context.standby_asset_code or 'CHW-PUMP-02'}).",
                    f"Isolate and apply LOTO on {context.asset_code}.",
                    "Replace drive-end bearing and verify coupling alignment.",
                    "Verify 60s clean recovery (< 2.00 mm/s, < 60.0 C).",
                ],
                spare_parts_skus=skus,
            ),
            briefing_summary=(
                f"Deterministic rule-tree flagged bearing degradation on {context.asset_code} "
                f"(vib {vib_val:.2f} mm/s, temp {temp_val:.1f} C).{reason_suffix}"
            )[:600],
        )

    # Case 5: Leak / AHU / Generic fallback.
    ev_ids = _pick_evidence_ids(context)
    if "LEAK" in rules_text:
        action = RemediationActionType.ISOLATE_WATER_LEAK
        cause = "Active plant-room water leakage"
        steps = [
            f"Isolate nearest header/booster valve serving {context.asset_code}.",
            "Contain water ingress and inspect seal/gasket.",
        ]
    elif "FILTER" in rules_text or "VALVE" in rules_text:
        action = RemediationActionType.CLEAN_FILTER_AND_CHECK_VALVE
        cause = "HVAC filter restriction or control valve saturation"
        steps = [
            f"Inspect filter differential pressure bank on {context.asset_code}.",
            "Clean/replace clogged media and verify cooling valve stroke.",
        ]
    else:
        action = RemediationActionType.MANUAL_PLANT_INSPECTION
        cause = f"Anomalous telemetry condition on {context.asset_code}"
        steps = [
            f"Perform local non-clinical inspection on {context.asset_code}.",
            "Verify readings with calibrated handheld instruments.",
        ]

    return AIInvestigationReport(
        incident_id=context.incident_id,
        pass_type=context.pass_type,
        investigation_mode=InvestigationMode.DETERMINISTIC_FALLBACK,
        hypotheses=[
            AIHypothesis(
                cause=cause,
                confidence=0.72,
                supporting_evidence_ids=ev_ids,
                reasoning=(
                    f"Correlated deterministic rule alerts on {context.asset_code} "
                    f"(severity {context.severity})."
                )[:500],
            )
        ],
        uncertainty_statement=(
            "Automated diagnosis used deterministic rules; verify physically before major work."
        ),
        recommended_next_step=(
            RecommendedNextStep.REQUEST_HUMAN_APPROVAL
            if insp is not None
            else RecommendedNextStep.RECOMMEND_ROVER_INSPECTION
        ),
        proposed_remediation=ProposedRemediation(
            action_type=action,
            steps=steps,
            spare_parts_skus=[],
        ),
        briefing_summary=(
            f"Deterministic rule-tree triage for {context.asset_code} ({context.severity}): "
            f"{cause}.{reason_suffix}"
        )[:600],
    )
