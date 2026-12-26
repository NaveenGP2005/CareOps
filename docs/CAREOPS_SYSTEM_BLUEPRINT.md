# CAREOPS_SYSTEM_BLUEPRINT.md

**Project:** CareOps — Autonomous Hospital Infrastructure Reliability & Inspection Platform  
**Blueprint Version:** 1.0 (Research Baseline: December 26, 2026)  
**Target Budget:** ₹0 (100% FOSS Local Runtime + Free-Tier Services)  
**Target Domain:** Non-Clinical Hospital Mechanical Plant Rooms (MEP Utilities)

---

## 1. Final Problem Statement, Scope & Exclusions

### Problem Statement
Hospital mechanical plant rooms (chilled-water pumps, chillers, Air Handling Units, water headers, domestic water pumps, and UPS/electrical panels) operate 24x7 to maintain clinical cooling, ASHRAE 170 ventilation/humidity envelopes, backup power, and NABH 6th Edition Facility Management and Safety (`FMS.2`, `FMS.7.b`) compliance. Fault detection and maintenance remain fragmented across noisy local alarms, manual shift logs, and unverified ticket closures.

**CareOps** is an open-source, deterministic Hospital Infrastructure Site Reliability Engineering (SRE) platform that combines continuous telemetry ingestion, deterministic anomaly correlation, bounded AI root-cause investigation, policy-gated autonomous simulated robotic inspection, cryptographically verified human authorization (Telegram and Web Dashboard), and telemetry-gated recovery verification with immutable NABH-aligned incident postmortems.

### MVP Scope
- **Primary MVP Incident:** Progressive drive-end bearing degradation causing sustained abnormal vibration and elevated bearing-housing temperature on Primary Chilled-Water Centrifugal Pump `CHW-PUMP-01` (30 kW, 4-pole 50 Hz, ~1,480 RPM, rigid plinth mount) inside `ROOM_MECH_A`.
- **Companion False-Alarm Proof:** Fixed-Sensor Thermal Drift (`+35°C` sensor bias) independently disproved by the autonomous rover's IR thermal inspection (`~52°C` physical surface temperature), closing the incident as `FALSE_POSITIVE` (`FLAG_SENSOR_DRIFT`) instead of dispatching a blind repair.
- **Post-MVP Expansion Scenarios:** (2) Chiller & AHU cooling degradation (grounded in LBNL FDD + Brick Schema) and (3) Mechanical plant-room water leakage patrol across Rooms A & B.

### Explicit Non-Negotiable Exclusions
1. **No Patient Data (PHI):** Zero EHR/HL7/FHIR ingestion or patient identifiers.
2. **No Clinical Devices or Medical Decisions:** Strictly limited to non-clinical MEP utilities; never monitors or controls ventilators, monitors, or life-support devices.
3. **No Autonomous Physical Actuation:** Neither the LLM nor the inspection rover may shut down pumps, toggle breakers, open/close valves, or modify live facility PLC controls.
4. **No Arbitrary Agent Tool/Shell Access:** The AI layer is strictly read-only and emits typed JSON proposals only.
5. **No Paid Cloud Infrastructure Required:** Core MVP runs locally at ₹0; cloud/K8s artifacts are validated locally (`k3s`/`kind`, `helm lint`, `terraform validate`).

---

## 2. Architecture & Hard Layer Separation

CareOps enforces strict programmatic separation across three planes:

1. **Reasoning Layer (Read-Only AI — `apps/core/ai_investigator/`):**
   - Connects to PostgreSQL ONLY via the restricted `careops_ai_ro` role (`SELECT`-only).
   - Executes a bounded 4-node LangGraph workflow:
     - **Node 1 (Deterministic Context Assembler):** Queries asset metadata, recent telemetry stats, correlated alerts, last 5 work orders, spare-parts stock, rover inspection report (if Pass 2), and top-3 local Markdown SOP chunks. Keeps prompt under 1,200 tokens.
     - **Node 2 (Structured Diagnosis):** Invokes primary `gemini-3.5-flash-lite` (unbilled Free Tier) -> optional Groq fallback -> local Ollama (`qwen3.5:2b`) enforcing `AIInvestigationReport` Pydantic v2 JSON schema.
     - **Node 3 (Grounding Validator):** Deterministically verifies that every ID cited in `supporting_evidence_ids` exists in Node 1's context bundle and rejects prohibited actions. Retries Node 2 up to 2 times; on failure or provider outage (HTTP 429/503), routes to the **Deterministic Rule-Tree Fallback**.
     - **Node 4 (Evidence Sufficiency Gate):** Deterministic policy node outputting `RECOMMEND_ROVER_INSPECTION` (when no physical inspection exists and confidence is below 0.85), `REQUEST_HUMAN_APPROVAL`, or `FLAG_SENSOR_DRIFT`.
2. **Control Layer (Deterministic Backend — `apps/core/`):**
   - Modular monolith in Python 3.12 + FastAPI owning MQTT ingestion, ISO 20816-3 and thermal anomaly detection, alert correlation, optimistic-locked Incident State Machine, Policy Engine, atomic approval token redemption, inventory reservation, recovery verification gate, transactional outbox, and SHA-256 hash-chained `audit_events`.
