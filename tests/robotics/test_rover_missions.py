"""Headless ROS 2 Jazzy rover mission tests (real kinematics + FOV thermal sensor)."""

import json
import math
import threading
import time
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from careops_bridge.geofence import GeofenceAllowlist
from careops_bridge.kinematics import DT_SEC
from careops_bridge.node import RoverMissionController
from careops_bridge.planner import OccupancyGridPlanner
from careops_bridge.thermal_sensor_node import ThermalSensorModel

MAP_YAML = Path("/workspace/robotics/ros2_ws/src/careops_sim/maps/plant_room.yaml")
GEOFENCE_YAML = Path("/workspace/robotics/ros2_ws/src/careops_nav/config/geofence_allowlist.yaml")


def _make_controller(
    tmp_path: Path,
    *,
    time_scale: float = 10.0,
    thermal_obs_fn=None,
):
    published: list[tuple[str, dict]] = []
    velocities: list[tuple[float, float]] = []

    def _pub(topic: str, payload: dict, qos: int = 1, retain: bool = False) -> None:  # noqa: ARG001
        published.append((topic, payload))

    def _vel(vx: float, wz: float) -> None:
        velocities.append((vx, wz))

    default_thermal = thermal_obs_fn or (
        lambda _x, _y, _yaw: {
            "data_origin": "SIMULATED_ROBOT",
            "in_fov": True,
            "visible_asset": "CHW-PUMP-01",
            "thermal_ambient_c": 30.0,
            "thermal_max_c": 77.4,
            "vibration_rms_mms": 3.8,
            "leak_detected": False,
        }
    )

    ctrl = RoverMissionController(
        hospital_id="hosp_blr_sim_01",
        robot_code="ROVER-01",
        geofence=GeofenceAllowlist.from_yaml(GEOFENCE_YAML),
        planner=OccupancyGridPlanner.from_map_yaml(MAP_YAML),
        artifact_root=tmp_path / "artifacts",
        publish_fn=_pub,
        cmd_vel_fn=_vel,
        thermal_obs_fn=default_thermal,
        time_scale=time_scale,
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
        },
        step_sleep_sec=0.0,
    )
    assert res["accepted"] is False
    assert any(p[1].get("status") == "GEOFENCE_REJECTED" for p in published)


def test_nominal_mission_uses_real_kinematics_and_redocks(tmp_path: Path) -> None:
    scale = 10.0
    ctrl, published, velocities = _make_controller(tmp_path, time_scale=scale)
    inc_id = str(uuid4())
    task_id = str(uuid4())
    pose_history: list[tuple[float, float, float]] = []
    cmd = {
        "command_type": "INSPECT",
        "robot_task_id": task_id,
        "incident_id": inc_id,
        "target_asset_id": "CHW-PUMP-01",
        "waypoint": {"x": 4.2, "y": 2.1, "yaw": 1.57, "frame_id": "map"},
    }
    out = ctrl.execute_mission(cmd, step_sleep_sec=0.0, pose_history=pose_history)

    assert out["completed"] is True
    assert out["pose_error_m"] < 0.25
    assert ctrl.status == "DOCKED"
    assert math.hypot(ctrl.x - 0.5, ctrl.y - 0.5) < 0.25
    assert all(abs(vx) <= 0.50 for vx, _ in velocities)

    # Prove continuous velocity integration (zero single-step teleportation jumps)
    assert len(pose_history) >= 5
    max_step_m = 0.50 * DT_SEC * scale + 1e-4
    for (x0, y0, _), (x1, y1, _) in zip(pose_history, pose_history[1:], strict=False):
        assert math.hypot(x1 - x0, y1 - y0) <= max_step_m

    reports = [p[1] for p in published if p[0].endswith("/reports")]
    assert len(reports) == 1
    assert reports[0]["data_origin"] == "SIMULATED_ROBOT"
    assert reports[0]["thermal_max_c"] == 77.4
    assert (tmp_path / "artifacts" / inc_id / "thermal.png").exists()
    assert (tmp_path / "artifacts" / inc_id / "rgb.png").exists()
    assert "_local_files" not in json.dumps(reports[0])


def test_dynamic_obstacle_replans_and_blocked_corridor_aborts(tmp_path: Path) -> None:
    ctrl, _published, _ = _make_controller(tmp_path)
    p_base = ctrl.planner.plan((0.5, 0.5), (4.2, 2.1))
    assert p_base is not None
    ctrl.planner.add_dynamic_obstacle(2.4, 1.4, radius_m=0.55)
    p_replan = ctrl.planner.plan((0.5, 0.5), (4.2, 2.1))
    assert p_replan is not None and p_replan != p_base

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


