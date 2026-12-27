"""Canonical enums shared across CareOps control, ingestion, AI, and robotics layers."""

from enum import StrEnum


class DataOrigin(StrEnum):
    """Required provenance tag for every telemetry, evidence, and API record."""

    PUBLIC_BENCHMARK = "PUBLIC_BENCHMARK"
    SYNTHETIC_TWIN = "SYNTHETIC_TWIN"
    SIMULATED_ROBOT = "SIMULATED_ROBOT"
    LIVE_FACILITY_FUTURE = "LIVE_FACILITY_FUTURE"


class OperatingState(StrEnum):
    """Asset operating state used to suppress startup/stopping transient false positives."""

    OFF = "OFF"
    STARTING = "STARTING"
    RUNNING_STEADY = "RUNNING_STEADY"
    STOPPING = "STOPPING"
    FAULTED = "FAULTED"
    MAINTENANCE = "MAINTENANCE"


class QualityFlag(StrEnum):
    """Telemetry sample quality indicator."""

    GOOD = "GOOD"
    SUSPECT = "SUSPECT"
    BAD = "BAD"
    STALE = "STALE"


class Severity(StrEnum):
    """Incident and alert severity classification."""

    SEV_1 = "SEV-1"
    SEV_2 = "SEV-2"
    SEV_3 = "SEV-3"


class IncidentState(StrEnum):
    """Deterministic Incident State Machine states (Blueprint Section 6)."""

    DETECTED = "DETECTED"
    TRIAGING = "TRIAGING"
    DISPATCHING_ROVER = "DISPATCHING_ROVER"
    INSPECTING = "INSPECTING"
    RE_INVESTIGATING = "RE_INVESTIGATING"
    AWAITING_APPROVAL = "AWAITING_APPROVAL"
    ESCALATED = "ESCALATED"
    APPROVED = "APPROVED"
    MAINTENANCE_IN_PROGRESS = "MAINTENANCE_IN_PROGRESS"
    VERIFYING_RECOVERY = "VERIFYING_RECOVERY"
    CLOSED = "CLOSED"
    FALSE_POSITIVE = "FALSE_POSITIVE"
    REJECTED = "REJECTED"


class RobotStatus(StrEnum):
    """Inspection rover operational status."""

    IDLE = "IDLE"
    DOCKED = "DOCKED"
    NAVIGATING = "NAVIGATING"
    INSPECTING = "INSPECTING"
    RETURNING_TO_DOCK = "RETURNING_TO_DOCK"
    CHARGING = "CHARGING"
    E_STOP = "E_STOP"
    SAFE_HALTED = "SAFE_HALTED"
    RETURN_FAILED = "RETURN_FAILED"
    OFFLINE = "OFFLINE"
    FAULT = "FAULT"


class ApprovalDecision(StrEnum):
    """Human authorization decision codes (aligned with Telegram callback codes A/R/E/I)."""

    APPROVE = "APPROVE"
    REJECT = "REJECT"
    ESCALATE = "ESCALATE"
    INFO = "INFO"


class RecommendedNextStep(StrEnum):
    """Bounded next-step recommendations produced by Node 4 / rule-tree triage."""

    RECOMMEND_ROVER_INSPECTION = "RECOMMEND_ROVER_INSPECTION"
    REQUEST_HUMAN_APPROVAL = "REQUEST_HUMAN_APPROVAL"
    FLAG_SENSOR_DRIFT = "FLAG_SENSOR_DRIFT"


class RemediationActionType(StrEnum):
    """Allowlisted non-autonomous maintenance remediation actions."""

    SWITCH_TO_STANDBY_AND_REPLACE_BEARING = "SWITCH_TO_STANDBY_AND_REPLACE_BEARING"
    INSPECT_SENSOR_CALIBRATION = "INSPECT_SENSOR_CALIBRATION"
    CLEAN_FILTER_AND_CHECK_VALVE = "CLEAN_FILTER_AND_CHECK_VALVE"
    ISOLATE_WATER_LEAK = "ISOLATE_WATER_LEAK"
    MANUAL_PLANT_INSPECTION = "MANUAL_PLANT_INSPECTION"


class InvestigationPassType(StrEnum):
    """Distinguishes pre-inspection vs. post-rover investigation passes."""

    INITIAL = "INITIAL"
    POST_INSPECTION = "POST_INSPECTION"


class InvestigationMode(StrEnum):
    """Indicates whether an investigation came from LangGraph or deterministic rules."""

    LLM_LANGGRAPH = "LLM_LANGGRAPH"
    DETERMINISTIC_FALLBACK = "DETERMINISTIC_FALLBACK"


class RobotTaskStatus(StrEnum):
    """Lifecycle status of a policy-signed rover inspection task."""

    PENDING = "PENDING"
    DISPATCHED = "DISPATCHED"
    IN_PROGRESS = "IN_PROGRESS"
    COMPLETED = "COMPLETED"
    ABORTED = "ABORTED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class MaintenanceStatus(StrEnum):
    """Lifecycle status of a human-executed maintenance work order."""

    OPEN = "OPEN"
    IN_PROGRESS = "IN_PROGRESS"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"

