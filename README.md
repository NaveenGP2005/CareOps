<div align="center">

# CareOps

**Autonomous Hospital Infrastructure Reliability & Inspection Platform**

Non-clinical MEP utilities · Zero PHI · Zero Autonomous Actuation · **₹0 Local Runtime**

[![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-Control%20Plane-009688?style=flat-square&logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![Next.js 15](https://img.shields.io/badge/Next.js%2015-ISA--101%20HMI-000000?style=flat-square&logo=next.js&logoColor=white)](https://nextjs.org/)
[![ROS 2 Jazzy](https://img.shields.io/badge/ROS%202-Jazzy%20%2B%20Nav2-22314E?style=flat-square&logo=ros&logoColor=white)](https://docs.ros.org/en/jazzy/)
[![PostgreSQL 17](https://img.shields.io/badge/PostgreSQL-17%20Partitioned-4169E1?style=flat-square&logo=postgresql&logoColor=white)](https://www.postgresql.org/)
[![License: Apache 2.0](https://img.shields.io/badge/License-Apache%202.0-10B981?style=flat-square)](LICENSE)

<br />

![CareOps ISA-101 HMI — Autonomous Rover Dispatch and Read-Only AI Dossier](docs/screenshots/careops-2.png)

*Live fault on `CHW-PUMP-01` (`77.6 °C` · `3.83 mm/s`): `ROVER-01` dispatches along the plant-room CAD floorplan with a 60° thermal IR FOV cone while the read-only LangGraph AI investigator (`LLM_LANGGRAPH`) produces a grounded `INITIAL` dossier.*

</div>

---

## Why CareOps Exists

Hospitals run on unglamorous, mission-critical **non-clinical MEP infrastructure** — chilled-water pumps, chillers, OT/ICU AHUs, domestic pumps, UPS banks, and main distribution boards. When a bearing degrades at 02:00 AM, teams either miss slow drift until failure or chase false positives caused by startup transients and drifting fixed sensors.

CareOps treats hospital plant rooms like production infrastructure with **Site Reliability Engineering (SRE) discipline**:

1. **Deterministic Detection** — ISO 20816-3 Group 2 Rigid vibration rules, thermal limits, and transient suppression over 40 MQTT channels.
2. **Bounded Read-Only AI** — A 4-node LangGraph investigator (`careops_ai_ro` SELECT-only DB role) with grounding validation and deterministic rule-tree fallback.
3. **Physical Verification Before Action** — An autonomous ROS 2 Jazzy inspection rover (`ROVER-01`) verifies suspected hotspots with thermal IR, RGB, and acoustic sensing to dismiss fixed-sensor drift before waking engineers for repairs.
4. **Cryptographic Human-in-the-Loop** — Single-use, RBAC-verified, incident-bound approval and work-order completion tokens on both the HMI dashboard and Telegram (including negation-guarded **Voice-to-Confirm**).
5. **Verified Recovery & Auditability** — A strict 60-second (12 consecutive clean ticks) elapsed recovery gate blocks premature closure; every transition is SHA-256 hash-chained inside an immutable PostgreSQL `audit_events` log and compiled into a NABH-aligned postmortem.

---

## Visual Walkthrough

### 1. Autonomous Fault Detection & Rover Dispatch (`INC-2026-11E193`)

![Active fault detection and ROVER-01 dispatch](docs/screenshots/careops-2.png)

- **ISA-101 High-Performance HMI:** Matte obsidian canvas (`#09090B` / `#101013`), `IBM Plex Sans` + `JetBrains Mono` (`tabular-nums`), and semantic-only status color (`#10B981` nominal, `#38BDF8` active rover/vibration, `#F59E0B` warning/temp, `#EF4444` critical/E-Stop).
- **Architectural CAD Floorplan:** 24m × 14m plant room (`ROOM_MECH_A`, `ROOM_MECH_B`, `ROOM_ELEC_C`) with custom vector equipment glyphs, charging dock, fading cyan trajectory trail, and a translucent **60° thermal IR FOV scanning cone**.
- **Precision Oscilloscope:** Real-time WebSocket traces with `ISO C 2.8 mm/s`, `ISO D 4.5 mm/s`, and `70°C WARN` threshold bands.
- **Grounded AI Dossier:** `INITIAL` pass via `LLM_LANGGRAPH` citing exact sensor and maintenance history IDs (`SENS-CHW01-VIB-DE`, `WO-HIST-2026-0003`) before routing strictly to `RECOMMEND_ROVER_INSPECTION`.

---

### 2. Physical Evidence, Field Voice Notes & 60s Recovery Gate (`INC-2026-C1EC0C`)

![Post-inspection evidence, Field Voice Notes, and passed 60s recovery gate](docs/screenshots/careops-1.png)

- **Rover Inspection Artifacts:** Side-by-side **Thermal IR** and **RGB** captures (`IR MAX 76.2°`, `DELTA 45.9°`, `ACOUSTIC 0.91`, `POSE ERR 0.05m`) stored via decoupled ROS 2 sensor nodes and opened in a click-to-zoom lightbox.
- **Dedicated Field Voice Notes Panel:** Pre-recorded Telegram `.ogg` voice notes transcribed via AssemblyAI are pinned separately from repeating alarm chips — showing speaker ID, duration, timestamp, and full transcript.
- **Verified Recovery Gate:** After repair completion, the oscilloscope cools back to `VIB 1.20 mm/s` / `BRG 53.3 °C`, and the segmented **60s Recovery Gate** reaches **`13/12` clean ticks (`Failed: 0/3`)** before allowing closure.

---

### 3. Mobile Telegram Loop & Safe Voice-to-Confirm (`WO-2026-3D3D2F`)

<table>
  <tr>
    <td width="300" align="center" valign="top">
      <img src="docs/screenshots/careops-3.jpeg" alt="CareOps Telegram bot approval, voice-to-confirm, and work order lifecycle" width="260" />
    </td>
    <td valign="top">
      <br />
      <strong>End-to-end mobile incident control without bypassing security gates:</strong>
      <br /><br />
      <ul>
        <li><strong>Rich Triage Card:</strong> Incident ID, asset, severity, AI summary, reserved spare stock (<code>BRG-SKF-6208-2RS: 4 avail / 0 resv</code>), explicit <code>Data Origin: SYNTHETIC_TWIN</code>, and opaque inline buttons (<code>apv:{A|R|E|I}:{nonce}</code>, strictly <code>&lt;= 64</code> UTF-8 bytes).</li>
        <li><strong>Field Observations Logged:</strong> <em>"Drive and bearing housing on chilled water pump 1 is noticeably hot with metallic grinding."</em> attaches directly as <code>VOICE_NOTE</code> evidence on <code>INC-2026-C1EC0C</code>.</li>
        <li><strong>Negation Guard Works:</strong> <em>"Do not approve the work order yet. Hold on."</em> logs the transcript with <strong>zero</strong> action button attached.</li>
        <li><strong>Voice-to-Confirm Safety Gate:</strong> Spoken <em>"Approve work order."</em> or <em>"Repair is complete. Bearing replaced."</em> <strong>never</strong> mutates state directly from raw STT text — Telegram replies with <code>Safety gate: tap below to cryptographically confirm:</code> and attaches the single-use button.</li>
        <li><strong>Work Order &amp; Closure:</strong> Dispatches <code>WO-2026-3D3D2F</code> with step-by-step checklist, reserved parts, single-use <code>Mark Repair Complete</code> button (<code>wo:C:{nonce}</code>), and final <code>[INCIDENT_CLOSED_POSTMORTEM]</code> alert.</li>
      </ul>
    </td>
  </tr>
</table>

---

## Architecture & Hard Layer Separation

```mermaid
flowchart LR
    SIM["Digital Twin Simulator<br/>(40 ch, :8010, careops_iot)"] -- "MQTT QoS 1" --> MQTT(("Mosquitto 2.x<br/>Topic ACLs + LWT"))
    MQTT --> ING["Ingestion Worker<br/>(ISO 20816-3 + Correlation)"]
    ING --> DB[("PostgreSQL 17<br/>Native Range Partitions<br/>+ Hash-Chained audit_events")]
    DB -- "SELECT-only (careops_ai_ro)" --> AI["4-Node LangGraph AI<br/>(Node 3 Grounding + Fallback)"]
    API["Core Control API<br/>(FastAPI, FSM, Policy Gate,<br/>/metrics, WS /ws/live)"] --> DB
    API --> UI["Next.js 15 HMI<br/>(:3001, CAD Map + E-Stop)"]
    API --> NOTIF["Notifier Worker<br/>(Outbox + Expiry + Telegram<br/>+ AssemblyAI Voice)"]
    API -- "Policy-signed commands" --> MQTT --> ROVER["ROVER-01 (ROS 2 Jazzy)<br/>(LOOPBACK_2D, careops_iot ONLY)"]
    ROVER -- "IR / RGB / Acoustic" --> MQTT
    PROM["Prometheus (:9090)"] -- "scrape /metrics" --> API
    GRAF["Grafana (:3002)"] --> PROM
```

| Layer | Directory | Responsibility & Hard Boundary |
| :--- | :--- | :--- |
| **Reasoning Layer (AI)** | `apps/core/ai_investigator/` | Strictly read-only (`careops_ai_ro` DB role). Outputs schema-validated `AIInvestigationReport` JSON only. Never writes DB state, never calls actuators, never runs shell commands. |
| **Control Layer (Backend)** | `apps/core/` | Deterministic FastAPI FSM, ISO 20816-3 detection, Policy Gate, atomic single-use RBAC approvals, frozen `proposed_action_hash`, 60s recovery gate, transactional outbox, and SHA-256 hash-chained `audit_events`. |
| **Execution Layer (Rover / Ops)** | `robotics/ros2_ws/` | `ROVER-01` runs geofenced, velocity-capped (`<= 0.50 m/s`), `/e_stop`-prioritized inspections inside `careops_iot` with **zero PostgreSQL access**. Humans authorize and sign off maintenance work orders. |

---

## Honest Scope & Data Provenance

Every telemetry reading, evidence item, and API response carries an explicit `data_origin` enum so simulated data is **never** misrepresented as real hospital telemetry:

| Origin Tag | What It Represents | What It Is NOT |
| :--- | :--- | :--- |
| `SYNTHETIC_TWIN` | Deterministic coupled-physics plant-room simulator (`SIM_SEED=42`, `:8010`, 10 Brick-aligned assets, 40 channels). | Real hospital BMS data. |
| `PUBLIC_BENCHMARK` | Offline CC-licensed datasets (`MIMII`, `HUST`, `Mendeley Thermal v3`) fetched on demand via `datasets/fetch_datasets.py`. | Live hospital telemetry or clinical measurements. |
| `SIMULATED_ROBOT` | ROS 2 Jazzy `ROVER-01` (pinned `ros:jazzy-ros-base` digest, 20 Hz differential-drive `/cmd_vel -> twist_mux -> /odom` + TF, decoupled `thermal_sensor_node` with `FOV <= 60°` / `range <= 2.2 m` / `σ = 0.5°C`). Live acoustic scores emit `DETERMINISTIC_SPECTRAL_FALLBACK` unless a verified `.npz` `MIMII_PUMP_6DB` artifact is set via `ACOUSTIC_MODEL_PATH`. | Physical robot hardware or unverified live AE claims. |
| `LIVE_FACILITY_FUTURE` | Reserved schema contract for future BMS integration. | Implemented today. |

---

## Quickstart by Laptop RAM Profile

| Profile | RAM Needed | Command | Includes |
| :--- | :--- | :--- | :--- |
| **Core** | 8 GB | `docker compose --profile core up -d --build --wait` | PG 17, Mosquitto, Core API (`:8000`), Ingestion, Notifier, Simulator (`:8010`), Dashboard (`:3001`) |
| **Core + Robotics** | 8–12 GB | `docker compose --profile core --profile robotics up -d --build --wait` | Adds `ROVER-01` (`LOOPBACK_2D`, `~120 MiB` RSS) |
| **Full Stack (+ Obs)** | 16 GB+ | `docker compose --profile core --profile robotics --profile obs up -d --build --wait` | Adds Prometheus (`:9090`) & Grafana (`:3002`, anonymous Viewer) |

Default `.env.example` flags are **100% offline-safe and ₹0**:

```dotenv
AI_MODE=OFF
TELEGRAM_ENABLED=false
VOICE_ENABLED=false
ROBOT_SIM_MODE=LOOPBACK_2D
```

To enable optional free-tier live integrations, set `AI_MODE=CLOUD_WITH_FALLBACK` + `GEMINI_API_KEY`, `TELEGRAM_ENABLED=true` + `TELEGRAM_BOT_TOKEN`, and/or `VOICE_ENABLED=true` + `ASSEMBLYAI_API_KEY` (plural `speech_models` + upload-first `.ogg` bytes + daily sec/char caps). Bind your Telegram user ID quickly via `make bind-telegram TG_ID=<numeric_id>`.

### Local Endpoints

| Service | URL |
| :--- | :--- |
| **ISA-101 SRE Dashboard** (CAD Map, Oscilloscope, AI Dossier, E-Stop) | `http://127.0.0.1:3001` |
| **Core API & OpenAPI Docs** | `http://127.0.0.1:8000/docs` |
| **Prometheus Metrics / UI** | `http://127.0.0.1:8000/metrics` · `http://127.0.0.1:9090` |
| **Grafana SRE Dashboards** | `http://127.0.0.1:3002` |
| **Digital Twin Control Plane** | `http://127.0.0.1:8010/state` |

---

## Reproducible Live Demos & Test Suite

```bash
# Reset simulator + operational tables cleanly (keeps 3 historical WOs & full spare stock)
make reset-demo

# End-to-end bearing degradation -> approval -> 60s recovery -> NABH postmortem
python scripts/demo_bearing_fault.py

# Fixed-sensor thermal drift -> ROVER-01 IR -> auto-dismiss FALSE_POSITIVE
python scripts/demo_sensor_drift.py

# Lint & automated test suites (Unit, M1–M5 Integration, S01–S14 E2E & Chaos)
ruff check .
pytest tests/unit tests/integration tests/e2e tests/chaos -v

# Headless ROS 2 Jazzy rover mission tests (inside container)
docker compose --profile core --profile robotics exec -T careops-rover \
  python3 -m pytest /workspace/tests/robotics/test_rover_missions.py -v
```

`Makefile` shortcuts: `make up-all`, `make reset-demo`, `make bind-telegram TG_ID=<id>`, `make test-all`, `make demo-bearing-fault`, `make demo-sensor-drift`, `make lint`, `make migrate`.

---

## Security & Reliability Invariants

- **Read-Only AI Role:** `careops_ai_ro` in PostgreSQL 17 has `SELECT`-only access on analytical tables (zero `INSERT`/`UPDATE`/`DELETE`, blocked from `users` and `outbox_events`).
- **Immutable Audit Chain:** `audit_events` is SHA-256 hash-chained with `pg_advisory_xact_lock` serialization and a PostgreSQL `BEFORE UPDATE OR DELETE` trigger blocking tampering.
- **Frozen Approval Hashes:** Approvals snapshot canonical `proposed_action_jsonb` (policy version, incident ID, asset, action type, steps, SKUs) and verify SHA-256 equality at redemption time.
- **Safe Telegram & Voice:** Opaque `callback_data` is strictly `<= 64` UTF-8 bytes (`apv:{A|R|E|I}:{nonce}`, `wo:C:{nonce}`), atomically redeemed with RBAC & cross-channel invalidation. Raw STT voice text never mutates state directly; negation-guarded **Voice-to-Confirm** requires a cryptographic tap. `httpx` INFO URL logging is silenced so bot tokens never hit stdout.
- **Network Segmentation:** `careops-simulator` and `careops-rover` attach only to `careops_iot` (Docker) and are blocked from PostgreSQL `5432` by Kubernetes `NetworkPolicy` (Helm).

## SRE SLIs/SLOs (`GET /metrics`)

- `careops_mttd_seconds`, `careops_mtta_seconds`, `careops_mttm_seconds` *(Histograms)*
- `careops_incidents_total{severity, final_state}`
- `careops_false_positives_total{source="STARTUP_TRANSIENT|ROVER_IR_DRIFT|OPERATOR"}`
- `careops_rover_tasks_total{outcome}`
- `careops_ai_investigations_total{mode, outcome}` & `careops_ai_grounding_rejections_total`
- `careops_recovery_verifications_total{outcome="PASSED|RESET|REVERTED"}`
- `careops_slo_error_budget_remaining_ratio`

## Cloud-Native Packaging & Cost

- **Helm Chart:** [`infrastructure/k8s/helm/careops/`](infrastructure/k8s/helm/careops/) — Traefik Ingress, HPA, PostgreSQL 17 StatefulSet, NetworkPolicy isolation.
- **Optional Terraform (AWS Mumbai `ap-south-1`):** [`infrastructure/terraform/`](infrastructure/terraform/) — static-validated IaC with mandatory `aws_budgets_budget` cost guard.
- **Architecture Decisions:** [`docs/adr/0001-architecture-decisions.md`](docs/adr/0001-architecture-decisions.md).
- **Total Spend:** **₹0** (100% FOSS local runtime; Gemini, Telegram, and AssemblyAI free tiers strictly opt-in).

## License

Apache License 2.0 — see [`LICENSE`](LICENSE).
