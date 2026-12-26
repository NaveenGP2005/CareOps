"""Unit tests for shared Pydantic v2 schemas, enums, MQTT topics, and Phase 0 health API."""

from copy import deepcopy
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from apps.core.config import Settings, get_settings
from apps.core.main import create_app
from careops_schemas import (
    AIInvestigationReport,
    AlertEvent,
    ApprovalDecision,
    DataOrigin,
    EquipmentMetadata,
    IncidentState,
    IncidentSummary,
    InspectionReport,
    InvestigationMode,
    InvestigationPassType,
    MaintenanceAssignment,
    MaintenanceStatus,
    OperatingState,
    QualityFlag,
    RecommendedNextStep,
    RecoveryVerification,
    RemediationActionType,
    RobotStatus,
    RobotTask,
    RobotTaskStatus,
    SensorReading,
    Severity,
    robot_commands_topic,
    robot_reports_topic,
    robot_status_topic,
    robot_telemetry_topic,
    telemetry_topic,
)


def _sensor_reading_payload() -> dict:
    return {
        "schema_version": "1.0",
        "message_id": "msg_01JH7K9X2A8B4C6D",
        "data_origin": "SYNTHETIC_TWIN",
        "hospital_id": "hosp_blr_sim_01",
        "zone_id": "ROOM_MECH_A",
        "asset_id": "CHW-PUMP-01",
        "sensor_id": "SENS-CHW01-VIB-DE",
        "metric": "vibration_rms_mms",
        "value": 3.64,
        "unit": "mm/s",
        "operating_state": "RUNNING_STEADY",
        "quality_flag": "GOOD",
        "recorded_at": "2026-12-26T10:15:05Z",
    }


def _equipment_metadata_payload() -> dict:
    return {
        "data_origin": "SYNTHETIC_TWIN",
        "hospital_id": "hosp_blr_sim_01",
        "zone_id": "ROOM_MECH_A",
        "asset_id": "CHW-PUMP-01",
        "brick_class": "brick:Chilled_Water_Pump",
        "criticality": "SEV-1",
        "iso_group": "ISO_20816_3_GROUP_2_RIGID",
        "insulation_class": "Class F",
        "standby_asset_id": "CHW-PUMP-02",
        "rated_power_kw": 30.0,
        "rated_rpm": 1480.0,
        "waypoint": {"x": 4.2, "y": 2.1, "yaw": 1.57},
        "specs": {"mount": "rigid_plinth", "hz": 50},
        "nabh_tag": "FMS.7.b",
    }


def _alert_event_payload() -> dict:
    return {
        "alert_id": "alrt_01JH7K9Z11",
        "data_origin": "SYNTHETIC_TWIN",
        "hospital_id": "hosp_blr_sim_01",
        "zone_id": "ROOM_MECH_A",
        "asset_id": "CHW-PUMP-01",
        "sensor_id": "SENS-CHW01-VIB-DE",
        "metric": "vibration_rms_mms",
        "value": 3.64,
        "unit": "mm/s",
        "threshold": 2.8,
        "rule_id": "ISO_20816_3_ZONE_C",
        "severity": "SEV-2",
        "operating_state": "RUNNING_STEADY",
        "message": "CHW-PUMP-01 vibration exceeded ISO 20816-3 Zone C (2.80 mm/s RMS).",
        "source_message_id": "msg_01JH7K9X2A8B4C6D",
        "triggered_at": "2026-12-26T10:15:10Z",
    }


def _incident_summary_payload() -> dict:
    return {
        "incident_id": str(uuid4()),
        "incident_number": "INC-2026-0001",
        "data_origin": "SYNTHETIC_TWIN",
        "hospital_id": "hosp_blr_sim_01",
        "zone_id": "ROOM_MECH_A",
        "asset_id": "CHW-PUMP-01",
        "severity": "SEV-2",
        "state": "AWAITING_APPROVAL",
        "version": 3,
        "opened_at": "2026-12-26T10:15:12Z",
        "recommended_next_step": "REQUEST_HUMAN_APPROVAL",
        "briefing_summary": "Elevated drive-end vibration and bearing housing temperature.",
        "postmortem_available": False,
    }


