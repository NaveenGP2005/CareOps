"""Unit tests for backend Robot Policy Gate, priority queue, bridge geofence & safety."""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from pydantic import ValidationError

from apps.core.robot_orchestrator.policy import evaluate_dispatch_policy
from apps.core.robot_orchestrator.queue import InspectionPriorityQueue
from careops_schemas import DataOrigin, InspectionReport, Severity
from robotics.ros2_ws.src.careops_bridge.careops_bridge.geofence import GeofenceAllowlist
from robotics.ros2_ws.src.careops_bridge.careops_bridge.safety import (
    clamp_linear_velocity,
    evaluate_safety,
)

GEOFENCE_YAML = (
    Path(__file__).resolve().parents[2]
    / "robotics"
    / "ros2_ws"
    / "src"
    / "careops_nav"
    / "config"
    / "geofence_allowlist.yaml"
)


def test_geofence_rejects_outside_bounds_in_policy_and_bridge() -> None:
    now = datetime.now(UTC)
    # Valid CHW-PUMP-01 waypoint passes both backend policy gate and careops_bridge.
    good_wp = {"x": 4.2, "y": 2.1, "yaw": 1.57, "frame_id": "map"}
    dec_ok = evaluate_dispatch_policy(
        robot_status="DOCKED",
        battery_pct=90.0,
        e_stop_active=False,
        last_heartbeat_at=now,
        waypoint=good_wp,
        policy_decision_id="pol_ok",
        geofence_path=GEOFENCE_YAML,
    )
    assert dec_ok.allowed is True
    assert dec_ok.zone_code == "ROOM_MECH_A"

    gf = GeofenceAllowlist.from_yaml(GEOFENCE_YAML)
    assert gf.check_waypoint(x=4.2, y=2.1, frame_id="map") == (True, "ROOM_MECH_A")

    # Out-of-geofence waypoint (restricted top-right outside plant room) rejected by both.
    bad_wp = {"x": 18.0, "y": 11.5, "yaw": 0.0, "frame_id": "map"}
    dec_bad = evaluate_dispatch_policy(
        robot_status="DOCKED",
        battery_pct=90.0,
        e_stop_active=False,
        last_heartbeat_at=now,
        waypoint=bad_wp,
        policy_decision_id="pol_bad",
        geofence_path=GEOFENCE_YAML,
    )
    assert dec_bad.allowed is False
    assert "geofence" in dec_bad.reason.lower()
    allowed_br, _ = gf.check_waypoint(x=18.0, y=11.5, frame_id="map")
    assert allowed_br is False


def test_low_battery_stale_heartbeat_and_estop_block_dispatch_and_abort() -> None:
    now = datetime.now(UTC)
    wp = {"x": 4.2, "y": 2.1, "frame_id": "map"}

    # Dispatch denied below 25%
    d_low = evaluate_dispatch_policy(
        robot_status="DOCKED",
        battery_pct=24.9,
        e_stop_active=False,
        last_heartbeat_at=now,
        waypoint=wp,
        policy_decision_id="pol_low",
        geofence_path=GEOFENCE_YAML,
    )
    assert d_low.allowed is False and "battery" in d_low.reason.lower()

    # Dispatch denied on active e_stop
    d_estop = evaluate_dispatch_policy(
        robot_status="DOCKED",
        battery_pct=95.0,
        e_stop_active=True,
        last_heartbeat_at=now,
        waypoint=wp,
        policy_decision_id="pol_estop",
        geofence_path=GEOFENCE_YAML,
    )
    assert d_estop.allowed is False and "e-stop" in d_estop.reason.lower()

    # Dispatch denied on stale heartbeat
    d_stale = evaluate_dispatch_policy(
        robot_status="DOCKED",
        battery_pct=95.0,
        e_stop_active=False,
        last_heartbeat_at=now - timedelta(seconds=60),
        waypoint=wp,
        policy_decision_id="pol_stale",
        geofence_path=GEOFENCE_YAML,
    )
    assert d_stale.allowed is False and "stale" in d_stale.reason.lower()

    # Mid-task safety abort below 20%
    s_low = evaluate_safety(battery_pct=19.5, e_stop_active=False)
    assert not s_low.ok and s_low.return_to_dock is True and s_low.zero_velocity is True

    # Mid-task E-Stop halts immediately without dock return
    s_estop = evaluate_safety(battery_pct=90.0, e_stop_active=True)
    assert not s_estop.ok and s_estop.zero_velocity is True and s_estop.return_to_dock is False

    # Velocity clamp enforces <= 0.50 m/s
    assert clamp_linear_velocity(1.8) == 0.50
    assert clamp_linear_velocity(-1.8) == -0.50


def test_sev1_preempts_queued_sev3() -> None:
    q = InspectionPriorityQueue()
    t0 = datetime.now(UTC)
    inc_low = uuid4()
    inc_high = uuid4()
    q.push(
        incident_id=inc_low,
        asset_code="AHU-OT-01",
        severity=Severity.SEV_3,
        enqueued_at=t0,
    )
    q.push(
        incident_id=inc_high,
        asset_code="CHW-PUMP-01",
        severity=Severity.SEV_1,
        enqueued_at=t0 + timedelta(seconds=5),
    )
    first = q.pop_next()
    second = q.pop_next()
    assert first is not None and first.incident_id == inc_high
    assert second is not None and second.incident_id == inc_low


def test_inspection_report_requires_data_origin() -> None:
    payload = {
        "report_id": "insp_test1",
        "robot_task_id": str(uuid4()),
        "incident_id": str(uuid4()),
        "data_origin": DataOrigin.SIMULATED_ROBOT.value,
        "captured_at": datetime.now(UTC).isoformat(),
        "pose_error_m": 0.08,
        "thermal_max_c": 52.0,
        "thermal_ambient_c": 30.0,
        "thermal_delta_c": 22.0,
        "thermal_anomaly_class": "NORMAL",
        "acoustic_anomaly_score": 0.14,
        "acoustic_model_source": "DETERMINISTIC_SPECTRAL_FALLBACK",
        "leak_visual_detected": False,
    }
    valid = InspectionReport.model_validate(payload)
    assert valid.data_origin == DataOrigin.SIMULATED_ROBOT

    missing = dict(payload)
    missing.pop("data_origin")
    with pytest.raises(ValidationError):
        InspectionReport.model_validate(missing)


def test_docked_rover_with_sufficient_battery_passes_dispatch_policy() -> None:
    now = datetime.now(UTC)
    wp = {"x": 4.2, "y": 2.1, "yaw": 1.57, "frame_id": "map"}
    dec = evaluate_dispatch_policy(
        robot_status="DOCKED",
        battery_pct=25.0,
        e_stop_active=False,
        last_heartbeat_at=now,
        waypoint=wp,
        policy_decision_id="pol_docked_25",
        geofence_path=GEOFENCE_YAML,
    )
    assert dec.allowed is True
    assert dec.zone_code == "ROOM_MECH_A"

