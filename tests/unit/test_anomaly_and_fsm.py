"""Unit tests for ISO 20816-3 rules, transient suppression, Incident FSM & Recovery Gate."""

from datetime import UTC, datetime, timedelta

import pytest

from apps.core.anomaly.rules import (
    SamplePoint,
    evaluate_bearing_thermal,
    evaluate_iso_vibration,
)
from apps.core.incidents.errors import IllegalTransitionError
from apps.core.incidents.recovery import RecoveryTick, evaluate_recovery_samples
from apps.core.incidents.state_machine import (
    ALLOWED_TRANSITIONS,
    TERMINAL_STATES,
    validate_transition,
)
from careops_schemas import IncidentState, OperatingState, QualityFlag, Severity

_T0 = datetime(2026, 12, 26, 10, 0, 0, tzinfo=UTC)


def _samples(values: list[float], state: OperatingState = OperatingState.RUNNING_STEADY):
    return [
        SamplePoint(
            value=v,
            operating_state=state,
            quality_flag=QualityFlag.GOOD,
            recorded_at=_T0 + timedelta(seconds=5 * idx),
            message_id=f"m_{idx}",
        )
        for idx, v in enumerate(values)
    ]


def test_iso_20816_requires_3_consecutive_running_steady_ticks() -> None:
    # Only 2 ticks -> suppressed
    assert (
        evaluate_iso_vibration(
            asset_code="CHW-PUMP-01",
            sensor_code="SENS-CHW01-VIB-DE",
            unit="mm/s",
            recent_samples=_samples([3.2, 3.4]),
            baseline_mean=1.15,
        )
        is None
    )

    # 3 ticks with mixed STARTING -> suppressed
    mixed = _samples([3.2, 3.4, 3.6])
    mixed[1] = SamplePoint(
        value=3.4,
        operating_state=OperatingState.STARTING,
        quality_flag=QualityFlag.GOOD,
        recorded_at=_T0 + timedelta(seconds=5),
        message_id="m_1",
    )
    assert (
        evaluate_iso_vibration(
            asset_code="CHW-PUMP-01",
            sensor_code="SENS-CHW01-VIB-DE",
            unit="mm/s",
            recent_samples=mixed,
            baseline_mean=1.15,
        )
        is None
    )

    # Criterion II: baseline drift >= 0.70 -> SEV-3
    crit_ii = evaluate_iso_vibration(
        asset_code="CHW-PUMP-01",
        sensor_code="SENS-CHW01-VIB-DE",
        unit="mm/s",
        recent_samples=_samples([1.6, 1.8, 1.9]),
        baseline_mean=1.15,
    )
    assert crit_ii is not None
    assert crit_ii.rule_id == "ISO_20816_3_CRITERION_II"
    assert crit_ii.severity == Severity.SEV_3

    # Zone C: >= 2.80 -> SEV-2
    zone_c = evaluate_iso_vibration(
        asset_code="CHW-PUMP-01",
        sensor_code="SENS-CHW01-VIB-DE",
        unit="mm/s",
        recent_samples=_samples([2.5, 2.7, 2.85]),
        baseline_mean=1.15,
    )
    assert zone_c is not None
    assert zone_c.rule_id == "ISO_20816_3_ZONE_C"
    assert zone_c.severity == Severity.SEV_2

    # Zone D: >= 4.50 -> SEV-1
    zone_d = evaluate_iso_vibration(
        asset_code="CHW-PUMP-01",
        sensor_code="SENS-CHW01-VIB-DE",
        unit="mm/s",
        recent_samples=_samples([4.1, 4.4, 4.65]),
        baseline_mean=1.15,
    )
    assert zone_d is not None
    assert zone_d.rule_id == "ISO_20816_3_ZONE_D"
    assert zone_d.severity == Severity.SEV_1