3. **Execution Layer (Policy-Gated Rover & Human Maintenance):**
   - **Robotics (`robotics/ros2_ws/`):** ROS 2 Jazzy + Nav2 inspection rover (`ROVER-01`) executing policy-signed, geofenced navigation goals with non-contact sensors (simulated thermal IR, RGB camera, acoustic clip) and autonomous return-to-dock.
   - **Maintenance:** Human technicians authorized via Telegram or Dashboard execute work orders and submit completion sign-off, triggering automated recovery verification.

### Zero-AI, Zero-Voice, Zero-Cloud Invariant
With `AI_MODE=OFF`, `VOICE_ENABLED=false`, and `TELEGRAM_ENABLED=false`, CareOps MUST still run the entire closed loop (telemetry ingestion -> anomaly detection -> deduplicated incident -> deterministic rule-tree triage -> rover inspection -> dashboard RBAC approval -> work order -> 60 s telemetry recovery gate -> postmortem).

---

## 3. Pinned Technology Stack & Justification

| Layer | Technology | Rationale & Constraints |
| :--- | :--- | :--- |
| **Backend Core** | Python 3.12, FastAPI, Pydantic v2, `pydantic-settings`, SQLAlchemy 2.x async (`asyncpg`), Alembic, `aiomqtt`, `structlog` | Single modular monolith; avoids premature microservices overhead. |
| **Message Bus** | Eclipse Mosquitto 2.x (MQTT 5.0, QoS 1, topic ACLs, LWT) | ~25 MB RAM; native IoT keepalive & LWT for rover disconnect detection. **NO Kafka/Redpanda in MVP.** |
| **Database** | PostgreSQL 17 (plain native `PARTITION BY RANGE (recorded_at)`) | ACID state machine + JSONB + `SKIP LOCKED` outbox; handles <100M rows/month cleanly. **NO TimescaleDB (avoid non-OSI TSL).** |
| **Frontend UI** | Next.js 15, React, TypeScript (`apps/dashboard/`) | Independent control-plane UI over REST + `WS /ws/live`; live charts, 2D rover map, approvals, postmortems. |
| **AI & ML** | LangGraph + Gemini Free Tier (`gemini-3.5-flash-lite`) / Groq / Ollama (`qwen3.5:2b`) + offline PyTorch/scikit-learn (`ml/`) | Strict schema + grounding validation; zero-LLM deterministic fallback. |
| **Notifications** | Telegram Bot API (`aiogram` or `python-telegram-bot`, `POLLING` locally / `WEBHOOK` prod) | Mobile incident cards, thermal images, <=64-byte opaque inline approval buttons. |
| **Optional Voice** | AssemblyAI (`assemblyai-stt-3-7` / `universal-2` pre-recorded `.ogg`, opt-in `TTS-1.1`) | Strictly gated by `VOICE_ENABLED=true` and daily usage caps. **NEVER call LLM Gateway or Realtime WebSockets.** |
| **Robotics** | ROS 2 Jazzy Jalisco (Ubuntu 24.04 LTS) + Nav2 + `nav2_loopback_sim` (baseline) + Gazebo Harmonic (optional 3D on >=16 GB RAM) | LTS until May 2029; 2D loopback avoids WSLg D3D12 graphics crashes and runs headless in CI. **NO Gazebo Classic (EOL).** |
| **DevOps / SRE** | Docker Compose profiles (`core`, `obs`, `obs-full`, `robotics`), Prometheus, Grafana, OpenTelemetry SDK, GitHub Actions, Helm + local `k3s`/`kind` (Traefik Ingress — **NO Ingress NGINX**), Terraform (`validate`/`plan` only) | Demonstrates production SRE/DevOps patterns at ₹0 spend. |

---

## 4. Digital Twin & Public Datasets Specification

### Data Provenance Invariant
Every sensor reading, inspection report, and ML artifact MUST carry a required `data_origin` enum:
- `PUBLIC_BENCHMARK` — Offline public datasets (never presented as live hospital data).
- `SYNTHETIC_TWIN` — Deterministic plant-room telemetry simulator.
- `SIMULATED_ROBOT` — Simulated ROS 2 / Gazebo / loopback rover inspection telemetry.
- `LIVE_FACILITY_FUTURE` — Reserved for future real BMS/plant integration.

### Synthetic Hospital Plant Room (`hosp_blr_sim_01`)
Standalone containerized service (`simulation/sensor_simulator/`, control plane HTTP on `:8010`), deterministic via `SIM_SEED`, ticking every 5 seconds (`0.2 Hz` x 40 channels = `8 msg/s`; configurable to `1 Hz` = `40 msg/s`):

