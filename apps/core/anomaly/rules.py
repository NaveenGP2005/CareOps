"""Pure deterministic anomaly rules (ISO 20816-3:2022 Group 2 Rigid, thermal, leak)."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from careops_schemas import OperatingState, QualityFlag, Severity

ISO_BASELINE_DRIFT_MMS = 0.70
ISO_ZONE_C_MMS = 2.80
ISO_ZONE_D_MMS = 4.50
ISO_REQUIRED_STEADY_TICKS = 3

BEARING_TEMP_WARN_C = 70.0
BEARING_TEMP_CRIT_C = 85.0

LOW_DIRECTION_METRICS: frozenset[str] = frozenset(
    {"diff_pressure_bar", "header_pressure_bar", "flow_lpm", "discharge_pressure_bar"}
)

SEVERITY_RANK: dict[Severity, int] = {
    Severity.SEV_3: 1,
    Severity.SEV_2: 2,
    Severity.SEV_1: 3,
}


@dataclass(frozen=True, slots=True)
class SamplePoint:
    value: float
    operating_state: OperatingState
    quality_flag: QualityFlag
    recorded_at: datetime
    message_id: str | None = None


@dataclass(frozen=True, slots=True)
class AlertCandidate:
    asset_code: str
    sensor_code: str
    metric: str
    value: float
    unit: str
    threshold: float
    rule_id: str
    severity: Severity
    operating_state: OperatingState
    message: str
    source_message_id: str | None
    triggered_at: datetime


def severity_rank(sev: Severity | str) -> int:
    s = sev if isinstance(sev, Severity) else Severity(sev)
    return SEVERITY_RANK[s]


def evaluate_iso_vibration(
    *,
    asset_code: str,
    sensor_code: str,
    unit: str,
    recent_samples: Sequence[SamplePoint],
    baseline_mean: float | None,
) -> AlertCandidate | None:
    """Evaluate ISO 20816-3:2022 Group 2 Rigid ONLY after >=3 consecutive RUNNING_STEADY ticks.

    `recent_samples` must be ordered oldest -> newest (latest sample last).
    Suppresses mechanical alarms completely during `STARTING` and `STOPPING` transients.
    """
    if not recent_samples:
        return None

    latest = recent_samples[-1]
    if latest.quality_flag != QualityFlag.GOOD:
        return None

    if latest.operating_state in (
        OperatingState.STARTING,
        OperatingState.STOPPING,
        OperatingState.OFF,
        OperatingState.MAINTENANCE,
    ):
        return None

    if latest.operating_state == OperatingState.FAULTED:
        if latest.value >= ISO_ZONE_D_MMS:
            return AlertCandidate(
                asset_code=asset_code,
                sensor_code=sensor_code,
                metric="vibration_rms_mms",
                value=latest.value,
                unit=unit,
                threshold=ISO_ZONE_D_MMS,
                rule_id="ASSET_FAULTED_CRITICAL_VIB",
                severity=Severity.SEV_1,
                operating_state=latest.operating_state,
                message=(
                    f"{asset_code} FAULTED with critical vibration "
                    f"{latest.value:.2f} mm/s RMS (>= {ISO_ZONE_D_MMS:.2f})."
                ),
                source_message_id=latest.message_id,
                triggered_at=latest.recorded_at,
            )
        return None

    if len(recent_samples) < ISO_REQUIRED_STEADY_TICKS:
        return None

    tail = recent_samples[-ISO_REQUIRED_STEADY_TICKS:]
    if not all(
        s.operating_state == OperatingState.RUNNING_STEADY and s.quality_flag == QualityFlag.GOOD
        for s in tail
    ):
        return None

    if latest.value >= ISO_ZONE_D_MMS:
        return AlertCandidate(
            asset_code=asset_code,
            sensor_code=sensor_code,
            metric="vibration_rms_mms",
            value=latest.value,
            unit=unit,
            threshold=ISO_ZONE_D_MMS,
            rule_id="ISO_20816_3_ZONE_D",
            severity=Severity.SEV_1,
            operating_state=latest.operating_state,
            message=(
                f"{asset_code} vibration {latest.value:.2f} mm/s RMS breached "
                f"ISO 20816-3 Zone D ({ISO_ZONE_D_MMS:.2f} mm/s)."
            ),
            source_message_id=latest.message_id,
            triggered_at=latest.recorded_at,
        )

    if latest.value >= ISO_ZONE_C_MMS:
        return AlertCandidate(
            asset_code=asset_code,
            sensor_code=sensor_code,
            metric="vibration_rms_mms",
            value=latest.value,
            unit=unit,
            threshold=ISO_ZONE_C_MMS,
            rule_id="ISO_20816_3_ZONE_C",
            severity=Severity.SEV_2,
            operating_state=latest.operating_state,
            message=(
                f"{asset_code} vibration {latest.value:.2f} mm/s RMS breached "
                f"ISO 20816-3 Zone C ({ISO_ZONE_C_MMS:.2f} mm/s)."
            ),
            source_message_id=latest.message_id,
            triggered_at=latest.recorded_at,
        )

    if baseline_mean is not None and (latest.value - baseline_mean) >= ISO_BASELINE_DRIFT_MMS:
        return AlertCandidate(
            asset_code=asset_code,
            sensor_code=sensor_code,
            metric="vibration_rms_mms",
            value=latest.value,
            unit=unit,
            threshold=round(baseline_mean + ISO_BASELINE_DRIFT_MMS, 3),
            rule_id="ISO_20816_3_CRITERION_II",
            severity=Severity.SEV_3,
            operating_state=latest.operating_state,
            message=(
                f"{asset_code} vibration drifted +{latest.value - baseline_mean:.2f} mm/s RMS "
                f"above baseline ({baseline_mean:.2f} mm/s; Criterion II)."
            ),
            source_message_id=latest.message_id,
            triggered_at=latest.recorded_at,
        )

    return None


def evaluate_bearing_thermal(
    *,
    asset_code: str,
    sensor_code: str,
    unit: str,
    sample: SamplePoint,
) -> AlertCandidate | None:
    """Labeled simulator bearing housing thermal rules (below API 610 93°C cap)."""
    if sample.quality_flag != QualityFlag.GOOD:
        return None
    if sample.value >= BEARING_TEMP_CRIT_C:
        return AlertCandidate(
            asset_code=asset_code,
            sensor_code=sensor_code,
            metric="bearing_temp_c",
            value=sample.value,
            unit=unit,
            threshold=BEARING_TEMP_CRIT_C,
            rule_id="THERMAL_BEARING_CRIT",
            severity=Severity.SEV_1,
            operating_state=sample.operating_state,
            message=(
                f"{asset_code} bearing housing temp {sample.value:.1f}°C "
                f"reached critical threshold ({BEARING_TEMP_CRIT_C:.1f}°C)."
            ),
            source_message_id=sample.message_id,
            triggered_at=sample.recorded_at,
        )
    if sample.value >= BEARING_TEMP_WARN_C:
        return AlertCandidate(
            asset_code=asset_code,
            sensor_code=sensor_code,
            metric="bearing_temp_c",
            value=sample.value,
            unit=unit,
            threshold=BEARING_TEMP_WARN_C,
            rule_id="THERMAL_BEARING_WARN",
            severity=Severity.SEV_2,
            operating_state=sample.operating_state,
            message=(
                f"{asset_code} bearing housing temp {sample.value:.1f}°C "
                f"exceeded warning threshold ({BEARING_TEMP_WARN_C:.1f}°C)."
            ),
            source_message_id=sample.message_id,
            triggered_at=sample.recorded_at,
        )
    return None


def evaluate_channel_thresholds(
    *,
    asset_code: str,
    sensor_code: str,
    metric: str,
    unit: str,
    recent_samples: Sequence[SamplePoint],
    warn_threshold: float | None,
    crit_threshold: float | None,
    baseline_mean: float | None,
) -> AlertCandidate | None:
    """Dispatch evaluation for any seeded plant-room sensor channel."""
    if not recent_samples:
        return None

    latest = recent_samples[-1]
    if latest.quality_flag != QualityFlag.GOOD:
        return None

    if metric == "operating_state":
        return None

    if metric == "vibration_rms_mms":
        return evaluate_iso_vibration(
            asset_code=asset_code,
            sensor_code=sensor_code,
            unit=unit,
            recent_samples=recent_samples,
            baseline_mean=baseline_mean,
        )

    if metric == "bearing_temp_c":
        return evaluate_bearing_thermal(
            asset_code=asset_code,
            sensor_code=sensor_code,
            unit=unit,
            sample=latest,
        )

    if metric == "floor_leak_state":
        if latest.value >= 1.0:
            return AlertCandidate(
                asset_code=asset_code,
                sensor_code=sensor_code,
                metric=metric,
                value=latest.value,
                unit=unit,
                threshold=1.0,
                rule_id="WATER_LEAK_DETECTED",
                severity=Severity.SEV_1,
                operating_state=latest.operating_state,
                message=f"Water leak detected at {asset_code} ({sensor_code}).",
                source_message_id=latest.message_id,
                triggered_at=latest.recorded_at,
            )
        return None

    if warn_threshold is None and crit_threshold is None:
        return None

    is_low = metric in LOW_DIRECTION_METRICS
    # Filter DP and cooling valve warnings are SEV-3/SEV-2 per Blueprint Section 4.
    if metric in ("filter_dp_pa", "cooling_valve_pct"):
        warn_sev, crit_sev = Severity.SEV_3, Severity.SEV_2
    else:
        warn_sev, crit_sev = Severity.SEV_2, Severity.SEV_1

    if crit_threshold is not None and (
        latest.value <= crit_threshold if is_low else latest.value >= crit_threshold
    ):
        return AlertCandidate(
            asset_code=asset_code,
            sensor_code=sensor_code,
            metric=metric,
            value=latest.value,
            unit=unit,
            threshold=crit_threshold,
            rule_id=f"{metric.upper()}_CRIT",
            severity=crit_sev,
            operating_state=latest.operating_state,
            message=(
                f"{asset_code} {metric} ({latest.value:.2f} {unit}) breached "
                f"critical threshold ({crit_threshold:.2f} {unit})."
            ),
            source_message_id=latest.message_id,
            triggered_at=latest.recorded_at,
        )

    if warn_threshold is not None and (
        latest.value <= warn_threshold if is_low else latest.value >= warn_threshold
    ):
        return AlertCandidate(
            asset_code=asset_code,
            sensor_code=sensor_code,
            metric=metric,
            value=latest.value,
            unit=unit,
            threshold=warn_threshold,
            rule_id=f"{metric.upper()}_WARN",
            severity=warn_sev,
            operating_state=latest.operating_state,
            message=(
                f"{asset_code} {metric} ({latest.value:.2f} {unit}) breached "
                f"warning threshold ({warn_threshold:.2f} {unit})."
            ),
            source_message_id=latest.message_id,
            triggered_at=latest.recorded_at,
        )

    return None

