"""Canonical Pydantic v2 data contracts for CareOps (Blueprint Section 5)."""

from datetime import UTC, datetime
from typing import Annotated, Any
from uuid import UUID

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from careops_schemas.enums import (
    DataOrigin,
    IncidentState,
    InvestigationMode,
    InvestigationPassType,
    MaintenanceStatus,
    OperatingState,
    QualityFlag,
    RecommendedNextStep,
    RemediationActionType,
    RobotTaskStatus,
    Severity,
)


def _require_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("timestamp must be timezone-aware (ISO-8601 with offset or 'Z')")
    return value.astimezone(UTC)


UTCDatetime = Annotated[datetime, AfterValidator(_require_utc)]
FiniteFloat = Annotated[float, Field(allow_inf_nan=False)]


class _CareOpsModel(BaseModel):
    """Base model enforcing strict field contracts."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Waypoint(_CareOpsModel):
    """2D navigation waypoint in the plant-room map frame."""

    x: FiniteFloat
    y: FiniteFloat
    yaw: FiniteFloat = 0.0
    frame_id: str = Field(default="map", min_length=1, max_length=64)


class SensorReading(_CareOpsModel):
    """Single telemetry reading from the digital twin or future BMS adapter."""

    schema_version: str = Field(default="1.0", min_length=1, max_length=16)
    message_id: str = Field(min_length=1, max_length=128)
    data_origin: DataOrigin
    hospital_id: str = Field(min_length=1, max_length=64)
    zone_id: str = Field(min_length=1, max_length=64)
    asset_id: str = Field(min_length=1, max_length=64)
    sensor_id: str = Field(min_length=1, max_length=64)
    metric: str = Field(min_length=1, max_length=64)
    value: FiniteFloat
    unit: str = Field(min_length=1, max_length=32)
    operating_state: OperatingState
    quality_flag: QualityFlag
    recorded_at: UTCDatetime


class EquipmentMetadata(_CareOpsModel):
    """Mechanical plant-room asset metadata aligned with Brick Schema and NABH tags."""

    data_origin: DataOrigin
    hospital_id: str = Field(min_length=1, max_length=64)
    zone_id: str = Field(min_length=1, max_length=64)
    asset_id: str = Field(min_length=1, max_length=64)
    brick_class: str = Field(min_length=1, max_length=128)
    criticality: Severity
    iso_group: str | None = Field(default=None, max_length=64)
    insulation_class: str | None = Field(default=None, max_length=32)
    standby_asset_id: str | None = Field(default=None, max_length=64)
    rated_power_kw: FiniteFloat | None = Field(default=None, gt=0.0)
    rated_rpm: FiniteFloat | None = Field(default=None, gt=0.0)
    waypoint: Waypoint | None = None
    specs: dict[str, Any] = Field(default_factory=dict)
    nabh_tag: str | None = Field(default=None, max_length=64)


class AlertEvent(_CareOpsModel):
    """Deterministic anomaly alert emitted prior to incident correlation."""

    alert_id: str = Field(min_length=1, max_length=128)
    data_origin: DataOrigin
    hospital_id: str = Field(min_length=1, max_length=64)
    zone_id: str = Field(min_length=1, max_length=64)
    asset_id: str = Field(min_length=1, max_length=64)
    sensor_id: str = Field(min_length=1, max_length=64)
    metric: str = Field(min_length=1, max_length=64)
    value: FiniteFloat
    unit: str = Field(min_length=1, max_length=32)
    threshold: FiniteFloat
    rule_id: str = Field(min_length=1, max_length=64)
    severity: Severity
    operating_state: OperatingState
    message: str = Field(min_length=1, max_length=500)
    source_message_id: str | None = Field(default=None, max_length=128)
    triggered_at: UTCDatetime


class IncidentSummary(_CareOpsModel):
    """Read-model summary of a deduplicated CareOps incident."""

    incident_id: UUID
    incident_number: str = Field(min_length=1, max_length=64)
    data_origin: DataOrigin
    hospital_id: str = Field(min_length=1, max_length=64)
    zone_id: str = Field(min_length=1, max_length=64)
    asset_id: str = Field(min_length=1, max_length=64)
    severity: Severity
    state: IncidentState
    version: int = Field(ge=1)
    opened_at: UTCDatetime
    acknowledged_at: UTCDatetime | None = None
    mitigated_at: UTCDatetime | None = None
    closed_at: UTCDatetime | None = None
    recommended_next_step: RecommendedNextStep | None = None
    briefing_summary: str | None = Field(default=None, max_length=600)
    postmortem_available: bool = False


class RobotTask(_CareOpsModel):
    """Policy-signed, geofenced inspection task dispatched to a rover."""

    robot_task_id: str = Field(min_length=1, max_length=128)
    incident_id: UUID
    data_origin: DataOrigin
    robot_code: str = Field(min_length=1, max_length=64)
    target_asset_id: str = Field(min_length=1, max_length=64)
    policy_decision_id: str = Field(min_length=1, max_length=128)
    status: RobotTaskStatus
    priority: int = Field(ge=1, le=10)
    waypoint: Waypoint
    idempotency_key: str = Field(min_length=1, max_length=128)
    dispatched_at: UTCDatetime | None = None
    completed_at: UTCDatetime | None = None
    failure_reason: str | None = Field(default=None, max_length=500)


class InspectionArtifacts(_CareOpsModel):
    """Artifact URI references captured during a rover inspection."""

    thermal_image_uri: str | None = Field(default=None, min_length=1, max_length=512)
    rgb_image_uri: str | None = Field(default=None, min_length=1, max_length=512)
    audio_clip_uri: str | None = Field(default=None, min_length=1, max_length=512)


class InspectionReport(_CareOpsModel):
    """Non-contact multi-modal inspection report published by the rover."""

    report_id: str = Field(min_length=1, max_length=128)
    robot_task_id: str = Field(min_length=1, max_length=128)
    incident_id: UUID
    data_origin: DataOrigin
    captured_at: UTCDatetime
    pose_error_m: FiniteFloat = Field(ge=0.0)
    thermal_max_c: FiniteFloat
    thermal_ambient_c: FiniteFloat
    thermal_delta_c: FiniteFloat
    thermal_anomaly_class: str = Field(min_length=1, max_length=64)
    acoustic_anomaly_score: FiniteFloat = Field(ge=0.0, le=1.0)
    acoustic_model_source: str = Field(min_length=1, max_length=128)
    leak_visual_detected: bool
    artifacts: InspectionArtifacts = Field(default_factory=InspectionArtifacts)


class MaintenanceAssignment(_CareOpsModel):
    """Human-authorized maintenance work order linked to an approval token."""

    work_order_code: str = Field(min_length=1, max_length=64)
    incident_id: UUID
    approval_id: UUID
    data_origin: DataOrigin
    asset_id: str = Field(min_length=1, max_length=64)
    assigned_technician: str = Field(min_length=1, max_length=128)
    action_type: RemediationActionType
    status: MaintenanceStatus
    spare_parts_skus: list[str] = Field(default_factory=list)
    notes: str | None = Field(default=None, max_length=1000)
    started_at: UTCDatetime | None = None
    completed_at: UTCDatetime | None = None


class RecoveryVerification(_CareOpsModel):
    """Telemetry-gated recovery verification state before closing an incident."""

    incident_id: UUID
    work_order_code: str = Field(min_length=1, max_length=64)
    data_origin: DataOrigin
    human_signoff_by: str | None = Field(default=None, max_length=128)
    window_required_sec: int = Field(default=60, ge=1)
    consecutive_good_readings: int = Field(ge=0)
    required_good_readings: int = Field(default=12, ge=1)
    vibration_rms_mms: FiniteFloat = Field(ge=0.0)
    bearing_temp_c: FiniteFloat
    all_readings_good: bool
    failed_window_count: int = Field(default=0, ge=0)
    verified: bool
    evaluated_at: UTCDatetime


class AIHypothesis(_CareOpsModel):
    """Single grounded root-cause hypothesis emitted by the investigation node."""

    cause: str = Field(min_length=1, max_length=200)
    confidence: FiniteFloat = Field(ge=0.0, le=1.0)
    supporting_evidence_ids: list[str] = Field(default_factory=list)
    reasoning: str = Field(min_length=1, max_length=500)


class ProposedRemediation(_CareOpsModel):
    """Bounded remediation proposal (never directly executed by AI)."""

    action_type: RemediationActionType
    steps: list[str] = Field(default_factory=list, max_length=6)
    spare_parts_skus: list[str] = Field(default_factory=list)


class AIInvestigationReport(_CareOpsModel):
    """Strict 8-field Pydantic v2 contract for Node 2 -> Node 3 (Blueprint Section 5)."""

    incident_id: UUID
    pass_type: InvestigationPassType
    investigation_mode: InvestigationMode
    hypotheses: list[AIHypothesis] = Field(min_length=1, max_length=3)
    uncertainty_statement: str = Field(min_length=1, max_length=300)
    recommended_next_step: RecommendedNextStep
    proposed_remediation: ProposedRemediation
    briefing_summary: str = Field(min_length=1, max_length=600)