def _robot_task_payload() -> dict:
    return {
        "robot_task_id": "rtask_01JH7KC401",
        "incident_id": str(uuid4()),
        "data_origin": "SIMULATED_ROBOT",
        "robot_code": "ROVER-01",
        "target_asset_id": "CHW-PUMP-01",
        "policy_decision_id": "pol_01JH7KC399",
        "status": "DISPATCHED",
        "priority": 1,
        "waypoint": {"x": 4.2, "y": 2.1, "yaw": 1.57},
        "idempotency_key": "idem_rtask_01JH7KC401",
        "dispatched_at": "2026-12-26T10:16:00Z",
    }


def _inspection_report_payload() -> dict:
    return {
        "report_id": "insp_01JH7KE992",
        "robot_task_id": "rtask_01JH7KC401",
        "incident_id": str(uuid4()),
        "data_origin": "SIMULATED_ROBOT",
        "captured_at": "2026-12-26T10:17:04Z",
        "pose_error_m": 0.08,
        "thermal_max_c": 77.4,
        "thermal_ambient_c": 30.2,
        "thermal_delta_c": 47.2,
        "thermal_anomaly_class": "BEARING_HOTSPOT_HIGH",
        "acoustic_anomaly_score": 0.89,
        "acoustic_model_source": "MIMII_PUMP_6DB_AE_V1",
        "leak_visual_detected": False,
        "artifacts": {
            "thermal_image_uri": "file:///data/artifacts/INC-2026-0001/thermal.png",
            "rgb_image_uri": "file:///data/artifacts/INC-2026-0001/rgb.png",
            "audio_clip_uri": "file:///data/artifacts/INC-2026-0001/pump_clip.wav",
        },
    }


def _maintenance_assignment_payload() -> dict:
    return {
        "work_order_code": "WO-2026-0001",
        "incident_id": str(uuid4()),
        "approval_id": str(uuid4()),
        "data_origin": "SYNTHETIC_TWIN",
        "asset_id": "CHW-PUMP-01",
        "assigned_technician": "tech_ravi_01",
        "action_type": "SWITCH_TO_STANDBY_AND_REPLACE_BEARING",
        "status": "OPEN",
        "spare_parts_skus": ["BRG-6208-2RS"],
        "notes": "Lockout/tagout required before coupling inspection.",
    }


def _recovery_verification_payload() -> dict:
    return {
        "incident_id": str(uuid4()),
        "work_order_code": "WO-2026-0001",
        "data_origin": "SYNTHETIC_TWIN",
        "human_signoff_by": "eng_anita_01",
        "window_required_sec": 60,
        "consecutive_good_readings": 12,
        "required_good_readings": 12,
        "vibration_rms_mms": 1.18,
        "bearing_temp_c": 51.4,
        "all_readings_good": True,
        "failed_window_count": 0,
        "verified": True,
        "evaluated_at": "2026-12-26T10:45:00Z",
    }


def _ai_report_payload() -> dict:
    return {
        "incident_id": str(uuid4()),
        "pass_type": "POST_INSPECTION",
        "investigation_mode": "LLM_LANGGRAPH",
        "hypotheses": [
            {
                "cause": "Drive-end bearing wear on CHW-PUMP-01",
                "confidence": 0.91,
                "supporting_evidence_ids": ["msg_01JH7K9X2A8B4C6D", "insp_01JH7KE992"],
                "reasoning": "Vibration, fixed bearing temp, and rover IR hotspot concur.",
            }
        ],
        "uncertainty_statement": "Exact cage vs. raceway failure requires teardown.",
        "recommended_next_step": "REQUEST_HUMAN_APPROVAL",
        "proposed_remediation": {
            "action_type": "SWITCH_TO_STANDBY_AND_REPLACE_BEARING",
            "steps": [
                "Switch load to standby pump CHW-PUMP-02.",
                "Isolate and LOTO CHW-PUMP-01.",
                "Replace drive-end bearing and re-align coupling.",
            ],
            "spare_parts_skus": ["BRG-6208-2RS"],
        },
        "briefing_summary": "Physical IR confirms bearing overheating; recommend human approval.",
    }


