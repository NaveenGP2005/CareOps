"""Headless ROS 2 Jazzy rover mission tests executed inside `careops-rover`."""

import json
import math
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from careops_bridge.geofence import GeofenceAllowlist
from careops_bridge.node import RoverMissionController
from careops_bridge.planner import OccupancyGridPlanner

MAP_YAML = Path("/workspace/robotics/ros2_ws/src/careops_sim/maps/plant_room.yaml")
GEOFENCE_YAML = Path("/workspace/robotics/ros2_ws/src/careops_nav/config/geofence_allowlist.yaml")


def _make_controller(tmp_path: Path):
    published: list[tuple[str, dict]] = []
    velocities: list[tuple[float, float]] = []

    def _pub(topic: str, payload: dict, qos: int = 1, retain: bool = False) -> None:  # noqa: ARG001
        published.append((topic, payload))

    def _vel(vx: float, wz: float) -> None:
        velocities.append((vx, wz))

    ctrl = RoverMissionController(
        hospital_id="hosp_blr_sim_01",
        robot_code="ROVER-01",
        geofence=GeofenceAllowlist.from_yaml(GEOFENCE_YAML),
        planner=OccupancyGridPlanner.from_map_yaml(MAP_YAML),
        simulator_base_url="http://careops-simulator:8010",
        artifact_root=tmp_path / "artifacts",
        publish_fn=_pub,
        cmd_vel_fn=_vel,
    )
    return ctrl, published, velocities


def test_out_of_geofence_waypoint_rejected(tmp_path: Path) -> None:
    ctrl, published, _ = _make_controller(tmp_path)
    res = ctrl.handle_command(
        {
            "command_type": "INSPECT",
            "robot_task_id": str(uuid4()),
            "incident_id": str(uuid4()),
            "target_asset_id": "INVALID",
            "waypoint": {"x": 20.0, "y": 12.0, "frame_id": "map"},
        }
    )
    assert res["accepted"] is False
    assert any(p[1].get("status") == "GEOFENCE_REJECTED" for p in published)


def test_nominal_mission_reaches_pump_publishes_report_and_redocks(tmp_path: Path) -> None:
    ctrl, published, velocities = _make_controller(tmp_path)
    inc_id = str(uuid4())
    task_id = str(uuid4())
    cmd = {
        "command_type": "INSPECT",
        "robot_task_id": task_id,
        "incident_id": inc_id,
        "target_asset_id": "CHW-PUMP-01",
        "waypoint": {"x": 4.2, "y": 2.1, "yaw": 1.57, "frame_id": "map"},
    }
    mock_phys = {
        "ambient_temp_c": 30.0,
        "true_bearing_temp_c": 77.4,
        "vibration_rms_mms": 3.8,
        "leak_detected": False,
    }
    with patch("careops_bridge.artifacts.fetch_true_physical_state", return_value=mock_phys):
        out = ctrl.execute_mission(cmd, step_sleep_sec=0.0)

    assert out["completed"] is True
    assert out["pose_error_m"] < 0.20
    assert ctrl.status == "DOCKED"
    assert math.hypot(ctrl.x - 0.5, ctrl.y - 0.5) < 0.25
    assert all(abs(vx) <= 0.50 for vx, _ in velocities)

    reports = [p[1] for p in published if p[0].endswith("/reports")]
    assert len(reports) == 1
    assert reports[0]["data_origin"] == "SIMULATED_ROBOT"
    assert reports[0]["thermal_max_c"] == 77.4
    assert (tmp_path / "artifacts" / inc_id / "thermal.png").exists()
    assert (tmp_path / "artifacts" / inc_id / "rgb.png").exists()
    # Ensure report is strictly JSON-serializable without internal keys
    assert "_local_files" not in json.dumps(reports[0])


def test_dynamic_obstacle_replans_and_blocked_corridor_aborts(tmp_path: Path) -> None:
    ctrl, _published, _ = _make_controller(tmp_path)
    # Single tool cart mid-room -> planner still finds detour to CHW-PUMP-01.
    p_base = ctrl.planner.plan((0.5, 0.5), (4.2, 2.1))
    assert p_base is not None
    ctrl.planner.add_dynamic_obstacle(2.4, 1.4, radius_m=0.55)
    p_replan = ctrl.planner.plan((0.5, 0.5), (4.2, 2.1))
    assert p_replan is not None and p_replan != p_base

    # Block entire doorway into ROOM_MECH_B (x=12.0, y in [2.0, 4.5]) -> clean abort.
    ctrl.planner.clear_dynamic_obstacles()
    for y in (2.0, 2.7, 3.4, 4.1, 4.7):
        ctrl.planner.add_dynamic_obstacle(12.0, y, radius_m=0.65)
    res = ctrl.execute_mission(
        {
            "command_type": "INSPECT",
            "robot_task_id": str(uuid4()),
            "incident_id": str(uuid4()),
            "target_asset_id": "AHU-OT-01",
            "waypoint": {"x": 15.0, "y": 2.8, "frame_id": "map"},
        },
        step_sleep_sec=0.0,
    )
    assert res["completed"] is False
    assert res["abort_reason"] == "CORRIDOR_BLOCKED"


def test_low_battery_and_estop_halt_motion_and_abort(tmp_path: Path) -> None:
    ctrl, _, velocities = _make_controller(tmp_path)
    ctrl.battery_pct = 18.0
    res_low = ctrl.execute_mission(
        {
            "command_type": "INSPECT",
            "robot_task_id": str(uuid4()),
            "incident_id": str(uuid4()),
            "target_asset_id": "CHW-PUMP-01",
            "waypoint": {"x": 4.2, "y": 2.1, "frame_id": "map"},
        },
        step_sleep_sec=0.0,
    )
    assert res_low["completed"] is False
    assert "LOW_BATTERY" in str(res_low["abort_reason"])
    assert velocities[-1] == (0.0, 0.0)

    ctrl.battery_pct = 90.0
    ctrl.set_estop(True)
    assert ctrl.e_stop_active is True
    assert ctrl.status == "E_STOP"
    assert velocities[-1] == (0.0, 0.0)
    res_estop = ctrl.execute_mission(
        {
            "command_type": "INSPECT",
            "robot_task_id": str(uuid4()),
            "incident_id": str(uuid4()),
            "target_asset_id": "CHW-PUMP-01",
            "waypoint": {"x": 4.2, "y": 2.1, "frame_id": "map"},
        },
        step_sleep_sec=0.0,
    )
    assert res_estop["completed"] is False
    assert res_estop["abort_reason"] == "E_STOP_ACTIVE"

