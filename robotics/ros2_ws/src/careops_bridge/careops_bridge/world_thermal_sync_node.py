"""Environment-sync node mirroring true physical asset heat to `/sim/world/thermal_emitters`."""

import json
import math
import os
from typing import Any

import httpx

try:
    import rclpy
    from rclpy.node import Node
    from std_msgs.msg import String
except ImportError:
    rclpy = None  # type: ignore[assignment]
    Node = object  # type: ignore[assignment,misc]
    String = None  # type: ignore[assignment]

# Exact inspection stand-off waypoints aligned with seed.py; physical emitter sits 0.8 m ahead.
EMITTER_STANDOFF_M = 0.8
ASSET_WAYPOINTS: dict[str, tuple[float, float, float]] = {
    "CHW-PUMP-01": (4.2, 2.1, 1.57),
    "CHW-PUMP-02": (6.4, 2.1, 1.57),
    "CHILLER-01": (9.2, 4.8, 3.14),
    "HEADER-MAIN-01": (5.3, 5.5, 0.0),
    "AHU-OT-01": (15.0, 2.8, 1.57),
    "AHU-ICU-01": (18.5, 2.8, 1.57),
    "DOM-PUMP-01": (21.5, 5.2, 3.14),
    "UPS-CRIT-01": (3.4, 11.2, 0.0),
    "PANEL-MDB-01": (7.0, 11.2, 0.0),
    "ENV-PLANT-AMB": (1.2, 9.0, 0.0),
}


def build_thermal_emitters_payload(sim_state: dict[str, Any]) -> dict[str, Any]:
    """Extract TRUE physical temperatures (never biased fixed sensors) into emitter coords."""
    ambient_c = float(sim_state.get("ambient_temp_c", 30.0))
    assets = sim_state.get("assets") or {}
    emitters: list[dict[str, Any]] = []
    for asset_code, (wx, wy, yaw) in ASSET_WAYPOINTS.items():
        st = assets.get(asset_code) or {}
        true_temp = float(st.get("true_bearing_temp_c") or (ambient_c + 20.0))
        vib = float(st.get("vibration_rms_mms") or 1.15)
        leak = bool((st.get("extra_metrics") or {}).get("floor_leak_state", 0.0) >= 0.5)
        emitters.append(
            {
                "asset_code": asset_code,
                "x": round(wx + EMITTER_STANDOFF_M * math.cos(yaw), 3),
                "y": round(wy + EMITTER_STANDOFF_M * math.sin(yaw), 3),
                "true_temp_c": round(true_temp, 2),
                "vibration_rms_mms": round(vib, 3),
                "leak_detected": leak,
            }
        )
    return {
        "data_origin": "SYNTHETIC_TWIN",
        "ambient_temp_c": round(ambient_c, 2),
        "emitters": emitters,
    }


class WorldThermalSyncNode(Node):  # type: ignore[misc]
    """Polls simulator `:8010/state` and publishes true emitters onto ROS 2 world topic."""

    def __init__(self) -> None:
        super().__init__("world_thermal_sync_node")
        self._sim_url = os.environ.get(
            "SIMULATOR_BASE_URL", "http://careops-simulator:8010"
        ).rstrip("/")
        self._pub = self.create_publisher(String, "/sim/world/thermal_emitters", 10)
        self._http = httpx.Client(timeout=3.0)
        self.create_timer(0.5, self._tick_2hz)  # 2 Hz
        self.get_logger().info(
            f"world_thermal_sync_node publishing /sim/world/thermal_emitters from {self._sim_url}"
        )

    def _tick_2hz(self) -> None:
        try:
            resp = self._http.get(f"{self._sim_url}/state")
            resp.raise_for_status()
            payload = build_thermal_emitters_payload(resp.json())
        except Exception as exc:
            self.get_logger().warning(f"Failed syncing world thermal emitters: {exc}")
            return
        msg = String()
        msg.data = json.dumps(payload)
        self._pub.publish(msg)


def main() -> None:
    if rclpy is None:
        raise RuntimeError("rclpy not installed; run inside ROS 2 Jazzy container.")
    rclpy.init()
    node = WorldThermalSyncNode()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node._http.close()
        node.destroy_node()
        rclpy.shutdown()