def test_shared_enums_match_blueprint() -> None:
    assert {e.value for e in DataOrigin} == {
        "PUBLIC_BENCHMARK",
        "SYNTHETIC_TWIN",
        "SIMULATED_ROBOT",
        "LIVE_FACILITY_FUTURE",
    }
    assert {e.value for e in Severity} == {"SEV-1", "SEV-2", "SEV-3"}
    assert {e.value for e in ApprovalDecision} == {"APPROVE", "REJECT", "ESCALATE", "INFO"}
    assert {e.value for e in RecommendedNextStep} == {
        "RECOMMEND_ROVER_INSPECTION",
        "REQUEST_HUMAN_APPROVAL",
        "FLAG_SENSOR_DRIFT",
    }
    assert {e.value for e in RemediationActionType} == {
        "SWITCH_TO_STANDBY_AND_REPLACE_BEARING",
        "INSPECT_SENSOR_CALIBRATION",
        "CLEAN_FILTER_AND_CHECK_VALVE",
        "ISOLATE_WATER_LEAK",
        "MANUAL_PLANT_INSPECTION",
    }
    assert len(IncidentState) == 13
    assert OperatingState.RUNNING_STEADY in OperatingState
    assert QualityFlag.GOOD in QualityFlag
    assert RobotStatus.DOCKED in RobotStatus
    assert InvestigationPassType.INITIAL in InvestigationPassType
    assert InvestigationMode.DETERMINISTIC_FALLBACK in InvestigationMode
    assert RobotTaskStatus.DISPATCHED in RobotTaskStatus
    assert MaintenanceStatus.OPEN in MaintenanceStatus


def test_valid_canonical_models() -> None:
    reading = SensorReading.model_validate(_sensor_reading_payload())
    assert reading.data_origin == DataOrigin.SYNTHETIC_TWIN
    assert reading.recorded_at.tzinfo == UTC

    meta = EquipmentMetadata.model_validate(_equipment_metadata_payload())
    assert meta.criticality == Severity.SEV_1

    alert = AlertEvent.model_validate(_alert_event_payload())
    assert alert.severity == Severity.SEV_2

    summary = IncidentSummary.model_validate(_incident_summary_payload())
    assert summary.state == IncidentState.AWAITING_APPROVAL

    task = RobotTask.model_validate(_robot_task_payload())
    assert task.data_origin == DataOrigin.SIMULATED_ROBOT

    report = InspectionReport.model_validate(_inspection_report_payload())
    assert report.acoustic_anomaly_score == pytest.approx(0.89)

    wo = MaintenanceAssignment.model_validate(_maintenance_assignment_payload())
    assert wo.action_type == RemediationActionType.SWITCH_TO_STANDBY_AND_REPLACE_BEARING

    recovery = RecoveryVerification.model_validate(_recovery_verification_payload())
    assert recovery.verified is True

    ai_report = AIInvestigationReport.model_validate(_ai_report_payload())
    assert ai_report.recommended_next_step == RecommendedNextStep.REQUEST_HUMAN_APPROVAL


@pytest.mark.parametrize(
    ("model_cls", "payload_fn"),
    [
        (SensorReading, _sensor_reading_payload),
        (EquipmentMetadata, _equipment_metadata_payload),
        (AlertEvent, _alert_event_payload),
        (IncidentSummary, _incident_summary_payload),
        (RobotTask, _robot_task_payload),
        (InspectionReport, _inspection_report_payload),
        (MaintenanceAssignment, _maintenance_assignment_payload),
        (RecoveryVerification, _recovery_verification_payload),
    ],
)
def test_data_origin_is_required_and_enforced(model_cls, payload_fn) -> None:
    missing = payload_fn()
    missing.pop("data_origin")
    with pytest.raises(ValidationError):
        model_cls.model_validate(missing)

    invalid = payload_fn()
    invalid["data_origin"] = "REAL_HOSPITAL_PRODUCTION"
    with pytest.raises(ValidationError):
        model_cls.model_validate(invalid)


def test_invalid_sensor_reading_payloads() -> None:
    # Extra field forbidden
    extra = _sensor_reading_payload()
    extra["patient_id"] = "forbidden"
    with pytest.raises(ValidationError):
        SensorReading.model_validate(extra)

    # Naive timestamp rejected
    naive = _sensor_reading_payload()
    naive["recorded_at"] = datetime(2026, 12, 26, 10, 15, 5)
    with pytest.raises(ValidationError):
        SensorReading.model_validate(naive)

    # Non-finite float rejected
    nan_payload = _sensor_reading_payload()
    nan_payload["value"] = float("nan")
    with pytest.raises(ValidationError):
        SensorReading.model_validate(nan_payload)

    # Invalid enum rejected
    bad_enum = _sensor_reading_payload()
    bad_enum["operating_state"] = "UNKNOWN"
    with pytest.raises(ValidationError):
        SensorReading.model_validate(bad_enum)