@pytest.mark.parametrize("state", [OperatingState.STARTING, OperatingState.STOPPING])
def test_starting_and_stopping_transients_are_suppressed(state: OperatingState) -> None:
    alert = evaluate_iso_vibration(
        asset_code="CHW-PUMP-01",
        sensor_code="SENS-CHW01-VIB-DE",
        unit="mm/s",
        recent_samples=_samples([4.2, 4.5, 4.8], state=state),
        baseline_mean=1.15,
    )
    assert alert is None


def test_bearing_thermal_rules() -> None:
    warn = evaluate_bearing_thermal(
        asset_code="CHW-PUMP-01",
        sensor_code="SENS-CHW01-BRG-TEMP",
        unit="degC",
        sample=_samples([71.2])[0],
    )
    assert warn is not None and warn.severity == Severity.SEV_2

    crit = evaluate_bearing_thermal(
        asset_code="CHW-PUMP-01",
        sensor_code="SENS-CHW01-BRG-TEMP",
        unit="degC",
        sample=_samples([86.0])[0],
    )
    assert crit is not None and crit.severity == Severity.SEV_1


def test_incident_state_machine_exhaustively() -> None:
    all_states = list(IncidentState)
    for src in all_states:
        allowed = ALLOWED_TRANSITIONS[src]
        for dst in all_states:
            if dst in allowed:
                validate_transition(src, dst)
            else:
                with pytest.raises(IllegalTransitionError):
                    validate_transition(src, dst)

    for terminal in TERMINAL_STATES:
        assert ALLOWED_TRANSITIONS[terminal] == frozenset()


def _tick(idx: int, vib: float, temp: float, good: bool = True) -> RecoveryTick:
    return RecoveryTick(
        recorded_at=_T0 + timedelta(seconds=5 * idx),
        vibration_rms_mms=vib,
        bearing_temp_c=temp,
        all_readings_good=good,
    )


def test_recovery_gate_blocks_premature_resets_and_reverts_after_3_windows() -> None:
    # 11 clean ticks (short of 12) -> blocked
    short = [_tick(i, 1.2, 52.0) for i in range(11)]
    r_short = evaluate_recovery_samples(short, human_signoff_by="eng_anita")
    assert r_short.verified is False
    assert r_short.consecutive_good_readings == 11

    # 12 clean ticks without human sign-off -> blocked
    r_no_signoff = evaluate_recovery_samples(
        [_tick(i, 1.2, 52.0) for i in range(12)],
        human_signoff_by=None,
    )
    assert r_no_signoff.verified is False

    # Mid-window spike resets counter to 0 (then 3 clean ticks after spike)
    spike_seq = (
        [_tick(i, 1.2, 52.0) for i in range(5)]
        + [_tick(5, 2.4, 54.0)]
        + [_tick(i, 1.2, 52.0) for i in range(6, 9)]
    )
    r_spike = evaluate_recovery_samples(spike_seq, human_signoff_by="eng_anita")
    assert r_spike.verified is False
    assert r_spike.consecutive_good_readings == 3
    assert r_spike.failed_window_count == 1

    # 3 failed windows -> should_revert=True
    three_fails = [
        _tick(0, 1.2, 52.0),
        _tick(1, 2.5, 55.0),
        _tick(2, 1.2, 52.0),
        _tick(3, 1.2, 62.0),
        _tick(4, 1.2, 52.0),
        _tick(5, 1.2, 52.0, good=False),
    ]
    r_revert = evaluate_recovery_samples(three_fails, human_signoff_by="eng_anita")
    assert r_revert.failed_window_count == 3
    assert r_revert.should_revert is True
    assert r_revert.verified is False

    # 12 consecutive clean ticks + human sign-off -> verified=True
    r_ok = evaluate_recovery_samples(
        [_tick(i, 1.18, 51.5) for i in range(12)],
        human_signoff_by="eng_anita",
    )
    assert r_ok.verified is True
    assert r_ok.consecutive_good_readings == 12
    assert r_ok.should_revert is False

