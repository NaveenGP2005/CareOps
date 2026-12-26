"""MQTT topic builders enforcing CareOps v1 naming and rejecting wildcard injection."""

import re

TOPIC_PREFIX = "careops/v1"

_SEGMENT_PATTERN = re.compile(r"^[A-Za-z0-9._-]+$")


def _validate_segment(name: str, value: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{name} must be a non-empty string")
    if value != value.strip() or any(ch in value for ch in ("/", "+", "#", "\x00")):
        raise ValueError(f"{name} contains forbidden MQTT topic characters: {value!r}")
    if not _SEGMENT_PATTERN.fullmatch(value):
        raise ValueError(
            f"{name} must match {_SEGMENT_PATTERN.pattern!r}, got {value!r}"
        )
    return value


def telemetry_topic(hospital_id: str, zone_id: str, asset_id: str) -> str:
    """Return `careops/v1/{hospital_id}/{zone_id}/{asset_id}/telemetry`."""
    h = _validate_segment("hospital_id", hospital_id)
    z = _validate_segment("zone_id", zone_id)
    a = _validate_segment("asset_id", asset_id)
    return f"{TOPIC_PREFIX}/{h}/{z}/{a}/telemetry"


def robot_commands_topic(hospital_id: str, robot_code: str) -> str:
    """Return `careops/v1/{hospital_id}/robots/{robot_code}/commands`."""
    h = _validate_segment("hospital_id", hospital_id)
    r = _validate_segment("robot_code", robot_code)
    return f"{TOPIC_PREFIX}/{h}/robots/{r}/commands"


def robot_telemetry_topic(hospital_id: str, robot_code: str) -> str:
    """Return `careops/v1/{hospital_id}/robots/{robot_code}/telemetry`."""
    h = _validate_segment("hospital_id", hospital_id)
    r = _validate_segment("robot_code", robot_code)
    return f"{TOPIC_PREFIX}/{h}/robots/{r}/telemetry"


def robot_reports_topic(hospital_id: str, robot_code: str) -> str:
    """Return `careops/v1/{hospital_id}/robots/{robot_code}/reports`."""
    h = _validate_segment("hospital_id", hospital_id)
    r = _validate_segment("robot_code", robot_code)
    return f"{TOPIC_PREFIX}/{h}/robots/{r}/reports"


def robot_status_topic(hospital_id: str, robot_code: str) -> str:
    """Return `careops/v1/{hospital_id}/robots/{robot_code}/status`."""
    h = _validate_segment("hospital_id", hospital_id)
    r = _validate_segment("robot_code", robot_code)
    return f"{TOPIC_PREFIX}/{h}/robots/{r}/status"

