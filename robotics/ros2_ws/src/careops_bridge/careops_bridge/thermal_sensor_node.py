"""Decoupled ROS 2 thermal IR sensor node (`FOV <= 60 deg`, `range <= 2.2 m`, seeded noise)."""

import json
import math
import os
from datetime import UTC, datetime
from typing import Any

import numpy as np

try:
    import rclpy
    from nav_msgs.msg import Odometry
    from rclpy.node import Node
    from std_msgs.msg import String
except ImportError:  # Allows pure-Python testing outside ROS 2 container
    rclpy = None  # type: ignore[assignment]
    Node = object  # type: ignore[assignment,misc]
    Odometry = None  # type: ignore[assignment]
    String = None  # type: ignore[assignment]

FOV_DEG = 60.0
HALF_FOV_RAD = math.radians(FOV_DEG / 2.0)
MAX_RANGE_M = 2.2
NOISE_SIGMA_C = 0.5


def _wrap_angle(angle: float) -> float:
    return math.atan2(math.sin(angle), math.cos(angle))


def _quat_to_yaw(qz: float, qw: float) -> float:
    return math.atan2(2.0 * qw * qz, 1.0 - 2.0 * qz * qz)


class ThermalSensorModel:
    """Physics-grounded non-contact IR camera model testable outside ROS 2."""

    def __init__(
        self,
        *,
        fov_deg: float = FOV_DEG,
        max_range_m: float = MAX_RANGE_M,
        noise_sigma_c: float = NOISE_SIGMA_C,
        seed: int = 42,
    ) -> None:
        self.half_fov_rad = math.radians(fov_deg / 2.0)
        self.max_range_m = max_range_m
        self.noise_sigma_c = noise_sigma_c
        self._rng = np.random.default_rng(seed)

    def observe(
        self,
        *,
        pose_x: float,
        pose_y: float,
        pose_yaw: float,
        emitters: list[dict[str, Any]],
        ambient_c: float = 30.0,
    ) -> dict[str, Any]:
        """Return observed thermal reading based strictly on rover pose, range, and FOV."""
        best: dict[str, Any] | None = None
        for em in emitters:
            ex = float(em["x"])
            ey = float(em["y"])
            dx = ex - pose_x
            dy = ey - pose_y
            dist = math.hypot(dx, dy)
            if dist > self.max_range_m:
                continue
            bearing = _wrap_angle(math.atan2(dy, dx) - pose_yaw)
            if abs(bearing) > self.half_fov_rad:
                continue
            temp_c = float(em["true_temp_c"])
            if best is None or temp_c > best["true_temp_c"] or (
                temp_c == best["true_temp_c"] and dist < best["distance_m"]
            ):
                best = {
                    "asset_code": str(em["asset_code"]),
                    "true_temp_c": temp_c,
                    "vibration_rms_mms": float(em.get("vibration_rms_mms", 1.15)),
                    "leak_detected": bool(em.get("leak_detected", False)),
                    "distance_m": round(dist, 3),
                    "bearing_deg": round(math.degrees(bearing), 2),
                }

        noise = float(self._rng.normal(0.0, self.noise_sigma_c))
        if best is None:
            observed_c = round(ambient_c + noise, 2)
            return {
                "data_origin": "SIMULATED_ROBOT",
                "captured_at": datetime.now(UTC).isoformat(),
                "in_fov": False,
                "visible_asset": None,
                "distance_m": None,
                "bearing_deg": None,
                "thermal_ambient_c": round(ambient_c, 2),
                "thermal_max_c": observed_c,
                "vibration_rms_mms": 1.15,
                "leak_detected": False,
                "noise_sigma_c": self.noise_sigma_c,
            }

        observed_c = round(best["true_temp_c"] + noise, 2)
        return {
            "data_origin": "SIMULATED_ROBOT",
            "captured_at": datetime.now(UTC).isoformat(),
            "in_fov": True,
            "visible_asset": best["asset_code"],
            "distance_m": best["distance_m"],
            "bearing_deg": best["bearing_deg"],
            "thermal_ambient_c": round(ambient_c, 2),
            "thermal_max_c": observed_c,
            "vibration_rms_mms": best["vibration_rms_mms"],
            "leak_detected": best["leak_detected"],
            "noise_sigma_c": self.noise_sigma_c,
        }


class ThermalSensorNode(Node):  # type: ignore[misc]
    """ROS 2 node publishing `/rover/thermal/observation` from `/odom` + world emitters."""

    def __init__(self) -> None:
        super().__init__("thermal_sensor_node")
        seed = int(os.environ.get("SIM_SEED", "42"))
        self.model = ThermalSensorModel(seed=seed)
        self._pose_x = 0.5
        self._pose_y = 0.5
        self._pose_yaw = 0.0
        self._emitters: list[dict[str, Any]] = []
        self._ambient_c = 30.0

        self.create_subscription(Odometry, "/odom", self._on_odom, 10)
        self.create_subscription(String, "/sim/world/thermal_emitters", self._on_emitters, 10)
        self._pub = self.create_publisher(String, "/rover/thermal/observation", 10)
        self.create_timer(0.2, self._tick_5hz)  # 5 Hz
        self.get_logger().info(
            f"thermal_sensor_node active (FOV={FOV_DEG} deg, range={MAX_RANGE_M} m, "
            f"sigma={NOISE_SIGMA_C} C)"
        )

    def _on_odom(self, msg: Any) -> None:
        p = msg.pose.pose.position
        q = msg.pose.pose.orientation
        self._pose_x = float(p.x)
        self._pose_y = float(p.y)
        self._pose_yaw = _quat_to_yaw(float(q.z), float(q.w))

    def _on_emitters(self, msg: Any) -> None:
        try:
            data = json.loads(msg.data)
        except json.JSONDecodeError:
            return
        self._ambient_c = float(data.get("ambient_temp_c", 30.0))
        self._emitters = list(data.get("emitters") or [])

    def _tick_5hz(self) -> None:
        obs = self.model.observe(
            pose_x=self._pose_x,
            pose_y=self._pose_y,
            pose_yaw=self._pose_yaw,
            emitters=self._emitters,
            ambient_c=self._ambient_c,
        )
        out = String()
        out.data = json.dumps(obs)
        self._pub.publish(out)


def main() -> None:
    if rclpy is None:
        raise RuntimeError("rclpy not installed; run inside ROS 2 Jazzy container.")
    rclpy.init()
    node = ThermalSensorNode()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        rclpy.shutdown()

