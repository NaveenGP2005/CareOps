"""Pure geofence allowlist validator shared between backend policy gate and careops_bridge."""

from pathlib import Path
from typing import Any

import yaml

DEFAULT_GEOFENCE_PATH = (
    Path(__file__).resolve().parents[4]
    / "careops_nav"
    / "config"
    / "geofence_allowlist.yaml"
)


class GeofenceAllowlist:
    """Validates candidate inspection waypoints strictly against plant-room bounds."""

    def __init__(self, data: dict[str, Any]) -> None:
        self.frame_id: str = str(data.get("frame_id", "map"))
        self.max_vel_x_mps: float = float(data.get("max_vel_x_mps", 0.50))
        self.low_battery_abort_pct: float = float(data.get("low_battery_abort_pct", 20.0))
        self.min_dispatch_battery_pct: float = float(data.get("min_dispatch_battery_pct", 25.0))
        self.max_pose_error_m: float = float(data.get("max_pose_error_m", 0.20))
        self.dock: dict[str, Any] = dict(
            data.get("dock", {"x": 0.5, "y": 0.5, "yaw": 0.0, "frame_id": "map"})
        )
        self.zones: dict[str, dict[str, float]] = {
            k: {fk: float(fv) for fk, fv in v.items()}
            for k, v in (data.get("zones") or {}).items()
        }
        self.approved_waypoints: dict[str, dict[str, Any]] = dict(
            data.get("approved_waypoints") or {}
        )

    @classmethod
    def from_yaml(cls, path: Path | str) -> "GeofenceAllowlist":
        raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError(f"Invalid geofence YAML at {path}")
        return cls(raw)

    def check_waypoint(
        self,
        *,
        x: float,
        y: float,
        frame_id: str = "map",
    ) -> tuple[bool, str | None]:
        """Return `(allowed, matched_zone_or_reason)`."""
        if frame_id != self.frame_id:
            return False, f"Invalid frame_id '{frame_id}', expected '{self.frame_id}'."
        for zone_name, bounds in self.zones.items():
            if (
                bounds["x_min"] <= x <= bounds["x_max"]
                and bounds["y_min"] <= y <= bounds["y_max"]
            ):
                return True, zone_name
        return (
            False,
            f"Waypoint ({x:.2f}, {y:.2f}) is outside approved plant-room geofence bounds.",
        )