- **`ROOM_MECH_A` (Chiller & Hydronic Pump Room):**
  - `CHW-PUMP-01` (`brick:Chilled_Water_Pump`, 30 kW, 1,480 RPM, ISO Group 2 Rigid, 6 sensors): `vibration_rms_mms`, `bearing_temp_c`, `motor_surface_temp_c`, `diff_pressure_bar`, `motor_current_a`, `operating_state`
  - `CHW-PUMP-02` (Standby 30 kW pump, 6 sensors): same 6 channels
  - `CHILLER-01` (`brick:Chiller`, 250 TR screw chiller, 6 sensors): `chw_supply_temp_c`, `chw_return_temp_c`, `condenser_pressure_bar`, `power_kw`, `vibration_rms_mms`, `operating_state`
  - `HEADER-MAIN-01` (3 sensors): `flow_lpm`, `header_pressure_bar`, `floor_leak_state`
- **`ROOM_MECH_B` (HVAC / AHU Room):**
  - `AHU-OT-01` & `AHU-ICU-01` (`brick:AHU`, 5 sensors each): `supply_air_temp_c`, `supply_rh_pct`, `filter_dp_pa`, `fan_vibration_rms_mms`, `cooling_valve_pct`
  - `DOM-PUMP-01` (15 kW domestic water booster, 3 sensors): `vibration_rms_mms`, `discharge_pressure_bar`, `floor_leak_state`
- **`ROOM_ELEC_C` (Electrical, UPS & Charging Bay):**
  - `UPS-CRIT-01` (160 kVA UPS, 3 sensors): `battery_temp_c`, `load_pct`, `cabinet_hotspot_c`
  - `PANEL-MDB-01` (2 sensors): `busbar_temp_c`, `room_humidity_pct`
  - `ENV-PLANT-AMB` (1 sensor): `ambient_temp_c` (diurnal curve 24–36°C `[SIMULATOR ASSUMPTION]`)

### Coupled Physics & 7 Injectable Fault Profiles (`POST :8010/faults/inject`)
Latent asset health `d(t) in [0, 1]` couples first-order thermal inertia (`tau_th = 120s` nominal, `45s` demo cooldown) and quadratic vibration growth (`v(t) = v0 + k1 * d(t)^2 + k2 * max(0, c_cav) + eps_v`). The simulator tracks **true physical temperature** separately from **fixed sensor reading** so rover IR inspection can independently expose fixed-sensor drift.
1. `NORMAL`: Healthy diurnal baseline (`CHW-PUMP-01`: `1.0–1.3 mm/s`, `48–54°C` bearing, `52–58°C` motor frame, `2.8–3.2 bar`, `48–52 A`).
2. `GRADUAL_BEARING_DEGRADATION`: Ramps `d(t)` `0 -> 0.85`, lifting vibration (`-> 3.6+ mm/s`), bearing temp (`-> 76+°C`), and current (`-> 56 A`).
3. `SUDDEN_BREAKDOWN`: Step jump to ISO Zone D (`6.8 mm/s`) or header leak (`-1.2 bar` + `floor_leak_state = 1`).
4. `SENSOR_THERMAL_DRIFT`: Biases fixed `bearing_temp_c` by `+35°C` while true physical temperature, vibration, and current stay nominal.
5. `STARTUP_TRANSIENT`: `OFF -> STARTING` spike peaking at `4.2 mm/s` for 15 s before settling into `RUNNING_STEADY` at `1.2 mm/s`.
6. `EQUIPMENT_RECOVERY`: Exponential cooldown/stabilization back into healthy envelope after maintenance completion.
7. `CONCURRENT_INCIDENTS`: Simultaneous `SEV-1` `CHW-PUMP-01` failure and `SEV-3` `AHU-OT-01` filter pressure warning.

### Approved Public Datasets (`datasets/` & `ml/` — Offline Evaluation Only)
- **MIMII Dataset (`6_dB_pump.zip`, `0_dB_pump.zip`, CC BY-SA 4.0):** Trains rover acoustic anomaly autoencoder.
- **HUST Bearing Dataset (`6204`–`6208`, CC0 1.0):** Validates RMS vibration velocity & FFT bearing fault extractor.
- **Induction Motor Thermal Images v3 (Najafi et al., CC BY 4.0):** Benchmarks rover thermal anomaly classifier.
- **LBNL FDD Chiller & Single-Duct AHU (CC BY 4.0):** Post-MVP Scenario 2 HVAC benchmarks & Brick `.ttl` reference.
- **Optional:** BDG2 (diurnal load calibration, CC BY 4.0), BattLeDIM (Scenario 3 hydraulic leak reference, CC BY).
- **Rejected:** UCI AI4I 2020 (synthetic CNC tool wear), CWRU (unlicensed), Paderborn (CC BY-NC 4.0).

---

## 5. Data Contracts, MQTT Topics & AI Output Schema

### MQTT Topic Convention
- Telemetry (Simulator -> Core, QoS 1): `careops/v1/{hospital_id}/{zone_id}/{asset_id}/telemetry`
- Robot Task Command (Core -> Rover, QoS 1): `careops/v1/{hospital_id}/robots/{robot_code}/commands`
- Robot Telemetry / Pose (Rover -> Core, 1 Hz, QoS 0/1): `careops/v1/{hospital_id}/robots/{robot_code}/telemetry`
- Robot Inspection Report (Rover -> Core, QoS 1): `careops/v1/{hospital_id}/robots/{robot_code}/reports`
- Robot Status / LWT (Retained, QoS 1): `careops/v1/{hospital_id}/robots/{robot_code}/status`

