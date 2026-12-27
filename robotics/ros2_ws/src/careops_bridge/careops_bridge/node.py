"""ROS 2 Jazzy `careops_bridge` node: 20 Hz diff-drive kinematics, LWT, FOV thermal reports."""

import json
import math
import os
import threading
import time
from collections import OrderedDict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import paho.mqtt.client as mqtt

try:
    import rclpy
    from geometry_msgs.msg import TransformStamped, Twist
    from nav_msgs.msg import Odometry
    from rclpy.node import Node
    from std_msgs.msg import Bool, String
    from tf2_ros import TransformBroadcaster
except ImportError:  # Allows pure-Python unit testing outside ROS 2 container
    rclpy = None  # type: ignore[assignment]
    Node = object  # type: ignore[assignment,misc]
    Twist = None  # type: ignore[assignment]
    Odometry = None  # type: ignore[assignment]
    TransformStamped = None  # type: ignore[assignment]
    TransformBroadcaster = None  # type: ignore[assignment]
    Bool = None  # type: ignore[assignment]
    String = None  # type: ignore[assignment]

from careops_bridge.artifacts import build_inspection_report, load_acoustic_scorer
from careops_bridge.geofence import GeofenceAllowlist
from careops_bridge.kinematics import (
    DT_SEC,
    DifferentialDriveState,
    compute_align_yaw_cmd,
    compute_pursuit_cmd,
)
from careops_bridge.planner import OccupancyGridPlanner
from careops_bridge.safety import clamp_linear_velocity, evaluate_safety

HEARTBEAT_FILE = Path("/tmp/rover_healthy")