def test_low_battery_and_mid_corridor_estop_freeze_odom(tmp_path: Path) -> None:
    ctrl, _, velocities = _make_controller(tmp_path, time_scale=2.0)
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
    assert res_low["final_status"] == "SAFE_HALTED"
    assert ctrl.status == "SAFE_HALTED"
    assert velocities[-1] == (0.0, 0.0)

    # Start real kinematic navigation then trigger E-Stop mid-corridor -> freezes pose & cmd_vel=0
    ctrl.battery_pct = 90.0
    ctrl.e_stop_active = False
    ctrl.status = "DOCKED"
    t = threading.Thread(
        target=ctrl.execute_mission,
        args=(
            {
                "command_type": "INSPECT",
                "robot_task_id": str(uuid4()),
                "incident_id": str(uuid4()),
                "target_asset_id": "CHW-PUMP-01",
                "waypoint": {"x": 4.2, "y": 2.1, "yaw": 1.57, "frame_id": "map"},
            },
        ),
        kwargs={"step_sleep_sec": 0.01},
        daemon=True,
    )
    t.start()
    time.sleep(0.15)
    ctrl.set_estop(True)
    frozen_x, frozen_y = ctrl.x, ctrl.y
    t.join(timeout=2.0)
    assert ctrl.status == "SAFE_HALTED"
    assert velocities[-1] == (0.0, 0.0)
    assert math.hypot(ctrl.x - frozen_x, ctrl.y - frozen_y) <= 0.15
    assert math.hypot(ctrl.x - 4.2, ctrl.y - 2.1) > 0.5  # Halted well before target


def test_duplicate_task_deduplicated_and_busy_task_rejected(tmp_path: Path) -> None:
    ctrl, _published, _ = _make_controller(tmp_path)
    started = threading.Event()
    release = threading.Event()
    exec_count = 0
    exec_lock = threading.Lock()

    def _slow_exec(cmd: dict, *, step_sleep_sec: float | None = None) -> dict:  # noqa: ARG001
        nonlocal exec_count
        with exec_lock:
            exec_count += 1
        started.set()
        release.wait(timeout=3.0)
        with ctrl._lock:
            ctrl.active_task = None
            ctrl.status = "DOCKED"
        return {"completed": True}

    task_a = str(uuid4())
    cmd_a = {
        "command_type": "INSPECT",
        "robot_task_id": task_a,
        "incident_id": str(uuid4()),
        "target_asset_id": "CHW-PUMP-01",
        "waypoint": {"x": 4.2, "y": 2.1, "frame_id": "map"},
    }
    cmd_b = {**cmd_a, "robot_task_id": str(uuid4())}

    with patch.object(ctrl, "execute_mission", side_effect=_slow_exec):
        r1 = ctrl.handle_command(cmd_a, step_sleep_sec=0.0)
        assert r1["accepted"] is True
        assert started.wait(timeout=2.0)

        r_dup = ctrl.handle_command(cmd_a, step_sleep_sec=0.0)
        assert r_dup["accepted"] is True
        assert r_dup.get("deduplicated") is True

        r_busy = ctrl.handle_command(cmd_b, step_sleep_sec=0.0)
        assert r_busy["accepted"] is False
        assert r_busy["reason"] == "BUSY_MISSION_ACTIVE"

        release.set()
        time.sleep(0.1)

    assert exec_count == 1


def test_failed_return_to_dock_never_reports_docked(tmp_path: Path) -> None:
    ctrl, published, _ = _make_controller(tmp_path)
    ctrl.x, ctrl.y = 15.0, 2.8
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
    assert res["final_status"] == "RETURN_FAILED"
    assert ctrl.status == "RETURN_FAILED"
    assert ctrl.status != "DOCKED"
    assert any(p[1].get("status") == "RETURN_FAILED" for p in published)


def test_thermal_sensor_fov_range_and_noise() -> None:
    sensor = ThermalSensorModel(seed=42)
    emitters = [
        {
            "asset_code": "CHW-PUMP-01",
            "x": 4.2,
            "y": 2.9,
            "true_temp_c": 77.4,
            "vibration_rms_mms": 3.8,
            "leak_detected": False,
        }
    ]

    # At Charging Dock (out of range ~4.4 m) -> ambient temperature only
    obs_dock = sensor.observe(
        pose_x=0.5, pose_y=0.5, pose_yaw=0.0, emitters=emitters, ambient_c=30.0
    )
    assert obs_dock["in_fov"] is False
    assert obs_dock["visible_asset"] is None
    assert 27.0 <= obs_dock["thermal_max_c"] <= 33.0

    # At CHW-PUMP-01 waypoint facing AWAY (yaw=-1.57) -> out of FOV -> ambient only
    obs_away = sensor.observe(
        pose_x=4.2, pose_y=2.1, pose_yaw=-1.57, emitters=emitters, ambient_c=30.0
    )
    assert obs_away["in_fov"] is False
    assert 27.0 <= obs_away["thermal_max_c"] <= 33.0

    # At CHW-PUMP-01 waypoint facing ASSET (yaw=+1.57, dist=0.8 m) -> detects hotspot + noise
    obs_aimed = sensor.observe(
        pose_x=4.2, pose_y=2.1, pose_yaw=1.57, emitters=emitters, ambient_c=30.0
    )
    assert obs_aimed["in_fov"] is True
    assert obs_aimed["visible_asset"] == "CHW-PUMP-01"
    assert 74.5 <= obs_aimed["thermal_max_c"] <= 80.5