### Core JSON Payloads (`packages/careops_schemas/`)

```json
// SensorReading
{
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
  "recorded_at": "2026-12-26T10:15:05Z"
}
```

```json
// InspectionReport
{
  "report_id": "insp_01JH7KE992",
  "robot_task_id": "rtask_01JH7KC401",
  "incident_id": "uuid-1",
  "data_origin": "SIMULATED_ROBOT",
  "captured_at": "2026-12-26T10:17:04Z",
  "pose_error_m": 0.08,
  "thermal_max_c": 77.4,
  "thermal_ambient_c": 30.2,
  "thermal_delta_c": 47.2,
  "thermal_anomaly_class": "BEARING_HOTSPOT_HIGH",
  "acoustic_anomaly_score": 0.89,
  "acoustic_model_source": "MIMII_PUMP_6DB_AE_V1",
  "leak_visual_detected": false,
  "artifacts": {
    "thermal_image_uri": "file:///data/artifacts/INC-2026-0001/thermal.png",
    "rgb_image_uri": "file:///data/artifacts/INC-2026-0001/rgb.png",
    "audio_clip_uri": "file:///data/artifacts/INC-2026-0001/pump_clip.wav"
  }
}
```

```json
// AIInvestigationReport (Strict Pydantic v2 Contract for Node 2 -> Node 3)
{
  "type": "object",
  "required": [
    "incident_id", "pass_type", "investigation_mode", "hypotheses",
    "uncertainty_statement", "recommended_next_step", "proposed_remediation", "briefing_summary"
  ],
  "properties": {
    "incident_id": {"type": "string", "format": "uuid"},
    "pass_type": {"enum": ["INITIAL", "POST_INSPECTION"]},
    "investigation_mode": {"enum": ["LLM_LANGGRAPH", "DETERMINISTIC_FALLBACK"]},
    "hypotheses": {
      "type": "array", "minItems": 1, "maxItems": 3,
      "items": {
        "type": "object",
        "required": ["cause", "confidence", "supporting_evidence_ids", "reasoning"],
        "properties": {
          "cause": {"type": "string", "maxLength": 200},
          "confidence": {"type": "number", "minimum": 0.0, "maximum": 1.0},
          "supporting_evidence_ids": {"type": "array", "items": {"type": "string"}},
          "reasoning": {"type": "string", "maxLength": 500}
        }
      }
    },
    "uncertainty_statement": {"type": "string", "maxLength": 300},
    "recommended_next_step": {"enum": ["RECOMMEND_ROVER_INSPECTION", "REQUEST_HUMAN_APPROVAL", "FLAG_SENSOR_DRIFT"]},
    "proposed_remediation": {
      "type": "object",
      "required": ["action_type", "steps", "spare_parts_skus"],
      "properties": {
        "action_type": {"enum": [
          "SWITCH_TO_STANDBY_AND_REPLACE_BEARING",
          "INSPECT_SENSOR_CALIBRATION",
          "CLEAN_FILTER_AND_CHECK_VALVE",
          "ISOLATE_WATER_LEAK",
          "MANUAL_PLANT_INSPECTION"
        ]},
        "steps": {"type": "array", "items": {"type": "string"}, "maxItems": 6},
        "spare_parts_skus": {"type": "array", "items": {"type": "string"}}
      }
    },
    "briefing_summary": {"type": "string", "maxLength": 600}
  }
}
```
*Grounding Invariant:* Every ID inside `supporting_evidence_ids` MUST exist in the read-only context supplied to Node 2; Node 3 rejects invalid outputs (max 2 retries before routing to the deterministic rule tree).

---

## 6. Deterministic State Machines & Threshold Rules

### MVP Thresholds (`CHW-PUMP-01` — 30 kW, 1,480 RPM, ISO Group 2 Rigid)
- **Authoritative ISO 20816-3:2022 Rules (Evaluated ONLY when `operating_state == RUNNING_STEADY` for >= 3 consecutive 5 s ticks):**
  - Baseline Drift (Criterion II): `value - baseline_mean >= 0.70 mm/s RMS` -> Alert (`SEV-3`).
  - Zone C Warning: `value >= 2.80 mm/s RMS` -> Alert (`SEV-2`).
  - Zone D Critical: `value >= 4.50 mm/s RMS` -> Alert (`SEV-1`).
  - Mechanical alarms are suppressed during `STARTING` and `STOPPING` transients.
- **Labeled Simulator Thermal Rules `[SIMULATOR ASSUMPTION]` (Below API 610 93°C bearing metal cap & IEC 60034-1 Class F 155°C winding cap):**
  - Bearing housing surface Warning: `>= 70.0°C` (`SEV-2`); Critical: `>= 85.0°C` (`SEV-1`).
