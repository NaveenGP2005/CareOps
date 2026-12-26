"""Initial CareOps PostgreSQL 17 schema (14 core + 3 operational tables)."""

import os
from collections.abc import Sequence
from urllib.parse import unquote, urlparse

import sqlalchemy as sa
from alembic import op

from apps.core.config import get_settings
from apps.core.db.models import (
    AI_READONLY_TABLES,
    TERMINAL_INCIDENT_STATES_SQL,
)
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

revision: str = "0001_initial_schema"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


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

_INITIAL_MONTHS = (
    "2026-11-01T00:00:00Z",
    "2026-12-01T00:00:00Z",
    "2027-01-01T00:00:00Z",
    "2027-02-01T00:00:00Z",
    "2027-03-01T00:00:00Z",
)


def _resolve_ro_password() -> str:
    env_pw = os.environ.get("POSTGRES_RO_PASSWORD")
    if env_pw:
        return env_pw
    ro_url = os.environ.get("DATABASE_RO_URL")
    if not ro_url:
        settings = get_settings()
        if settings.DATABASE_RO_URL is not None:
            ro_url = settings.DATABASE_RO_URL.get_secret_value()
    if ro_url:
        parsed = urlparse(ro_url)
        if parsed.password:
            return unquote(parsed.password)
    raise RuntimeError(
        "POSTGRES_RO_PASSWORD or DATABASE_RO_URL (with password) must be set "
        "to provision the `careops_ai_ro` role."
    )