class RoverMissionController:
    """Mission engine driven by 20 Hz differential-drive velocity integration (no teleport)."""

    def __init__(
        self,
        *,
        hospital_id: str,
        robot_code: str,
        geofence: GeofenceAllowlist,
        planner: OccupancyGridPlanner,
        artifact_root: Path,
        publish_fn: Any,
        cmd_vel_fn: Any | None = None,
        estop_pub_fn: Any | None = None,
        odom_pub_fn: Any | None = None,
        thermal_obs_fn: Any | None = None,
        acoustic_scorer: Any | None = None,
        time_scale: float = 1.0,
    ) -> None:
        self.hospital_id = hospital_id
        self.robot_code = robot_code
        self.geofence = geofence
        self.planner = planner
        self.artifact_root = artifact_root
        self._publish_fn = publish_fn
        self._cmd_vel_fn = cmd_vel_fn or (lambda _vx, _wz: None)
        self._estop_pub_fn = estop_pub_fn or (lambda _active: None)
        self._odom_pub_fn = odom_pub_fn or (lambda _s: None)
        self._thermal_obs_fn = thermal_obs_fn
        self._acoustic_scorer = acoustic_scorer
        self.time_scale = max(0.1, float(time_scale))

        dock = geofence.dock
        self._drive = DifferentialDriveState(
            x=float(dock["x"]),
            y=float(dock["y"]),
            yaw=float(dock.get("yaw", 0.0)),
        )
        self.battery_pct: float = 96.0
        self.e_stop_active: bool = False
        self.status: str = "DOCKED"
        self.nav2_state: str = "IDLE"
        self.active_task: dict[str, Any] | None = None
        self.cancelled: bool = False
        self.amcl_covariance: float = 0.02
        self._lock = threading.Lock()
        self._max_seen_tasks: int = 256
        self._seen_task_ids: OrderedDict[str, None] = OrderedDict()
        self._latest_thermal_obs: dict[str, Any] = {
            "data_origin": "SIMULATED_ROBOT",
            "in_fov": False,
            "visible_asset": None,
            "thermal_ambient_c": 30.0,
            "thermal_max_c": 30.0,
            "vibration_rms_mms": 1.15,
            "leak_detected": False,
        }
        self._last_pose_pub_ts: float = 0.0

    # Expose x/y/yaw properties backed strictly by integrated DifferentialDriveState.
    @property
    def x(self) -> float:
        return self._drive.x

    @x.setter
    def x(self, value: float) -> None:
        self._drive.x = float(value)

    @property
    def y(self) -> float:
        return self._drive.y

    @y.setter
    def y(self, value: float) -> None:
        self._drive.y = float(value)

    @property
    def yaw(self) -> float:
        return self._drive.yaw

    @yaw.setter
    def yaw(self, value: float) -> None:
        self._drive.yaw = float(value)

    def update_thermal_observation(self, obs: dict[str, Any]) -> None:
        with self._lock:
            self._latest_thermal_obs = dict(obs)

    def _get_thermal_observation(self) -> dict[str, Any]:
        if self._thermal_obs_fn is not None:
            return dict(self._thermal_obs_fn(self.x, self.y, self.yaw))
        with self._lock:
            return dict(self._latest_thermal_obs)

    def _emit_cmd_vel(self, vx: float, wz: float) -> None:
        self._cmd_vel_fn(clamp_linear_velocity(vx), wz)

    def telemetry_payload(self) -> dict[str, Any]:
        with self._lock:
            active_id = (
                self.active_task.get("robot_task_id") if self.active_task else None
            )
            return {
                "schema_version": "1.0",
                "data_origin": "SIMULATED_ROBOT",
                "hospital_id": self.hospital_id,
                "robot_code": self.robot_code,
                "status": self.status,
                "battery_pct": round(self.battery_pct, 2),
                "e_stop_active": self.e_stop_active,
                "nav2_state": self.nav2_state,
                "pose": {
                    "x": round(self._drive.x, 3),
                    "y": round(self._drive.y, 3),
                    "yaw": round(self._drive.yaw, 3),
                    "frame_id": "map",
                },
                "velocity": {
                    "linear_x": round(self._drive.v, 3),
                    "angular_z": round(self._drive.w, 3),
                },
                "active_task_id": active_id,
                "recorded_at": datetime.now(UTC).isoformat(),
            }

    def publish_telemetry(self) -> None:
        topic = f"careops/v1/{self.hospital_id}/robots/{self.robot_code}/telemetry"
        self._publish_fn(topic, self.telemetry_payload(), qos=1, retain=False)
        self._last_pose_pub_ts = time.monotonic()

    def publish_status(self, status_value: str) -> None:
        topic = f"careops/v1/{self.hospital_id}/robots/{self.robot_code}/status"
        payload = {
            "data_origin": "SIMULATED_ROBOT",
            "robot_code": self.robot_code,
            "status": status_value,
            "recorded_at": datetime.now(UTC).isoformat(),
        }
        self._publish_fn(topic, payload, qos=1, retain=True)

    def set_estop(self, active: bool) -> None:
        with self._lock:
            self.e_stop_active = bool(active)
            self._estop_pub_fn(self.e_stop_active)
            if self.e_stop_active:
                self._drive.halt()
                self._emit_cmd_vel(0.0, 0.0)
                self.status = "E_STOP"
                self.nav2_state = "HALTED_ESTOP"
            elif self.active_task is None:
                self.status = "DOCKED" if self._at_dock() else "IDLE"
                self.nav2_state = "IDLE"
        self.publish_telemetry()

    def _at_dock(self) -> bool:
        d = self.geofence.dock
        return math.hypot(self._drive.x - float(d["x"]), self._drive.y - float(d["y"])) <= 0.25

    def handle_command(
        self,
        cmd: dict[str, Any],
        *,
        step_sleep_sec: float | None = None,
    ) -> dict[str, Any]:
        """Handle command envelope (`INSPECT`, `CANCEL`, `E_STOP`) with strict concurrency guard."""
        ctype = str(cmd.get("command_type", "INSPECT")).upper()
        if ctype == "E_STOP":
            self.set_estop(bool(cmd.get("active", True)))
            return {"accepted": True, "command_type": "E_STOP"}
        if ctype == "CANCEL":
            with self._lock:
                self.cancelled = True
                self._drive.halt()
                self._emit_cmd_vel(0.0, 0.0)
            return {"accepted": True, "command_type": "CANCEL"}

        wp = cmd.get("waypoint") or {}
        gx = float(wp.get("x", -999.0))
        gy = float(wp.get("y", -999.0))
        frame_id = str(wp.get("frame_id", "map"))
        task_id = str(cmd.get("robot_task_id") or "").strip()

        allowed, reason = self.geofence.check_waypoint(x=gx, y=gy, frame_id=frame_id)
        if not allowed:
            with self._lock:
                self.nav2_state = "GEOFENCE_REJECTED"
            self.publish_status("GEOFENCE_REJECTED")
            return {"accepted": False, "reason": reason}

        with self._lock:
            if task_id and task_id in self._seen_task_ids:
                return {
                    "accepted": True,
                    "deduplicated": True,
                    "command_type": "INSPECT",
                    "robot_task_id": task_id,
                }
            if self.active_task is not None:
                return {
                    "accepted": False,
                    "reason": "BUSY_MISSION_ACTIVE",
                    "active_task_id": self.active_task.get("robot_task_id"),
                }

            safety = evaluate_safety(
                battery_pct=self.battery_pct,
                e_stop_active=self.e_stop_active,
                amcl_covariance=self.amcl_covariance,
                low_battery_abort_pct=self.geofence.low_battery_abort_pct,
            )
            if not safety.ok:
                return {"accepted": False, "reason": safety.abort_reason}

            if task_id:
                self._seen_task_ids[task_id] = None
                while len(self._seen_task_ids) > self._max_seen_tasks:
                    self._seen_task_ids.popitem(last=False)

            self.cancelled = False
            self.active_task = cmd
            self.status = "NAVIGATING"
            self.nav2_state = "FOLLOWING_PATH"

        kwargs: dict[str, Any] = {}
        if step_sleep_sec is not None:
            kwargs["step_sleep_sec"] = step_sleep_sec
        threading.Thread(
            target=self.execute_mission,
            args=(cmd,),
            kwargs=kwargs,
            daemon=True,
        ).start()
        return {"accepted": True, "command_type": "INSPECT", "zone": reason}

    def _navigate_to(
        self,
        goal: tuple[float, float],
        *,
        final_yaw: float | None = None,
        step_sleep_sec: float | None = None,
        pose_history: list[tuple[float, float, float]] | None = None,
    ) -> tuple[bool, float, str | None]:
        """Closed-loop 20 Hz pure-pursuit follower integrating `/cmd_vel -> /odom` (no teleport)."""
        with self._lock:
            start = (self._drive.x, self._drive.y)
        path = self.planner.plan(start, goal)
        if path is None:
            with self._lock:
                self._drive.halt()
                self._emit_cmd_vel(0.0, 0.0)
                err = math.hypot(goal[0] - self._drive.x, goal[1] - self._drive.y)
            return False, err, "CORRIDOR_BLOCKED"

        sim_dt = DT_SEC * self.time_scale
        sleep_dt = DT_SEC if step_sleep_sec is None else step_sleep_sec
        max_steps = 2500
        wp_idx = 0
        steps = 0

        while steps < max_steps:
            with self._lock:
                safety = evaluate_safety(
                    battery_pct=self.battery_pct,
                    e_stop_active=self.e_stop_active,
                    cancelled=self.cancelled,
                    amcl_covariance=self.amcl_covariance,
                    low_battery_abort_pct=self.geofence.low_battery_abort_pct,
                )
                if not safety.ok:
                    self._drive.halt()
                    self._emit_cmd_vel(0.0, 0.0)
                    err = math.hypot(goal[0] - self._drive.x, goal[1] - self._drive.y)
                    return False, err, safety.abort_reason

                is_final = wp_idx >= len(path) - 1
                target = goal if is_final else path[wp_idx]
                tol = 0.14 if is_final else 0.35
                cmd_v, cmd_w, dist = compute_pursuit_cmd(
                    self._drive, target, is_final_waypoint=is_final, goal_tol_m=tol
                )
                if dist <= tol:
                    if not is_final:
                        wp_idx += 1
                        continue
                    # Arrived at goal; align heading if requested so FOV sensor aims at asset.
                    if final_yaw is not None:
                        av, aw, yaw_err = compute_align_yaw_cmd(self._drive, final_yaw)
                        if yaw_err > 0.08:
                            self._emit_cmd_vel(av, aw)
                            self._drive.step(av, aw, dt=sim_dt)
                            self._odom_pub_fn(self._drive)
                            if pose_history is not None:
                                pose_history.append(
                                    (self._drive.x, self._drive.y, self._drive.yaw)
                                )
                            steps += 1
                        else:
                            self._drive.halt()
                            self._emit_cmd_vel(0.0, 0.0)
                            break
                    else:
                        self._drive.halt()
                        self._emit_cmd_vel(0.0, 0.0)
                        break
                else:
                    self._emit_cmd_vel(cmd_v, cmd_w)
                    self._drive.step(cmd_v, cmd_w, dt=sim_dt)
                    self.battery_pct = max(
                        0.0,
                        self.battery_pct - (0.008 * abs(self._drive.v) * sim_dt),
                    )
                    self._odom_pub_fn(self._drive)
                    if pose_history is not None:
                        pose_history.append((self._drive.x, self._drive.y, self._drive.yaw))
                    steps += 1

            # 2 Hz MQTT pose updates during active navigation
            if sleep_dt > 0 and (time.monotonic() - self._last_pose_pub_ts) >= 0.5:
                self.publish_telemetry()
            if sleep_dt > 0:
                time.sleep(sleep_dt)

        with self._lock:
            self._drive.halt()
            self._emit_cmd_vel(0.0, 0.0)
            pose_err = math.hypot(goal[0] - self._drive.x, goal[1] - self._drive.y)
        return pose_err < 0.25, pose_err, (None if pose_err < 0.25 else "NAV_TIMEOUT")

    def _return_to_dock_and_finalize(
        self,
        *,
        step_sleep_sec: float | None,
        abort_reason: str | None = None,
    ) -> str:
        """Attempt return to dock and NEVER report `DOCKED` unless arrival is verified."""
        with self._lock:
            estop_now = self.e_stop_active
            dock = (float(self.geofence.dock["x"]), float(self.geofence.dock["y"]))
            dock_yaw = float(self.geofence.dock.get("yaw", 0.0))

        if estop_now:
            with self._lock:
                self._drive.halt()
                self._emit_cmd_vel(0.0, 0.0)
                self.status = "SAFE_HALTED"
                self.nav2_state = f"SAFE_HALTED:{abort_reason or 'E_STOP_ACTIVE'}"
                final_status = self.status
            self.publish_status(final_status)
            return final_status

        with self._lock:
            self.status = "RETURNING_TO_DOCK"
            self.nav2_state = (
                f"RETURNING_AFTER_ABORT:{abort_reason}"
                if abort_reason
                else "RETURNING_TO_DOCK"
            )
        self.publish_telemetry()

        ret_ok, ret_err, ret_abort = self._navigate_to(
            dock, final_yaw=dock_yaw, step_sleep_sec=step_sleep_sec
        )
        with self._lock:
            at_dock = self._at_dock()
            if ret_ok and at_dock:
                self.status = "DOCKED"
                self.nav2_state = "IDLE"
            elif ret_abort in ("E_STOP_ACTIVE", "LOCALIZATION_LOSS", "CANCELLED") or (
                ret_abort is not None and ret_abort.startswith("LOW_BATTERY")
            ):
                self.status = "SAFE_HALTED"
                self.nav2_state = f"SAFE_HALTED:{ret_abort}"
            else:
                self.status = "RETURN_FAILED"
                detail = ret_abort or f"DOCK_POSE_ERROR:{ret_err:.2f}m"
                self.nav2_state = f"RETURN_FAILED:{detail}"
            final_status = self.status

        if final_status in ("RETURN_FAILED", "SAFE_HALTED"):
            self.publish_status(final_status)
        return final_status

    def execute_mission(
        self,
        cmd: dict[str, Any],
        *,
        step_sleep_sec: float | None = None,
        pose_history: list[tuple[float, float, float]] | None = None,
    ) -> dict[str, Any]:
        """Undock -> 20 Hz diff-drive Navigate -> FOV Thermal Inspect -> Verified Return."""
        wp = cmd["waypoint"]
        goal = (float(wp["x"]), float(wp["y"]))
        goal_yaw = float(wp["yaw"]) if "yaw" in wp else None
        task_id = str(cmd.get("robot_task_id") or "").strip()
        try:
            with self._lock:
                self.active_task = cmd
                if task_id and task_id not in self._seen_task_ids:
                    self._seen_task_ids[task_id] = None
                    while len(self._seen_task_ids) > self._max_seen_tasks:
                        self._seen_task_ids.popitem(last=False)
                self.status = "NAVIGATING"
                self.nav2_state = "FOLLOWING_PATH"
            self.publish_telemetry()

            ok, pose_err, abort_reason = self._navigate_to(
                goal,
                final_yaw=goal_yaw,
                step_sleep_sec=step_sleep_sec,
                pose_history=pose_history,
            )
            if not ok:
                self.publish_status(f"TASK_ABORTED:{abort_reason}")
                final_status = self._return_to_dock_and_finalize(
                    step_sleep_sec=0.0 if step_sleep_sec == 0.0 else step_sleep_sec,
                    abort_reason=abort_reason,
                )
                return {
                    "completed": False,
                    "abort_reason": abort_reason,
                    "final_status": final_status,
                }

            # Reached waypoint & aimed camera -> read decoupled /rover/thermal/observation
            with self._lock:
                self.status = "INSPECTING"
                self.nav2_state = "CAPTURING_EVIDENCE"
            self.publish_telemetry()

            thermal_obs = self._get_thermal_observation()
            report = build_inspection_report(
                incident_id=str(cmd["incident_id"]),
                robot_task_id=str(cmd["robot_task_id"]),
                target_asset_id=str(cmd["target_asset_id"]),
                pose_error_m=pose_err,
                thermal_observation=thermal_obs,
                artifact_root=self.artifact_root,
                acoustic_scorer=self._acoustic_scorer,
            )
            report.pop("_local_files", None)
            report_topic = f"careops/v1/{self.hospital_id}/robots/{self.robot_code}/reports"
            self._publish_fn(report_topic, report, qos=1, retain=False)

            final_status = self._return_to_dock_and_finalize(step_sleep_sec=step_sleep_sec)
            return {
                "completed": True,
                "report": report,
                "pose_error_m": pose_err,
                "final_status": final_status,
            }
        finally:
            with self._lock:
                self.active_task = None
            self.publish_telemetry()