- **Correlation:** Alerts on the same `asset_id` within a 120-second window correlate into one deduplicated incident, escalating severity if a higher-severity alert arrives.
- **Recovery Verification Gate (`VERIFYING_RECOVERY` -> `CLOSED`):**
  - Requires **both**: (1) `human_signoff_by IS NOT NULL` AND (2) continuous 60-second stabilization window (`>= 12` consecutive valid readings) satisfying `vibration_rms_mms < 2.00` AND `bearing_temp_c < 60.0` AND `quality_flag == 'GOOD'`.
  - Any breach resets the stabilization counter; after 3 failed windows, the incident reverts to `MAINTENANCE_IN_PROGRESS`.

### Legal Incident State Transitions (`apps/core/incidents/state_machine.py`)
- `DETECTED` -> `{TRIAGING}`
- `TRIAGING` -> `{DISPATCHING_ROVER, AWAITING_APPROVAL, FALSE_POSITIVE}`
- `DISPATCHING_ROVER` -> `{INSPECTING, AWAITING_APPROVAL}`
- `INSPECTING` -> `{RE_INVESTIGATING, AWAITING_APPROVAL}`
- `RE_INVESTIGATING` -> `{AWAITING_APPROVAL, FALSE_POSITIVE}`
- `AWAITING_APPROVAL` -> `{APPROVED, ESCALATED, REJECTED}`
- `ESCALATED` -> `{AWAITING_APPROVAL, REJECTED}`
- `APPROVED` -> `{MAINTENANCE_IN_PROGRESS}`
- `MAINTENANCE_IN_PROGRESS` -> `{VERIFYING_RECOVERY}`
- `VERIFYING_RECOVERY` -> `{CLOSED, MAINTENANCE_IN_PROGRESS}`
- Terminal states `{CLOSED, FALSE_POSITIVE, REJECTED}` allow **zero** outbound transitions.

---

## 7. Database Schema & API Contracts

### 14 Core Tables + 3 Operational Support Tables (PostgreSQL 17)
1. `hospitals` (`id`, `code UNIQUE`, `name`, `city`, `nabh_tier`, `created_at`)
2. `zones` (`id`, `hospital_id FK`, `code`, `name`, `zone_type`, `map_bounds_jsonb`, `UNIQUE(hospital_id, code)`)
3. `assets` (`id`, `zone_id FK`, `asset_code UNIQUE`, `brick_class`, `criticality`, `iso_group`, `insulation_class`, `standby_asset_id FK`, `waypoint_jsonb`, `specs_jsonb GIN`, `nabh_tag`)
4. `sensors` (`id`, `asset_id FK`, `sensor_code UNIQUE`, `metric`, `unit`, `warn_threshold`, `crit_threshold`, `baseline_mean`, `is_active`, `INDEX(asset_id, metric)`)
5. `sensor_readings` (`sensor_id FK`, `recorded_at TIMESTAMPTZ`, `value DOUBLE`, `operating_state`, `quality_flag`, `data_origin`, `message_id`) — **Declarative `PARTITION BY RANGE (recorded_at)`**, `PRIMARY KEY (sensor_id, recorded_at)`, `BRIN(recorded_at)`
6. `incidents` (`id`, `incident_number UNIQUE`, `asset_id FK`, `severity`, `state`, `version INT`, `opened_at`, `acknowledged_at`, `mitigated_at`, `closed_at`, `ai_summary_jsonb`, `postmortem_md`) — **Partial unique lock:** `UNIQUE(asset_id) WHERE state NOT IN ('CLOSED','FALSE_POSITIVE','REJECTED')`
7. `incident_evidence` (`id`, `incident_id FK`, `evidence_type`, `data_origin`, `source_ref_id`, `payload_jsonb`, `captured_at`, `INDEX(incident_id, captured_at)`)
8. `robot_fleet` (`id`, `robot_code UNIQUE`, `hospital_id FK`, `status`, `battery_pct`, `pose_jsonb`, `e_stop_active`, `last_heartbeat_at`)
9. `robot_tasks` (`id`, `incident_id FK`, `robot_id FK`, `target_asset_id FK`, `policy_decision_id`, `status`, `priority`, `waypoint_jsonb`, `idempotency_key UNIQUE`, `dispatched_at`, `completed_at`, `failure_reason`)
10. `inspection_reports` (`id`, `robot_task_id FK UNIQUE`, `incident_id FK`, `data_origin`, `pose_error_m`, `thermal_max_c`, `thermal_delta_c`, `acoustic_score`, `leak_detected`, `artifact_uris_jsonb`, `captured_at`)
11. `approvals` (`id`, `incident_id FK`, `token_hash UNIQUE`, `proposed_action_hash`, `required_role`, `status`, `expires_at`, `decided_by_user_id`, `decided_via`, `decided_at`, `comment`)
12. `maintenance_assignments` (`id`, `work_order_code UNIQUE`, `incident_id FK`, `approval_id FK`, `assigned_technician`, `action_type`, `status`, `notes`, `started_at`, `completed_at`)
13. `inventory` (`id`, `hospital_id FK`, `sku`, `part_name`, `compatible_asset_types`, `qty_available CHECK(>=0)`, `qty_reserved`, `reorder_level`, `location_bin`, `UNIQUE(hospital_id, sku)`)
14. `audit_events` (`id BIGSERIAL`, `occurred_at TIMESTAMPTZ`, `actor_type`, `actor_id`, `entity_type`, `entity_id`, `action`, `prev_hash`, `event_hash`, `details_jsonb`) — **Append-only DB trigger blocking `UPDATE`/`DELETE`**
15. Support tables: `users` (`id`, `username`, `role`, `telegram_user_id UNIQUE`, `is_active`), `outbox_events` (`id`, `event_type`, `payload_jsonb`, `status`, `attempts`, `next_retry_at`), `dead_letter_events` (`id`, `source`, `raw_payload`, `error_reason`, `created_at`).
16. DB Security Role: `careops_ai_ro` granted `SELECT` ONLY on read tables, zero `INSERT/UPDATE/DELETE`.

