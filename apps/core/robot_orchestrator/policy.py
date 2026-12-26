"""Deterministic Robot Policy Gate enforcing online, battery >=25%, e_stop, and geofence."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import yaml

DEFAULT_GEOFENCE_FILE = (
    Path(__file__).resolve().parents[3]
    / "robotics"
    / "ros2_ws"
    / "src"
    / "careops_nav"
    / "config"
    / "geofence_allowlist.yaml"
)

MIN_DISPATCH_BATTERY_PCT = 25.0
HEARTBEAT_MAX_AGE_SEC = 15.0


@dataclass(frozen=True, slots=True)
class DispatchPolicyDecision:
    allowed: bool
    policy_decision_id: str
    reason: str
    zone_code: str | None = None


def load_geofence_zones(path: Path | None = None) -> tuple[str, dict[str, dict[str, float]]]:
    target = path or DEFAULT_GEOFENCE_FILE
    if not target.exists():
        # Safe static fallback matching seed.py bounds verbatim.
        return "map", {
            "ROOM_MECH_A": {"x_min": 0.2, "x_max": 11.8, "y_min": 0.2, "y_max": 7.85},
            "ROOM_MECH_B": {"x_min": 12.1, "x_max": 23.8, "y_min": 0.2, "y_max": 7.85},
            "ROOM_ELEC_C": {"x_min": 0.2, "x_max": 9.8, "y_min": 8.15, "y_max": 13.8},
        }
    data = yaml.safe_load(target.read_text(encoding="utf-8"))
    zones = {
        k: {fk: float(fv) for fk, fv in v.items()}
        for k, v in (data.get("zones") or {}).items()
    }
    return str(data.get("frame_id", "map")), zones


def check_geofence(
    waypoint: dict[str, Any], *, geofence_path: Path | None = None
) -> tuple[bool, str | None]:
    expected_frame, zones = load_geofence_zones(geofence_path)
    frame_id = str(waypoint.get("frame_id", "map"))
    if frame_id != expected_frame:
        return False, f"Invalid frame_id '{frame_id}', expected '{expected_frame}'."
    try:
        x = float(waypoint["x"])
        y = float(waypoint["y"])
    except (KeyError, TypeError, ValueError):
        return False, "Waypoint missing numeric x/y coordinates."
    for zone_name, b in zones.items():
        if b["x_min"] <= x <= b["x_max"] and b["y_min"] <= y <= b["y_max"]:
            return True, zone_name
    return False, f"Waypoint ({x:.2f}, {y:.2f}) is outside approved plant-room geofence."


def evaluate_dispatch_policy(
    *,
    robot_status: str,
    battery_pct: float,
    e_stop_active: bool,
    last_heartbeat_at: datetime | None,
    waypoint: dict[str, Any],
    policy_decision_id: str,
    now: datetime | None = None,
    max_heartbeat_age_sec: float = HEARTBEAT_MAX_AGE_SEC,
    min_battery_pct: float = MIN_DISPATCH_BATTERY_PCT,
    geofence_path: Path | None = None,
) -> DispatchPolicyDecision:
    """Deterministic dispatch safety gate. LLM outputs never bypass this check."""
    current = now or datetime.now(UTC)

    if e_stop_active:
        return DispatchPolicyDecision(
            allowed=False,
            policy_decision_id=policy_decision_id,
            reason="Rover E-Stop is active.",
        )

    if last_heartbeat_at is None:
        return DispatchPolicyDecision(
            allowed=False,
            policy_decision_id=policy_decision_id,
            reason="Rover has no recorded heartbeat (offline).",
        )
    hb = last_heartbeat_at.astimezone(UTC) if last_heartbeat_at.tzinfo else last_heartbeat_at
    if current - hb > timedelta(seconds=max_heartbeat_age_sec):
        return DispatchPolicyDecision(
            allowed=False,
            policy_decision_id=policy_decision_id,
            reason="Rover heartbeat is stale (offline).",
        )

    if robot_status not in ("IDLE", "DOCKED"):
        return DispatchPolicyDecision(
            allowed=False,
            policy_decision_id=policy_decision_id,
            reason=f"Rover status '{robot_status}' is not available for dispatch.",
        )

    if battery_pct < min_battery_pct:
        return DispatchPolicyDecision(
            allowed=False,
            policy_decision_id=policy_decision_id,
            reason=(
                f"Rover battery {battery_pct:.1f}% is below dispatch threshold "
                f"{min_battery_pct:.1f}%."
            ),
        )

    ok, detail = check_geofence(waypoint, geofence_path=geofence_path)
    if not ok:
        return DispatchPolicyDecision(
            allowed=False,
            policy_decision_id=policy_decision_id,
            reason=detail or "Geofence violation.",
        )

    return DispatchPolicyDecision(
        allowed=True,
        policy_decision_id=policy_decision_id,
        reason="Policy gate passed.",
        zone_code=detail,
    )