def upgrade() -> None:
    statements: tuple[str, ...] = (
        """
        CREATE TABLE hospitals (
            id UUID PRIMARY KEY,
            code VARCHAR(64) NOT NULL UNIQUE,
            name VARCHAR(200) NOT NULL,
            city VARCHAR(100) NOT NULL,
            nabh_tier VARCHAR(64),
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """,
        """
        CREATE TABLE zones (
            id UUID PRIMARY KEY,
            hospital_id UUID NOT NULL REFERENCES hospitals(id),
            code VARCHAR(64) NOT NULL,
            name VARCHAR(200) NOT NULL,
            zone_type VARCHAR(64) NOT NULL,
            map_bounds_jsonb JSONB NOT NULL DEFAULT '{}'::jsonb,
            CONSTRAINT uq_zones_hospital_code UNIQUE (hospital_id, code)
        )
        """,
        f"""
        CREATE TABLE assets (
            id UUID PRIMARY KEY,
            zone_id UUID NOT NULL REFERENCES zones(id),
            asset_code VARCHAR(64) NOT NULL UNIQUE,
            brick_class VARCHAR(128) NOT NULL,
            criticality VARCHAR(16) NOT NULL,
            iso_group VARCHAR(64),
            insulation_class VARCHAR(32),
            standby_asset_id UUID REFERENCES assets(id),
            waypoint_jsonb JSONB,
            specs_jsonb JSONB NOT NULL DEFAULT '{{}}'::jsonb,
            nabh_tag VARCHAR(64),
            CONSTRAINT ck_assets_criticality_valid CHECK (criticality IN ({_SEVERITIES}))
        )
        """,
        "CREATE INDEX ix_assets_specs_jsonb_gin ON assets USING gin (specs_jsonb)",
        """
        CREATE TABLE sensors (
            id UUID PRIMARY KEY,
            asset_id UUID NOT NULL REFERENCES assets(id),
            sensor_code VARCHAR(64) NOT NULL UNIQUE,
            metric VARCHAR(64) NOT NULL,
            unit VARCHAR(32) NOT NULL,
            warn_threshold DOUBLE PRECISION,
            crit_threshold DOUBLE PRECISION,
            baseline_mean DOUBLE PRECISION,
            is_active BOOLEAN NOT NULL DEFAULT TRUE
        )
        """,
        "CREATE INDEX ix_sensors_asset_metric ON sensors (asset_id, metric)",
        f"""
        CREATE TABLE sensor_readings (
            sensor_id UUID NOT NULL REFERENCES sensors(id),
            recorded_at TIMESTAMPTZ NOT NULL,
            value DOUBLE PRECISION NOT NULL,
            operating_state VARCHAR(32) NOT NULL,
            quality_flag VARCHAR(32) NOT NULL,
            data_origin VARCHAR(32) NOT NULL,
            message_id VARCHAR(128) NOT NULL,
            PRIMARY KEY (sensor_id, recorded_at),
            CONSTRAINT ck_sensor_readings_op_state_valid
                CHECK (operating_state IN ({_OPERATING_STATES})),
            CONSTRAINT ck_sensor_readings_quality_valid
                CHECK (quality_flag IN ({_QUALITY_FLAGS})),
            CONSTRAINT ck_sensor_readings_data_origin_valid
                CHECK (data_origin IN ({_DATA_ORIGINS}))
        ) PARTITION BY RANGE (recorded_at)
        """,
        "CREATE INDEX ix_sensor_readings_recorded_at_brin "
        "ON sensor_readings USING brin (recorded_at)",
        """
        CREATE OR REPLACE FUNCTION ensure_sensor_readings_partition(target_month TIMESTAMPTZ)
        RETURNS TEXT
        LANGUAGE plpgsql
        AS $$
        DECLARE
            start_ts TIMESTAMPTZ;
            end_ts TIMESTAMPTZ;
            part_name TEXT;
        BEGIN
            start_ts := date_trunc('month', target_month AT TIME ZONE 'UTC') AT TIME ZONE 'UTC';
            end_ts := start_ts + INTERVAL '1 month';
            part_name := format(
                'sensor_readings_%s',
                to_char(start_ts AT TIME ZONE 'UTC', 'YYYY_MM')
            );
            EXECUTE format(
                'CREATE TABLE IF NOT EXISTS %I PARTITION OF sensor_readings '
                'FOR VALUES FROM (%L) TO (%L)',
                part_name,
                start_ts,
                end_ts
            );
            RETURN part_name;
        END;
        $$
        """,
        f"""
        CREATE TABLE incidents (
            id UUID PRIMARY KEY,
            incident_number VARCHAR(64) NOT NULL UNIQUE,
            asset_id UUID NOT NULL REFERENCES assets(id),
            severity VARCHAR(16) NOT NULL,
            state VARCHAR(32) NOT NULL,
            version INTEGER NOT NULL DEFAULT 1,
            opened_at TIMESTAMPTZ NOT NULL,
            acknowledged_at TIMESTAMPTZ,
            mitigated_at TIMESTAMPTZ,
            closed_at TIMESTAMPTZ,
            ai_summary_jsonb JSONB,
            postmortem_md TEXT,
            CONSTRAINT ck_incidents_severity_valid CHECK (severity IN ({_SEVERITIES})),
            CONSTRAINT ck_incidents_state_valid CHECK (state IN ({_INCIDENT_STATES})),
            CONSTRAINT ck_incidents_version_positive CHECK (version >= 1)
        )
        """,
        f"""
        CREATE UNIQUE INDEX uq_incidents_one_open_per_asset
            ON incidents (asset_id)
            WHERE state NOT IN ({TERMINAL_INCIDENT_STATES_SQL})
        """,
        f"""
        CREATE TABLE incident_evidence (
            id UUID PRIMARY KEY,
            incident_id UUID NOT NULL REFERENCES incidents(id),
            evidence_type VARCHAR(64) NOT NULL,
            data_origin VARCHAR(32) NOT NULL,
            source_ref_id VARCHAR(128),
            payload_jsonb JSONB NOT NULL DEFAULT '{{}}'::jsonb,
            captured_at TIMESTAMPTZ NOT NULL,
            CONSTRAINT ck_incident_evidence_data_origin_valid
                CHECK (data_origin IN ({_DATA_ORIGINS}))
        )
        """,
        "CREATE INDEX ix_incident_evidence_incident_captured "
        "ON incident_evidence (incident_id, captured_at)",
        f"""
        CREATE TABLE robot_fleet (
            id UUID PRIMARY KEY,
            robot_code VARCHAR(64) NOT NULL UNIQUE,
            hospital_id UUID NOT NULL REFERENCES hospitals(id),
            status VARCHAR(32) NOT NULL,
            battery_pct DOUBLE PRECISION NOT NULL,
            pose_jsonb JSONB,
            e_stop_active BOOLEAN NOT NULL DEFAULT FALSE,
            last_heartbeat_at TIMESTAMPTZ,
            CONSTRAINT ck_robot_fleet_status_valid CHECK (status IN ({_ROBOT_STATUSES})),
            CONSTRAINT ck_robot_fleet_battery_range CHECK (battery_pct >= 0 AND battery_pct <= 100)
        )
        """,
        f"""
        CREATE TABLE robot_tasks (
            id UUID PRIMARY KEY,
            incident_id UUID NOT NULL REFERENCES incidents(id),
            robot_id UUID NOT NULL REFERENCES robot_fleet(id),
            target_asset_id UUID NOT NULL REFERENCES assets(id),
            policy_decision_id VARCHAR(128) NOT NULL,
            status VARCHAR(32) NOT NULL,
            priority INTEGER NOT NULL,
            waypoint_jsonb JSONB NOT NULL,
            idempotency_key VARCHAR(128) NOT NULL UNIQUE,
            dispatched_at TIMESTAMPTZ,
            completed_at TIMESTAMPTZ,
            failure_reason TEXT,
            CONSTRAINT ck_robot_tasks_status_valid CHECK (status IN ({_ROBOT_TASK_STATUSES})),
            CONSTRAINT ck_robot_tasks_priority_range CHECK (priority >= 1 AND priority <= 10)
        )
        """,
        f"""
        CREATE TABLE inspection_reports (
            id UUID PRIMARY KEY,
            robot_task_id UUID NOT NULL UNIQUE REFERENCES robot_tasks(id),
            incident_id UUID NOT NULL REFERENCES incidents(id),
            data_origin VARCHAR(32) NOT NULL,
            pose_error_m DOUBLE PRECISION NOT NULL,
            thermal_max_c DOUBLE PRECISION NOT NULL,
            thermal_delta_c DOUBLE PRECISION NOT NULL,
            acoustic_score DOUBLE PRECISION NOT NULL,
            leak_detected BOOLEAN NOT NULL DEFAULT FALSE,
            artifact_uris_jsonb JSONB NOT NULL DEFAULT '{{}}'::jsonb,
            captured_at TIMESTAMPTZ NOT NULL,
            CONSTRAINT ck_inspection_reports_data_origin_valid
                CHECK (data_origin IN ({_DATA_ORIGINS})),
            CONSTRAINT ck_inspection_reports_pose_error_nonneg CHECK (pose_error_m >= 0),
            CONSTRAINT ck_inspection_reports_acoustic_range
                CHECK (acoustic_score >= 0 AND acoustic_score <= 1)
        )
        """,
        f"""
        CREATE TABLE users (
            id UUID PRIMARY KEY,
            username VARCHAR(64) NOT NULL UNIQUE,
            full_name VARCHAR(128) NOT NULL,
            role VARCHAR(32) NOT NULL,
            telegram_user_id BIGINT UNIQUE,
            is_active BOOLEAN NOT NULL DEFAULT TRUE,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            CONSTRAINT ck_users_role_valid CHECK (role IN ({_USER_ROLES}))
        )
        """,
        f"""
        CREATE TABLE approvals (
            id UUID PRIMARY KEY,
            incident_id UUID NOT NULL REFERENCES incidents(id),
            token_hash VARCHAR(64) NOT NULL UNIQUE,
            proposed_action_hash VARCHAR(64) NOT NULL,
            required_role VARCHAR(32) NOT NULL,
            status VARCHAR(32) NOT NULL,
            expires_at TIMESTAMPTZ NOT NULL,
            decided_by_user_id UUID REFERENCES users(id),
            decided_via VARCHAR(32),
            decided_at TIMESTAMPTZ,
            comment TEXT,
            CONSTRAINT ck_approvals_required_role_valid CHECK (required_role IN ({_USER_ROLES})),
            CONSTRAINT ck_approvals_status_valid CHECK (status IN ({_APPROVAL_STATUSES}))
        )
        """,
        f"""
        CREATE TABLE maintenance_assignments (
            id UUID PRIMARY KEY,
            work_order_code VARCHAR(64) NOT NULL UNIQUE,
            asset_id UUID NOT NULL REFERENCES assets(id),
            incident_id UUID REFERENCES incidents(id),
            approval_id UUID REFERENCES approvals(id),
            assigned_technician VARCHAR(128) NOT NULL,
            action_type VARCHAR(64) NOT NULL,
            status VARCHAR(32) NOT NULL,
            notes TEXT,
            started_at TIMESTAMPTZ,
            completed_at TIMESTAMPTZ,
            CONSTRAINT ck_maintenance_assignments_action_type_valid
                CHECK (action_type IN ({_REMEDIATION_ACTIONS})),
            CONSTRAINT ck_maintenance_assignments_status_valid
                CHECK (status IN ({_MAINTENANCE_STATUSES}))
        )
        """,
        """
        CREATE TABLE inventory (
            id UUID PRIMARY KEY,
            hospital_id UUID NOT NULL REFERENCES hospitals(id),
            sku VARCHAR(64) NOT NULL,
            part_name VARCHAR(200) NOT NULL,
            compatible_asset_types JSONB NOT NULL DEFAULT '[]'::jsonb,
            qty_available INTEGER NOT NULL,
            qty_reserved INTEGER NOT NULL DEFAULT 0,
            reorder_level INTEGER NOT NULL DEFAULT 0,
            location_bin VARCHAR(64),
            CONSTRAINT uq_inventory_hospital_sku UNIQUE (hospital_id, sku),
            CONSTRAINT ck_inventory_qty_available_nonneg CHECK (qty_available >= 0),
            CONSTRAINT ck_inventory_qty_reserved_nonneg CHECK (qty_reserved >= 0),
            CONSTRAINT ck_inventory_reorder_level_nonneg CHECK (reorder_level >= 0)
        )
        """,
        """
        CREATE TABLE audit_events (
            id BIGSERIAL PRIMARY KEY,
            occurred_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            actor_type VARCHAR(32) NOT NULL,
            actor_id VARCHAR(128) NOT NULL,
            entity_type VARCHAR(64) NOT NULL,
            entity_id VARCHAR(128) NOT NULL,
            action VARCHAR(64) NOT NULL,
            prev_hash VARCHAR(64) NOT NULL,
            event_hash VARCHAR(64) NOT NULL UNIQUE,
            details_jsonb JSONB NOT NULL DEFAULT '{}'::jsonb
        )
        """,
        """
        CREATE OR REPLACE FUNCTION prevent_audit_events_mutation()
        RETURNS TRIGGER
        LANGUAGE plpgsql
        AS $$
        BEGIN
            RAISE EXCEPTION 'audit_events is append-only; % is prohibited', TG_OP;
        END;
        $$
        """,
        """
        CREATE TRIGGER trg_audit_events_immutable
            BEFORE UPDATE OR DELETE ON audit_events
            FOR EACH ROW
            EXECUTE FUNCTION prevent_audit_events_mutation()
        """,
        f"""
        CREATE TABLE outbox_events (
            id UUID PRIMARY KEY,
            event_type VARCHAR(64) NOT NULL,
            payload_jsonb JSONB NOT NULL,
            status VARCHAR(32) NOT NULL DEFAULT 'PENDING',
            attempts INTEGER NOT NULL DEFAULT 0,
            next_retry_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            CONSTRAINT ck_outbox_events_status_valid CHECK (status IN ({_OUTBOX_STATUSES})),
            CONSTRAINT ck_outbox_events_attempts_nonneg CHECK (attempts >= 0)
        )
        """,
        "CREATE INDEX ix_outbox_events_status_retry ON outbox_events (status, next_retry_at)",
        """
        CREATE TABLE dead_letter_events (
            id UUID PRIMARY KEY,
            source VARCHAR(64) NOT NULL,
            raw_payload TEXT NOT NULL,
            error_reason TEXT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """,
    )
    for stmt in statements:
        op.execute(stmt)

    for month_iso in _INITIAL_MONTHS:
        op.execute(
            sa.text("SELECT ensure_sensor_readings_partition(CAST(:ts AS TIMESTAMPTZ))").bindparams(
                ts=month_iso
            )
        )

    ro_password = _resolve_ro_password()
    conn = op.get_bind()
    conn.execute(
        sa.text("SELECT set_config('careops.ro_pass', :pw, true)"),
        {"pw": ro_password},
    )
    op.execute(
        """
        DO $$
        DECLARE
            ro_pw TEXT := current_setting('careops.ro_pass', true);
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'careops_ai_ro') THEN
                EXECUTE format(
                    'CREATE ROLE careops_ai_ro LOGIN PASSWORD %L '
                    'NOSUPERUSER NOCREATEDB NOCREATEROLE',
                    ro_pw
                );
            ELSE
                EXECUTE format('ALTER ROLE careops_ai_ro LOGIN PASSWORD %L', ro_pw);
            END IF;
        END;
        $$
        """
    )
    grant_tables = ", ".join(AI_READONLY_TABLES)
    role_grants: tuple[str, ...] = (
        """
        DO $$
        BEGIN
            EXECUTE format('GRANT CONNECT ON DATABASE %I TO careops_ai_ro', current_database());
        END;
        $$
        """,
        "REVOKE ALL ON ALL TABLES IN SCHEMA public FROM careops_ai_ro",
        "REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM careops_ai_ro",
        "REVOKE CREATE ON SCHEMA public FROM careops_ai_ro",
        "GRANT USAGE ON SCHEMA public TO careops_ai_ro",
        f"GRANT SELECT ON TABLE {grant_tables} TO careops_ai_ro",
    )
    for stmt in role_grants:
        op.execute(stmt)


