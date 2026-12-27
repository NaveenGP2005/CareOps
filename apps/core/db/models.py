"""SQLAlchemy 2.x ORM models for CareOps (14 core tables + 3 operational tables)."""

from datetime import date, datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Double,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from apps.core.db.base import Base
from careops_schemas import (
    DataOrigin,
    IncidentState,
    MaintenanceStatus,
    OperatingState,
    QualityFlag,
    RemediationActionType,
    RobotStatus,
    RobotTaskStatus,
    Severity,
)


def _sql_in(values: list[str]) -> str:
    return ", ".join(f"'{v}'" for v in values)


_DATA_ORIGINS = _sql_in([e.value for e in DataOrigin])
_OPERATING_STATES = _sql_in([e.value for e in OperatingState])
_QUALITY_FLAGS = _sql_in([e.value for e in QualityFlag])
_SEVERITIES = _sql_in([e.value for e in Severity])
_INCIDENT_STATES = _sql_in([e.value for e in IncidentState])
_ROBOT_STATUSES = _sql_in([e.value for e in RobotStatus])
_ROBOT_TASK_STATUSES = _sql_in([e.value for e in RobotTaskStatus])
_MAINTENANCE_STATUSES = _sql_in([e.value for e in MaintenanceStatus])
_REMEDIATION_ACTIONS = _sql_in([e.value for e in RemediationActionType])
_APPROVAL_STATUSES = "'PENDING', 'APPROVED', 'REJECTED', 'ESCALATED', 'EXPIRED'"
_USER_ROLES = "'ADMIN', 'DUTY_ENGINEER', 'TECHNICIAN'"
_OUTBOX_STATUSES = "'PENDING', 'PROCESSING', 'SENT', 'FAILED'"

TERMINAL_INCIDENT_STATES_SQL = "'CLOSED', 'FALSE_POSITIVE', 'REJECTED'"


class Hospital(Base):
    __tablename__ = "hospitals"

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    city: Mapped[str] = mapped_column(String(100), nullable=False)
    nabh_tier: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class Zone(Base):
    __tablename__ = "zones"
    __table_args__ = (UniqueConstraint("hospital_id", "code", name="uq_zones_hospital_code"),)

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    hospital_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("hospitals.id"), nullable=False
    )
    code: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    zone_type: Mapped[str] = mapped_column(String(64), nullable=False)
    map_bounds_jsonb: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )


class Asset(Base):
    __tablename__ = "assets"
    __table_args__ = (
        CheckConstraint(f"criticality IN ({_SEVERITIES})", name="criticality_valid"),
        Index("ix_assets_specs_jsonb_gin", "specs_jsonb", postgresql_using="gin"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    zone_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("zones.id"), nullable=False
    )
    asset_code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    brick_class: Mapped[str] = mapped_column(String(128), nullable=False)
    criticality: Mapped[str] = mapped_column(String(16), nullable=False)
    iso_group: Mapped[str | None] = mapped_column(String(64))
    insulation_class: Mapped[str | None] = mapped_column(String(32))
    standby_asset_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("assets.id")
    )
    waypoint_jsonb: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    specs_jsonb: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    nabh_tag: Mapped[str | None] = mapped_column(String(64))


class Sensor(Base):
    __tablename__ = "sensors"
    __table_args__ = (Index("ix_sensors_asset_metric", "asset_id", "metric"),)

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    asset_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("assets.id"), nullable=False
    )
    sensor_code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    metric: Mapped[str] = mapped_column(String(64), nullable=False)
    unit: Mapped[str] = mapped_column(String(32), nullable=False)
    warn_threshold: Mapped[float | None] = mapped_column(Double)
    crit_threshold: Mapped[float | None] = mapped_column(Double)
    baseline_mean: Mapped[float | None] = mapped_column(Double)
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("true")
    )


class SensorReadingRow(Base):
    __tablename__ = "sensor_readings"
    __table_args__ = (
        CheckConstraint(f"operating_state IN ({_OPERATING_STATES})", name="op_state_valid"),
        CheckConstraint(f"quality_flag IN ({_QUALITY_FLAGS})", name="quality_valid"),
        CheckConstraint(f"data_origin IN ({_DATA_ORIGINS})", name="data_origin_valid"),
        Index(
            "ix_sensor_readings_recorded_at_brin",
            "recorded_at",
            postgresql_using="brin",
        ),
        {"postgresql_partition_by": "RANGE (recorded_at)"},
    )

    sensor_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("sensors.id"), primary_key=True
    )
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    value: Mapped[float] = mapped_column(Double, nullable=False)
    operating_state: Mapped[str] = mapped_column(String(32), nullable=False)
    quality_flag: Mapped[str] = mapped_column(String(32), nullable=False)
    data_origin: Mapped[str] = mapped_column(String(32), nullable=False)
    message_id: Mapped[str] = mapped_column(String(128), nullable=False)