### REST & WebSocket API Contracts (`/api/v1`)
All mutating routes support `Idempotency-Key`, propagate `X-Request-ID` / `traceparent`, and return RFC 7807 error bodies:
- `GET /api/v1/health/live`, `GET /api/v1/health/ready`, `GET /metrics`
- `POST /api/v1/telemetry/readings` (`202 Accepted` — HTTP fallback ingestion)
- `GET /api/v1/assets`, `GET /api/v1/assets/{asset_code}/telemetry`
- `POST /api/v1/incidents`, `GET /api/v1/incidents`, `GET /api/v1/incidents/{id}`
- `POST /api/v1/incidents/{id}/investigate` (triggers Pass 1 / Pass 2 or deterministic fallback)
- `GET /api/v1/incidents/{id}/recovery`, `GET /api/v1/incidents/{id}/postmortem`
- `POST /api/v1/robot-tasks`, `POST /api/v1/robot-tasks/{id}/cancel`, `POST /api/v1/robot-tasks/{id}/report`
- `POST /api/v1/robots/{code}/telemetry`, `POST /api/v1/robots/{code}/e-stop`
- `POST /api/v1/approvals/{token}/decide` (used identically by Telegram bot and Dashboard UI)
- `POST /api/v1/maintenance/{wo_code}/complete`
- `WS /ws/live` (live telemetry updates, incident transitions, and 1 Hz rover pose stream)

---

## 8. Monorepo Structure

```text
CareOps/
├── AGENTS.md                        # Always-on agent invariants
├── packages/
│   └── careops_schemas/             # Shared Pydantic v2 models, enums, MQTT topic helpers
├── apps/
│   ├── core/                        # FastAPI modular monolith
│   │   ├── api/                     # REST & WebSocket routers
│   │   ├── ingestion/               # MQTT worker & HTTP ingestion
│   │   ├── anomaly/                 # ISO 20816-3, thermal, drift & correlation rules
│   │   ├── incidents/               # Optimistic-locked FSM, recovery gate, postmortem
│   │   ├── policy/                  # Deterministic safety & dispatch policy engine
│   │   ├── ai_investigator/         # Bounded 4-node LangGraph + rule-tree fallback
│   │   ├── robot_orchestrator/      # Priority queue, dispatch & rover state tracker
│   │   ├── telegram_bot/            # Polling/webhook bot + secure callback handler
│   │   ├── outbox/                  # Transactional outbox & DLQ worker
│   │   ├── voice/                   # Optional AssemblyAI STT/TTS adapter
│   │   └── db/                      # Async SQLAlchemy, Alembic migrations, seed.py
│   └── dashboard/                   # Next.js 15 + React + TypeScript SRE UI
├── simulation/
│   ├── sensor_simulator/            # Coupled 40-channel Digital Twin (:8010 control API)
│   ├── scenarios/                   # Scripted fault-injection profiles
│   └── knowledge_base/              # Local Markdown NABH & MEP SOPs for RAG
├── robotics/
│   └── ros2_ws/src/
│       ├── careops_description/     # ROVER-01 URDF/Xacro (LiDAR, RGB, IR, battery)
│       ├── careops_sim/             # 2D map (.yaml/.pgm) + Gazebo Harmonic SDF world
│       ├── careops_nav/             # Nav2 params, twist_mux, loopback & Gazebo launches
│       └── careops_bridge/          # MQTT <-> Nav2 bridge + geofence allowlist
├── ml/                              # Offline training/eval (MIMII AE, HUST FFT, Mendeley IR)
├── datasets/                        # README.md, fetch_datasets.py (raw/ & processed/ git-ignored)
├── infrastructure/
│   ├── docker/                      # Dockerfiles
│   ├── mosquitto/                   # mosquitto.conf & topic acl.conf
│   ├── k8s/helm/careops/            # Local k3s/kind Helm chart (Traefik Ingress, HPA, NetPol)
│   └── terraform/                   # Optional AWS Mumbai IaC (validate/plan only)
├── observability/
│   ├── prometheus/                  # Scrape config & SLO burn-rate alert rules
│   ├── grafana/                     # Provisioned SRE & plant-room dashboards
│   └── loki/                        # Optional log stack (--profile obs-full)
├── tests/
│   ├── unit/
│   ├── integration/
│   ├── e2e/
│   ├── robotics/
│   └── chaos/
├── docs/
│   ├── adr/
│   └── CAREOPS_SYSTEM_BLUEPRINT.md
├── .github/workflows/ci.yml
├── docker-compose.yml
├── pyproject.toml
├── Makefile
├── .env.example
├── LICENSE
├── SECURITY.md
└── README.md
```