def downgrade() -> None:
    statements: tuple[str, ...] = (
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'careops_ai_ro') THEN
                REVOKE ALL ON ALL TABLES IN SCHEMA public FROM careops_ai_ro;
                REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM careops_ai_ro;
            END IF;
        END;
        $$
        """,
        "DROP TRIGGER IF EXISTS trg_audit_events_immutable ON audit_events",
        "DROP FUNCTION IF EXISTS prevent_audit_events_mutation()",
        "DROP FUNCTION IF EXISTS ensure_sensor_readings_partition(TIMESTAMPTZ)",
        "DROP TABLE IF EXISTS dead_letter_events",
        "DROP TABLE IF EXISTS outbox_events",
        "DROP TABLE IF EXISTS audit_events",
        "DROP TABLE IF EXISTS inventory",
        "DROP TABLE IF EXISTS maintenance_assignments",
        "DROP TABLE IF EXISTS approvals",
        "DROP TABLE IF EXISTS users",
        "DROP TABLE IF EXISTS inspection_reports",
        "DROP TABLE IF EXISTS robot_tasks",
        "DROP TABLE IF EXISTS robot_fleet",
        "DROP TABLE IF EXISTS incident_evidence",
        "DROP TABLE IF EXISTS incidents",
        "DROP TABLE IF EXISTS sensor_readings",
        "DROP TABLE IF EXISTS sensors",
        "DROP TABLE IF EXISTS assets",
        "DROP TABLE IF EXISTS zones",
        "DROP TABLE IF EXISTS hospitals",
    )
    for stmt in statements:
        op.execute(stmt)