class Incident(Base):
    __tablename__ = "incidents"
    __table_args__ = (
        CheckConstraint(f"severity IN ({_SEVERITIES})", name="severity_valid"),
        CheckConstraint(f"state IN ({_INCIDENT_STATES})", name="state_valid"),
        CheckConstraint("version >= 1", name="version_positive"),
        Index(
            "uq_incidents_one_open_per_asset",
            "asset_id",
            unique=True,
            postgresql_where=text(f"state NOT IN ({TERMINAL_INCIDENT_STATES_SQL})"),
        ),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    incident_number: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    asset_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("assets.id"), nullable=False
    )
    severity: Mapped[str] = mapped_column(String(16), nullable=False)
    state: Mapped[str] = mapped_column(String(32), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    mitigated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ai_summary_jsonb: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    postmortem_md: Mapped[str | None] = mapped_column(Text)


class IncidentEvidence(Base):
    __tablename__ = "incident_evidence"
    __table_args__ = (
        CheckConstraint(f"data_origin IN ({_DATA_ORIGINS})", name="data_origin_valid"),
        Index("ix_incident_evidence_incident_captured", "incident_id", "captured_at"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    incident_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("incidents.id"), nullable=False
    )
    evidence_type: Mapped[str] = mapped_column(String(64), nullable=False)
    data_origin: Mapped[str] = mapped_column(String(32), nullable=False)
    source_ref_id: Mapped[str | None] = mapped_column(String(128))
    payload_jsonb: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class RobotFleet(Base):
    __tablename__ = "robot_fleet"
    __table_args__ = (
        CheckConstraint(f"status IN ({_ROBOT_STATUSES})", name="status_valid"),
        CheckConstraint("battery_pct >= 0 AND battery_pct <= 100", name="battery_range"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    robot_code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    hospital_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("hospitals.id"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    battery_pct: Mapped[float] = mapped_column(Double, nullable=False)
    pose_jsonb: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    e_stop_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    last_heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class RobotTaskRow(Base):
    __tablename__ = "robot_tasks"
    __table_args__ = (
        CheckConstraint(f"status IN ({_ROBOT_TASK_STATUSES})", name="status_valid"),
        CheckConstraint("priority >= 1 AND priority <= 10", name="priority_range"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    incident_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("incidents.id"), nullable=False
    )
    robot_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("robot_fleet.id"), nullable=False
    )
    target_asset_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("assets.id"), nullable=False
    )
    policy_decision_id: Mapped[str] = mapped_column(String(128), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    priority: Mapped[int] = mapped_column(Integer, nullable=False)
    waypoint_jsonb: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    dispatched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    failure_reason: Mapped[str | None] = mapped_column(Text)


class InspectionReportRow(Base):
    __tablename__ = "inspection_reports"
    __table_args__ = (
        CheckConstraint(f"data_origin IN ({_DATA_ORIGINS})", name="data_origin_valid"),
        CheckConstraint("pose_error_m >= 0", name="pose_error_nonneg"),
        CheckConstraint("acoustic_score >= 0 AND acoustic_score <= 1", name="acoustic_range"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    robot_task_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("robot_tasks.id"), unique=True, nullable=False
    )
    incident_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("incidents.id"), nullable=False
    )
    data_origin: Mapped[str] = mapped_column(String(32), nullable=False)
    pose_error_m: Mapped[float] = mapped_column(Double, nullable=False)
    thermal_max_c: Mapped[float] = mapped_column(Double, nullable=False)
    thermal_delta_c: Mapped[float] = mapped_column(Double, nullable=False)
    acoustic_score: Mapped[float] = mapped_column(Double, nullable=False)
    leak_detected: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    artifact_uris_jsonb: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class User(Base):
    __tablename__ = "users"
    __table_args__ = (CheckConstraint(f"role IN ({_USER_ROLES})", name="role_valid"),)

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    username: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    full_name: Mapped[str] = mapped_column(String(128), nullable=False)
    role: Mapped[str] = mapped_column(String(32), nullable=False)
    telegram_user_id: Mapped[int | None] = mapped_column(BigInteger, unique=True)
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("true")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class Approval(Base):
    __tablename__ = "approvals"
    __table_args__ = (
        CheckConstraint(f"required_role IN ({_USER_ROLES})", name="required_role_valid"),
        CheckConstraint(f"status IN ({_APPROVAL_STATUSES})", name="status_valid"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    incident_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("incidents.id"), nullable=False
    )
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    proposed_action_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    proposed_action_jsonb: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    required_role: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    decided_by_user_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id")
    )
    decided_via: Mapped[str | None] = mapped_column(String(32))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    comment: Mapped[str | None] = mapped_column(Text)


class MaintenanceAssignmentRow(Base):
    __tablename__ = "maintenance_assignments"
    __table_args__ = (
        CheckConstraint(f"action_type IN ({_REMEDIATION_ACTIONS})", name="action_type_valid"),
        CheckConstraint(f"status IN ({_MAINTENANCE_STATUSES})", name="status_valid"),
        Index(
            "uq_maintenance_completion_token_hash",
            "completion_token_hash",
            unique=True,
            postgresql_where=text("completion_token_hash IS NOT NULL"),
        ),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    work_order_code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    asset_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("assets.id"), nullable=False
    )
    incident_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("incidents.id")
    )
    approval_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("approvals.id")
    )
    assigned_technician: Mapped[str] = mapped_column(String(128), nullable=False)
    action_type: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    notes: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completion_token_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    completion_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class InventoryItem(Base):
    __tablename__ = "inventory"
    __table_args__ = (
        UniqueConstraint("hospital_id", "sku", name="uq_inventory_hospital_sku"),
        CheckConstraint("qty_available >= 0", name="qty_available_nonneg"),
        CheckConstraint("qty_reserved >= 0", name="qty_reserved_nonneg"),
        CheckConstraint("reorder_level >= 0", name="reorder_level_nonneg"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    hospital_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("hospitals.id"), nullable=False
    )
    sku: Mapped[str] = mapped_column(String(64), nullable=False)
    part_name: Mapped[str] = mapped_column(String(200), nullable=False)
    compatible_asset_types: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    qty_available: Mapped[int] = mapped_column(Integer, nullable=False)
    qty_reserved: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    reorder_level: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    location_bin: Mapped[str | None] = mapped_column(String(64))


class AuditEvent(Base):
    __tablename__ = "audit_events"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    actor_type: Mapped[str] = mapped_column(String(32), nullable=False)
    actor_id: Mapped[str] = mapped_column(String(128), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(64), nullable=False)
    entity_id: Mapped[str] = mapped_column(String(128), nullable=False)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    prev_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    event_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    details_jsonb: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )


class OutboxEvent(Base):
    __tablename__ = "outbox_events"
    __table_args__ = (
        CheckConstraint(f"status IN ({_OUTBOX_STATUSES})", name="status_valid"),
        CheckConstraint("attempts >= 0", name="attempts_nonneg"),
        Index("ix_outbox_events_status_retry", "status", "next_retry_at"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    payload_jsonb: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, server_default=text("'PENDING'")
    )
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    next_retry_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class DeadLetterEvent(Base):
    __tablename__ = "dead_letter_events"

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    source: Mapped[str] = mapped_column(String(64), nullable=False)
    raw_payload: Mapped[str] = mapped_column(Text, nullable=False)
    error_reason: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class VoiceUsageDaily(Base):
    __tablename__ = "voice_usage_daily"
    __table_args__ = (
        CheckConstraint("stt_seconds_used >= 0", name="stt_seconds_nonneg"),
        CheckConstraint("tts_chars_used >= 0", name="tts_chars_nonneg"),
    )

    usage_date: Mapped[date] = mapped_column(Date, primary_key=True)
    stt_seconds_used: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    tts_chars_used: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


AI_READONLY_TABLES: tuple[str, ...] = (
    "hospitals",
    "zones",
    "assets",
    "sensors",
    "sensor_readings",
    "incidents",
    "incident_evidence",
    "robot_fleet",
    "robot_tasks",
    "inspection_reports",
    "approvals",
    "maintenance_assignments",
    "inventory",
    "audit_events",
)