---

## 9. Configuration, Environment & Hardware Profiles

Typed via `pydantic-settings` in `apps/core/config.py`; zero hardcoded secrets:

```dotenv
CAREOPS_ENV=local
SIM_SEED=42
SIM_TICK_SECONDS=5

DATABASE_URL=postgresql+asyncpg://careops:devpass@careops-db:5432/careops
DATABASE_RO_URL=postgresql+asyncpg://careops_ai_ro:devropass@careops-db:5432/careops

MQTT_HOST=careops-mqtt
MQTT_PORT=1883
MQTT_USER=careops_core
MQTT_PASS=devmqttpass

AI_MODE=CLOUD_WITH_FALLBACK        # OFF | LOCAL_ONLY | CLOUD_WITH_FALLBACK
GEMINI_API_KEY=
GEMINI_MODEL=gemini-3.5-flash-lite
GROQ_API_KEY=
OLLAMA_BASE_URL=[http://host.docker.internal:11434](http://host.docker.internal:11434)
OLLAMA_MODEL=qwen3.5:2b

TELEGRAM_ENABLED=false
TELEGRAM_MODE=POLLING              # POLLING | WEBHOOK
TELEGRAM_BOT_TOKEN=
TELEGRAM_WEBHOOK_SECRET=
TELEGRAM_ADMIN_IDS=

VOICE_ENABLED=false
ASSEMBLYAI_API_KEY=
ASSEMBLYAI_STT_MODEL=assemblyai-stt-3-7
ASSEMBLYAI_MAX_DAILY_SEC=600
ASSEMBLYAI_MAX_DAILY_TTS_CHARS=10000

ROBOT_SIM_MODE=LOOPBACK_2D         # LOOPBACK_2D | GAZEBO_HEADLESS | GAZEBO_GUI
APPROVAL_TTL_SEV1_SEC=900
APPROVAL_TTL_SEV2_SEC=1800
RECOVERY_WINDOW_SEC=60
```

### Laptop RAM Deployment Profiles (Windows 11 + WSL2 + Docker Desktop)
- **8 GB RAM:** Core profile (~0.93 GB) + `ROBOT_SIM_MODE=LOOPBACK_2D` (~0.65 GB). Do NOT run Gazebo GUI, Loki, or local Ollama simultaneously.
- **16 GB RAM:** Core + `obs` profile (Prometheus/Grafana) + `GAZEBO_HEADLESS` or `GAZEBO_GUI` + RViz2 (~7.3–8.9 GB total). Keep AI on Gemini Free Tier / Groq rather than concurrent Ollama.
- **32 GB RAM:** Full stack including `obs-full` (Loki), `GAZEBO_GUI`, and local Ollama (`qwen3.5:2b` / `granite4.2:3b`).

---

## 10. Security, Safety & Fail-Safe Invariants (CI-Enforced)

1. **`careops_ai_ro` Immutability:** Any `INSERT`, `UPDATE`, or `DELETE` attempt using `DATABASE_RO_URL` MUST raise a PostgreSQL permission error.
2. **Telegram Callback Safety:** `InlineKeyboardButton.callback_data` MUST be at most 64 UTF-8 bytes (`apv:{A|R|E|I}:{short_nonce}`), containing opaque tokens only.
3. **Atomic Approval Redemption:** Token lookup (`SHA-256`), `users.telegram_user_id` allowlist, RBAC role check, incident binding, and TTL check execute in one atomic `UPDATE approvals ... WHERE token_hash = :h AND incident_id = :id AND status = 'PENDING' AND expires_at > NOW()`. Concurrent taps produce exactly 1 approval.
4. **Immutable Audit Ledger:** `audit_events` maintains a SHA-256 hash chain (`prev_hash` -> `event_hash`) protected by a PostgreSQL `BEFORE UPDATE OR DELETE` trigger raising an exception.
5. **Robotics Safety Boundaries:** `careops_bridge` rejects waypoints outside `geofence_allowlist.yaml`, enforces `max_vel_x <= 0.5 m/s`, prioritizes `/e_stop` via `twist_mux`, and auto-aborts to Charging Dock when battery drops below `20%`.
6. **AssemblyAI Cost Guard:** Adapter strictly blocks calls when `VOICE_ENABLED=false` or daily sec/char limits are hit, and never invokes LLM Gateway or Realtime WebSockets.