def test_invalid_inspection_and_ai_reports() -> None:
    bad_score = _inspection_report_payload()
    bad_score["acoustic_anomaly_score"] = 1.25
    with pytest.raises(ValidationError):
        InspectionReport.model_validate(bad_score)

    bad_pose = _inspection_report_payload()
    bad_pose["pose_error_m"] = -0.1
    with pytest.raises(ValidationError):
        InspectionReport.model_validate(bad_pose)

    # Empty hypotheses rejected
    no_hyp = _ai_report_payload()
    no_hyp["hypotheses"] = []
    with pytest.raises(ValidationError):
        AIInvestigationReport.model_validate(no_hyp)

    # More than 3 hypotheses rejected
    too_many_hyp = _ai_report_payload()
    base_hyp = too_many_hyp["hypotheses"][0]
    too_many_hyp["hypotheses"] = [deepcopy(base_hyp) for _ in range(4)]
    with pytest.raises(ValidationError):
        AIInvestigationReport.model_validate(too_many_hyp)

    # More than 6 remediation steps rejected
    too_many_steps = _ai_report_payload()
    too_many_steps["proposed_remediation"]["steps"] = [f"step {i}" for i in range(7)]
    with pytest.raises(ValidationError):
        AIInvestigationReport.model_validate(too_many_steps)

    # Confidence out of bounds rejected
    bad_conf = _ai_report_payload()
    bad_conf["hypotheses"][0]["confidence"] = -0.05
    with pytest.raises(ValidationError):
        AIInvestigationReport.model_validate(bad_conf)

    # Extra unknown field rejected in AI contract
    extra_ai = _ai_report_payload()
    extra_ai["execute_shell"] = "rm -rf /"
    with pytest.raises(ValidationError):
        AIInvestigationReport.model_validate(extra_ai)


def test_mqtt_topic_builders() -> None:
    assert (
        telemetry_topic("hosp_blr_sim_01", "ROOM_MECH_A", "CHW-PUMP-01")
        == "careops/v1/hosp_blr_sim_01/ROOM_MECH_A/CHW-PUMP-01/telemetry"
    )
    assert (
        robot_commands_topic("hosp_blr_sim_01", "ROVER-01")
        == "careops/v1/hosp_blr_sim_01/robots/ROVER-01/commands"
    )
    assert (
        robot_telemetry_topic("hosp_blr_sim_01", "ROVER-01")
        == "careops/v1/hosp_blr_sim_01/robots/ROVER-01/telemetry"
    )
    assert (
        robot_reports_topic("hosp_blr_sim_01", "ROVER-01")
        == "careops/v1/hosp_blr_sim_01/robots/ROVER-01/reports"
    )
    assert (
        robot_status_topic("hosp_blr_sim_01", "ROVER-01")
        == "careops/v1/hosp_blr_sim_01/robots/ROVER-01/status"
    )


@pytest.mark.parametrize("bad_segment", ["", " ", "ROOM/A", "ROOM+", "ROOM#", "ROOM A"])
def test_mqtt_topic_builders_reject_injection(bad_segment: str) -> None:
    with pytest.raises(ValueError):
        telemetry_topic("hosp_blr_sim_01", bad_segment, "CHW-PUMP-01")
    with pytest.raises(ValueError):
        robot_commands_topic("hosp_blr_sim_01", bad_segment)


def test_core_health_endpoints() -> None:
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: Settings(
        _env_file=None,
        CAREOPS_ENV="test",
        AI_MODE="OFF",
        VOICE_ENABLED=False,
        DATABASE_URL=None,
        MQTT_HOST=None,
    )
    client = TestClient(app)

    live = client.get("/api/v1/health/live")
    assert live.status_code == 200
    body = live.json()
    assert body["status"] == "live"
    assert body["ai_mode"] == "OFF"
    assert body["voice_enabled"] is False
    assert body["data_origin"] == DataOrigin.SYNTHETIC_TWIN

    ready = client.get("/api/v1/health/ready")
    assert ready.status_code == 503
    assert ready.json()["status"] == "not_ready"
    assert ready.json()["checks"] == {
        "database": "unconfigured",
        "mqtt": "unconfigured",
    }

