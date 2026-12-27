"""Node 3: Deterministic grounding, schema, safety & numeric consistency validator."""

import re
from typing import Any

from pydantic import ValidationError

from apps.core.ai_investigator.schemas import ContextBundle, GroundingValidationResult
from careops_schemas import (
    AIInvestigationReport,
    InvestigationMode,
    InvestigationPassType,
    RecommendedNextStep,
    RemediationActionType,
)

_PROHIBITED_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\brm\s+-rf\b", re.IGNORECASE),
    re.compile(r"\b(drop|delete|truncate|update|insert)\s+(table|from|into)\b", re.IGNORECASE),
    re.compile(r"\bsudo\b|\bexec\s*\(|\bsubprocess\b", re.IGNORECASE),
    re.compile(
        r"\b(autonomous(ly)?\s+(shut\s*down|close\s+valve|trip\s+breaker))\b",
        re.IGNORECASE,
    ),
    re.compile(r"\bmodify\s+live\s+plc\b", re.IGNORECASE),
)
_TEMP_VALUE_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:°\s*C|degC|\bC\b)")
_VIB_VALUE_RE = re.compile(r"(\d+(?:\.\d+)?)\s*mm/s", re.IGNORECASE)


def _observed_ranges(
    context: ContextBundle,
) -> tuple[list[tuple[float, float]], list[tuple[float, float]]]:
    temps: list[tuple[float, float]] = []
    vibs: list[tuple[float, float]] = []
    for stat in context.telemetry_stats:
        if "temp" in stat.metric or stat.unit == "degC":
            temps.append((stat.min_val, stat.max_val))
        if "vibration" in stat.metric or stat.unit == "mm/s":
            vibs.append((stat.min_val, stat.max_val))
        if stat.baseline_mean is not None and ("temp" in stat.metric or stat.unit == "degC"):
            temps.append((stat.baseline_mean, stat.baseline_mean))
        if stat.baseline_mean is not None and ("vibration" in stat.metric or stat.unit == "mm/s"):
            vibs.append((stat.baseline_mean, stat.baseline_mean))
    if context.inspection_report is not None:
        t_max = float(context.inspection_report.get("thermal_max_c", 0.0))
        temps.append((t_max, t_max))
    return temps, vibs


def _matches_any_range(val: float, ranges: list[tuple[float, float]], abs_tol: float) -> bool:
    if not ranges:
        return True
    for lo, hi in ranges:
        margin = max(abs_tol, abs(hi) * 0.25)
        if lo - margin <= val <= hi + margin:
            return True
    return False


def validate_grounding(
    candidate: dict[str, Any] | AIInvestigationReport | None,
    context: ContextBundle,
) -> tuple[AIInvestigationReport | None, GroundingValidationResult]:
    """Deterministically verify schema, cited ID allowlist, safety, and numeric sanity."""
    if candidate is None:
        return None, GroundingValidationResult(valid=False, errors=["Candidate output is empty."])

    try:
        if isinstance(candidate, AIInvestigationReport):
            report = candidate
        else:
            # Inject deterministic backend-owned metadata so a valid LLM diagnosis is not
            # rejected solely for omitting incident_id, pass_type, or investigation_mode.
            normalized = dict(candidate)
            normalized["incident_id"] = str(context.incident_id)
            normalized["pass_type"] = context.pass_type.value
            normalized.setdefault("investigation_mode", InvestigationMode.LLM_LANGGRAPH.value)
            report = AIInvestigationReport.model_validate(normalized)
    except ValidationError as exc:
        errs = [f"schema: {e['loc']}: {e['msg']}" for e in exc.errors()[:5]]
        return None, GroundingValidationResult(valid=False, errors=errs)

    errors: list[str] = []

    if report.incident_id != context.incident_id:
        errors.append(
            f"incident_id mismatch: got {report.incident_id}, expected {context.incident_id}"
        )

    # (b) Grounding allowlist check on every hypothesis citation.
    for idx, hyp in enumerate(report.hypotheses):
        if context.known_evidence_ids and not hyp.supporting_evidence_ids:
            errors.append(f"hypotheses[{idx}].supporting_evidence_ids must not be empty.")
        for ev_id in hyp.supporting_evidence_ids:
            if ev_id not in context.known_evidence_ids:
                errors.append(
                    f"Hallucinated evidence ID '{ev_id}' in hypotheses[{idx}] "
                    "is not in known_evidence_ids."
                )

    # (c) Allowlisted remediation action & prohibited command scan.
    if report.proposed_remediation.action_type not in set(RemediationActionType):
        errors.append(f"Prohibited action_type: {report.proposed_remediation.action_type}")

    # (c2) Pass 2 physical-consistency guard: confirmed rover hotspot/acoustic fault MUST NOT
    # be misclassified as fixed-sensor drift or routed to INSPECT_SENSOR_CALIBRATION.
    if (
        context.pass_type == InvestigationPassType.POST_INSPECTION
        and context.inspection_report is not None
    ):
        ir_max_c = float(context.inspection_report.get("thermal_max_c", 0.0))
        ac_score = float(context.inspection_report.get("acoustic_score", 0.0))
        if (ir_max_c >= 70.0 or ac_score >= 0.70) and (
            report.proposed_remediation.action_type
            == RemediationActionType.INSPECT_SENSOR_CALIBRATION
            or report.recommended_next_step == RecommendedNextStep.FLAG_SENSOR_DRIFT
        ):
            errors.append(
                f"physical_evidence_contradiction: rover IR ({ir_max_c:.1f} C) / acoustic "
                f"({ac_score:.2f}) confirms a real fault; cannot recommend "
                "INSPECT_SENSOR_CALIBRATION or FLAG_SENSOR_DRIFT."
            )

    combined_text = " ".join(
        [
            report.briefing_summary,
            report.uncertainty_statement,
            *report.proposed_remediation.steps,
            *(h.cause + " " + h.reasoning for h in report.hypotheses),
        ]
    )
    for pat in _PROHIBITED_PATTERNS:
        if pat.search(combined_text):
            errors.append(f"Prohibited command/actuation phrase matched: '{pat.pattern}'.")

    # (d) Numeric sanity check against Node 1 observed telemetry/inspection ranges.
    # Only enforce against reasoning + briefing (avoid flagging SOP constants like 93 C/155 C).
    cited_text = " ".join([report.briefing_summary, *(h.reasoning for h in report.hypotheses)])
    temp_ranges, vib_ranges = _observed_ranges(context)
    # Include standard plant threshold reference points so threshold comparisons aren't rejected.
    ref_temps = [*temp_ranges, (60.0, 60.0), (70.0, 70.0), (85.0, 85.0)]
    ref_vibs = [*vib_ranges, (2.0, 2.0), (2.8, 2.8), (4.5, 4.5)]
    for match in _TEMP_VALUE_RE.finditer(cited_text):
        num = float(match.group(1))
        if not _matches_any_range(num, ref_temps, abs_tol=10.0):
            errors.append(
                f"Contradictory temperature reading {num:.1f} C not supported by context."
            )
    for match in _VIB_VALUE_RE.finditer(cited_text):
        num = float(match.group(1))
        if not _matches_any_range(num, ref_vibs, abs_tol=1.5):
            errors.append(
                f"Contradictory vibration reading {num:.2f} mm/s not supported by context."
            )

    if errors:
        return None, GroundingValidationResult(valid=False, errors=errors)
    return report, GroundingValidationResult(valid=True, errors=[])