### Fail-Safe Degradation Matrix
| Failure Mode | Deterministic System Behavior |
| :--- | :--- |
| **LLM Provider Down / HTTP 429 / 503** | Node 3 routes cleanly to Deterministic Rule-Tree Fallback; incident progresses uninterrupted. |
| **MQTT Broker Disconnect** | Core reconnects with exponential backoff; HTTP telemetry fallback works; rover LWT triggers `ROVER_OFFLINE` alert and escalates directly to human approval. |
| **Database Transient Outage** | `/health/ready` returns `503`; simulator/ingestion retries idempotently via composite PK `(sensor_id, recorded_at)`. |
| **Telegram Outage** | Transactional outbox retries with backoff; Dashboard UI remains 100% operational for approvals. |
| **Rover Blocked / Low Battery / Lost AMCL** | Task aborts safely, rover returns to dock (or halts on `/e_stop`), partial evidence attaches to incident, and incident transitions to `AWAITING_APPROVAL` for human engineer. |
| **Approval Token Expires** | Expiry sweeper transitions `AWAITING_APPROVAL -> ESCALATED`, invalidates old token, and notifies backup admins. |

---

## 11. Testing & Evaluation Strategy

- **Unit (`tests/unit/`):** Pydantic schemas, ISO 20816-3 & Criterion II rules, startup-transient suppression, FSM illegal transitions, Node 3 AI grounding validator, approval token/RBAC guards (`pytest`).
- **Integration (`tests/integration/`):** Real Docker PostgreSQL 17 + Mosquitto testing reversible Alembic migrations, 50x duplicate MQTT replay (`0` dupes), malformed payload DLQ routing, `careops_ai_ro` write denial, `audit_events` trigger immutability, and 10-way concurrent approval race conditions.
- **Robotics (`tests/robotics/`):** Headless ROS 2 Jazzy `launch_testing` on `nav2_loopback_sim` verifying geofence rejection, nominal arrival (`pose_error_m < 0.20`), dynamic obstacle replanning, blocked-corridor abort, low-battery (`< 20%`) abort, `/e_stop`, and redocking.
- **14-Scenario E2E & Chaos Suite (`tests/e2e/`, `tests/chaos/`):** (1) pump overheat, (2) abnormal vibration, (3) water leakage, (4) chiller cooling degradation, (5) startup-transient false positive, (6) fixed-sensor drift dismissed by rover IR, (7) MQTT restart recovery, (8) DB transient outage, (9) duplicate MQTT replay, (10) concurrent `SEV-1` + `SEV-3`, (11) unauthorized Telegram approval, (12) expired approval escalation, (13) mid-task rover failure, (14) Gemini HTTP 503 failover.
- **Strict Metric Separation:** Offline public-dataset ML accuracy (`ml/`) is logged separately from Digital Twin SRE operational metrics (MTTD, MTTA, MTTM, recovery verification rate, grounding rejection rate). Never report synthetic scores as clinical or live-hospital performance.

---

## 12. Development Milestones & Binary Acceptance Criteria

| Milestone | Phases | Binary Pass / Fail Gate |
| :--- | :--- | :--- |
| **M1 — Digital Twin & Persistence** | 0–1 | `make up` brings healthy PG 17 + Mosquitto + Simulator; 40 channels persist at `0.2 Hz`; 50 replayed duplicate MQTT messages insert `0` duplicates; all 7 fault profiles trigger via HTTP `:8010/faults/inject`. |
| **M2 — Zero-AI SRE Core & Dashboard** | 2 | Injected `CHW-PUMP-01` fault creates `1` deduplicated incident; startup transient creates `0`; dashboard approval issues Work Order + reserves bearings; premature closure blocked until 60 continuous seconds `< 2.0 mm/s` & `< 60°C`. |
| **M3 — Secure Telegram & Optional Voice** | 3 | Authorized engineer approves via inline button (`<=64` bytes); 10 concurrent clicks yield `1` approval; unauthorized user & expired token rejected + audited; system works identically with `VOICE_ENABLED=false`. |
| **M4 — Bounded AI & Offline ML** | 4 | LangGraph outputs schema-valid Pass 1 & Pass 2 JSON; adversarial hallucinated ID is 100% rejected by Node 3; mocked Gemini HTTP 503 fails over cleanly to deterministic rule tree; offline MIMII/HUST/Mendeley metrics logged separately. |
| **M5 — Autonomous ROS 2 Inspection** | 5 | `ROVER-01` undocks, replans around dynamic obstacle (`nav2_loopback_sim` mandatory; Gazebo Harmonic on >=16 GB RAM), inspects `CHW-PUMP-01` (`< 0.20 m`), publishes thermal + RGB + acoustic evidence, and redocks; low-battery & blocked aborts pass automated tests. |
| **M6 — Full Closed Loop, SRE & Demo** | 6–8 | All 14 fault-injection & chaos scenarios pass end to end; Prometheus/Grafana expose MTTD/MTTA/MTTM & SLO error budget; Helm deploys cleanly on local `k3s`; `terraform validate` and public GitHub Actions CI pass at **₹0** total spend. |