class CareOpsBridgeNode(Node):  # type: ignore[misc]
    """ROS 2 Jazzy node publishing `/odom`, TF `odom->base_link`, and MQTT telemetry."""

    def __init__(self) -> None:
        super().__init__("careops_bridge")
        self.declare_parameter("map_yaml", "/workspace/maps/plant_room.yaml")
        self.declare_parameter("geofence_yaml", "/workspace/config/geofence_allowlist.yaml")

        map_yaml = str(self.get_parameter("map_yaml").value)
        geofence_yaml = str(self.get_parameter("geofence_yaml").value)

        hospital_id = os.environ.get("HOSPITAL_ID", "hosp_blr_sim_01")
        robot_code = os.environ.get("ROBOT_CODE", "ROVER-01")
        mqtt_host = os.environ.get("MQTT_HOST", "careops-mqtt")
        mqtt_port = int(os.environ.get("MQTT_PORT", "1883"))
        mqtt_user = os.environ.get("MQTT_ROVER_USER", "careops_rover")
        mqtt_pass = os.environ.get("MQTT_ROVER_PASS", "")
        artifact_dir = Path(os.environ.get("ARTIFACT_DIR", "/data/artifacts"))
        time_scale = float(os.environ.get("ROVER_SIM_TIME_SCALE", "1.0"))
        acoustic_path = os.environ.get("ACOUSTIC_MODEL_PATH") or None

        self._cmd_pub = self.create_publisher(Twist, "cmd_vel_nav", 10)
        self._odom_pub = self.create_publisher(Odometry, "/odom", 10)
        self._estop_pub = self.create_publisher(Bool, "e_stop_active", 10)
        self._tf_br = TransformBroadcaster(self) if TransformBroadcaster is not None else None
        self.create_subscription(Bool, "e_stop", self._on_ros_estop, 10)
        self.create_subscription(String, "/rover/thermal/observation", self._on_thermal_obs, 10)

        mqtt_kwargs: dict[str, Any] = {
            "client_id": f"careops-{robot_code.lower()}",
            "protocol": mqtt.MQTTv5,
        }
        if hasattr(mqtt, "CallbackApiVersion"):
            mqtt_kwargs["callback_api_version"] = mqtt.CallbackApiVersion.VERSION2
        self._mqtt = mqtt.Client(**mqtt_kwargs)
        if mqtt_user:
            self._mqtt.username_pw_set(mqtt_user, mqtt_pass)

        status_topic = f"careops/v1/{hospital_id}/robots/{robot_code}/status"
        lwt_payload = json.dumps(
            {
                "data_origin": "SIMULATED_ROBOT",
                "robot_code": robot_code,
                "status": "OFFLINE",
            }
        )
        self._mqtt.will_set(status_topic, payload=lwt_payload, qos=1, retain=True)
        self._mqtt.on_connect = self._on_mqtt_connect
        self._mqtt.on_message = self._on_mqtt_message
        self._cmd_topic = f"careops/v1/{hospital_id}/robots/{robot_code}/commands"

        # Load acoustic model ONCE at node startup.
        scorer = load_acoustic_scorer(acoustic_path)
        self.controller = RoverMissionController(
            hospital_id=hospital_id,
            robot_code=robot_code,
            geofence=GeofenceAllowlist.from_yaml(geofence_yaml),
            planner=OccupancyGridPlanner.from_map_yaml(map_yaml),
            artifact_root=artifact_dir,
            publish_fn=self._mqtt_publish,
            cmd_vel_fn=self._publish_twist,
            estop_pub_fn=self._publish_estop_lock,
            odom_pub_fn=self._publish_odom_tf,
            acoustic_scorer=scorer,
            time_scale=time_scale,
        )

        self._mqtt.connect_async(mqtt_host, mqtt_port, keepalive=15)
        self._mqtt.loop_start()
        self.create_timer(1.0, self._tick_1hz)
        self.get_logger().info(
            f"careops_bridge started for {robot_code} "
            f"(MQTT {mqtt_host}:{mqtt_port}, time_scale={time_scale})"
        )

    def _on_mqtt_connect(self, client: Any, _ud: Any, _flags: Any, rc: Any, _props: Any) -> None:
        if rc == 0:
            client.subscribe(self._cmd_topic, qos=1)
            self.controller.publish_status("ONLINE")
            self.controller.publish_telemetry()

    def _on_mqtt_message(self, _client: Any, _ud: Any, msg: Any) -> None:
        try:
            cmd = json.loads(msg.payload.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            self.get_logger().warning(f"Invalid command JSON: {exc}")
            return
        res = self.controller.handle_command(cmd)
        self.get_logger().info(f"Handled rover command: {res}")

    def _on_thermal_obs(self, msg: Any) -> None:
        try:
            obs = json.loads(msg.data)
        except json.JSONDecodeError:
            return
        self.controller.update_thermal_observation(obs)

    def _mqtt_publish(
        self, topic: str, payload: dict[str, Any], *, qos: int = 1, retain: bool = False
    ) -> None:
        self._mqtt.publish(topic, json.dumps(payload), qos=qos, retain=retain)

    def _publish_twist(self, vx: float, wz: float) -> None:
        msg = Twist()
        msg.linear.x = float(vx)
        msg.angular.z = float(wz)
        self._cmd_pub.publish(msg)

    def _publish_odom_tf(self, drive: DifferentialDriveState) -> None:
        now = self.get_clock().now().to_msg()
        qz = math.sin(drive.yaw / 2.0)
        qw = math.cos(drive.yaw / 2.0)

        odom = Odometry()
        odom.header.stamp = now
        odom.header.frame_id = "odom"
        odom.child_frame_id = "base_link"
        odom.pose.pose.position.x = float(drive.x)
        odom.pose.pose.position.y = float(drive.y)
        odom.pose.pose.orientation.z = float(qz)
        odom.pose.pose.orientation.w = float(qw)
        odom.twist.twist.linear.x = float(drive.v)
        odom.twist.twist.angular.z = float(drive.w)
        self._odom_pub.publish(odom)

        if self._tf_br is not None:
            t = TransformStamped()
            t.header.stamp = now
            t.header.frame_id = "odom"
            t.child_frame_id = "base_link"
            t.transform.translation.x = float(drive.x)
            t.transform.translation.y = float(drive.y)
            t.transform.rotation.z = float(qz)
            t.transform.rotation.w = float(qw)
            self._tf_br.sendTransform(t)

    def _publish_estop_lock(self, active: bool) -> None:
        msg = Bool()
        msg.data = bool(active)
        self._estop_pub.publish(msg)

    def _on_ros_estop(self, msg: Any) -> None:
        self.controller.set_estop(bool(msg.data))

    def _tick_1hz(self) -> None:
        self._publish_odom_tf(self.controller._drive)
        self.controller.publish_telemetry()
        HEARTBEAT_FILE.write_text(f"{time.time():.3f}\n", encoding="utf-8")


def main() -> None:
    if rclpy is None:
        raise RuntimeError("rclpy not installed; run inside ROS 2 Jazzy container.")
    rclpy.init()
    node = CareOpsBridgeNode()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node._mqtt.loop_stop()
        node.destroy_node()
        rclpy.shutdown()
