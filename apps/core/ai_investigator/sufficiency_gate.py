"""Node 4: Deterministic Evidence Sufficiency Gate overriding `recommended_next_step`."""

from apps.core.ai_investigator.schemas import ContextBundle
from careops_schemas import AIInvestigationReport, InvestigationPassType, RecommendedNextStep


def apply_evidence_sufficiency_gate(
    report: AIInvestigationReport,
    context: ContextBundle,
) -> AIInvestigationReport:
    """Deterministically enforce `recommended_next_step` from Pass 1/2 evidence rules."""
    vib = context.get_metric_stat("vibration_rms_mms")
    btemp = context.get_metric_stat("bearing_temp_c")
    curr = context.get_metric_stat("motor_current_a")
    insp = context.inspection_report

    fixed_temp_high = btemp is not None and (btemp.latest >= 70.0 or btemp.max_val >= 70.0)
    vib_nominal = vib is None or vib.latest < 2.00
    curr_nominal = curr is None or curr.latest < 56.0

    is_pass2 = (
        context.pass_type == InvestigationPassType.POST_INSPECTION and insp is not None
    )

    if is_pass2 and insp is not None:
        ir_max_c = float(insp.get("thermal_max_c", 0.0))
        acoustic_score = float(insp.get("acoustic_score", 0.0))
        leak_detected = bool(insp.get("leak_detected", False))

        if fixed_temp_high and ir_max_c < 60.0 and vib_nominal and curr_nominal:
            step = RecommendedNextStep.FLAG_SENSOR_DRIFT
        elif (
            ir_max_c >= 65.0
            or acoustic_score >= 0.65
            or leak_detected
            or not vib_nominal
        ):
            step = RecommendedNextStep.REQUEST_HUMAN_APPROVAL
        else:
            step = RecommendedNextStep.REQUEST_HUMAN_APPROVAL
    elif context.pass_type == InvestigationPassType.INITIAL or insp is None:
        # On Pass 1 (no physical inspection captured yet), NEVER allow the LLM's
        # self-reported confidence to bypass independent rover IR/acoustic verification.
        # Policy Engine falls back to AWAITING_APPROVAL only if the rover is unavailable.
        step = RecommendedNextStep.RECOMMEND_ROVER_INSPECTION
    else:
        step = RecommendedNextStep.REQUEST_HUMAN_APPROVAL

    return report.model_copy(
        update={
            "pass_type": context.pass_type,
            "recommended_next_step": step,
        }
    )

