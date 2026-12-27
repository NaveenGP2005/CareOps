# CareOps — Autonomous Hospital Infrastructure Reliability & Inspection Platform

> **Non-Clinical MEP Utilities Only · Zero PHI · Zero Autonomous Actuation · ₹0 Local Runtime**

CareOps is an open-source, deterministic **Hospital Infrastructure Site Reliability Engineering (SRE)** platform modeling non-clinical mechanical plant rooms (`CHW-PUMP-01/02`, `CHILLER-01`, `HEADER-MAIN-01`, `AHU-OT-01`, `AHU-ICU-01`, `DOM-PUMP-01`, `UPS-CRIT-01`, `PANEL-MDB-01`). It combines MQTT telemetry ingestion, ISO 20816-3 anomaly detection, a bounded read-only LangGraph AI investigator, a ROS 2 Jazzy inspection rover (`ROVER-01`), cryptographically verified RBAC approvals, a 60-second recovery verification gate, SHA-256 hash-chained NABH postmortems, and Prometheus/Grafana SRE observability.

---

## Architecture & Hard Layer Separation

```mermaid
flowchart LR
    SIM["Digital Twin Simulator<br/>(40 ch, :8010, careops_iot)"] -- "MQTT QoS 1" --> MQTT(("Mosquitto 2.x<br/>Topic ACLs + LWT"))
    MQTT --> ING["Ingestion Worker<br/>(ISO 20816-3 + Correlation)"]
    ING --> DB[("PostgreSQL 17<br/>Native Range Partitions<br/>+ Hash-Chained audit_events")]
    DB -- "SELECT-only (careops_ai_ro)" --> AI["4-Node LangGraph AI<br/>(Node 3 Grounding + Fallback)"]
    API["Core Control API<br/>(FastAPI, FSM, Policy Gate,<br/>/metrics, WS /ws/live)"] --> DB
    API --> UI["Next.js 15 Dashboard<br/>(:3001, 2D Map + E-Stop)"]
    API --> NOTIF["Outbox + Expiry Sweeper<br/>+ Telegram Bot"]
    API -- "Policy-signed commands" --> MQTT --> ROVER["ROVER-01 (ROS 2 Jazzy)<br/>(LOOPBACK_2D, careops_iot ONLY)"]
    ROVER -- "IR / RGB / Acoustic" --> MQTT
    PROM["Prometheus (:9090)"] -- "scrape /metrics" --> API
    GRAF["Grafana (:3002)"] --> PROM
```

1. **Reasoning Layer (`apps/core/ai_investigator/`):** Strictly read-only (`careops_ai_ro` DB role). Outputs only schema-validated `AIInvestigationReport` proposals. Never writes to DB, never actuates hardware, never executes shell commands.
2. **Control Layer (`apps/core/`):** Deterministic FastAPI state machine, ISO 20816-3 rules, Policy Gate, atomic RBAC approval tokens, inventory reservation, 60 s recovery gate, transactional outbox, and SHA-256 hash-chained `audit_events` protected by a PostgreSQL `BEFORE UPDATE OR DELETE` trigger.
3. **Execution Layer (`robotics/ros2_ws/`, Maintenance):** `ROVER-01` executes geofenced, velocity-capped (`<= 0.50 m/s`), `/e_stop`-prioritized inspections inside `careops_iot` (zero DB access). Human engineers authorize and sign off maintenance work orders.

---

## Honest Scope & Simulation Boundaries

Every payload carries an explicit `data_origin` enum so synthetic/simulated data is **never** presented as live hospital telemetry:

| Origin Tag | What It Represents | What It Is NOT |
| :--- | :--- | :--- |
| `SYNTHETIC_TWIN` | Deterministic coupled-physics plant-room simulator (`SIM_SEED=42`, `:8010`). | Real hospital BMS data. |
| `PUBLIC_BENCHMARK` | Offline CC-licensed datasets (`MIMII`, `HUST`, `Mendeley Thermal v3`) fetched on demand via `datasets/fetch_datasets.py`. | Live hospital telemetry or clinical measurements. |
| `SIMULATED_ROBOT` | ROS 2 Jazzy `ROVER-01` (pinned `ros:jazzy-ros-base` digest, 20 Hz differential-drive `/cmd_vel -> twist_mux -> /odom` + TF, `ROVER_SIM_TIME_SCALE=1.0`, decoupled `thermal_sensor_node` with `FOV <= 60°` / `range <= 2.2 m` / `σ = 0.5°C`). Live acoustic scores emit `DETERMINISTIC_SPECTRAL_FALLBACK` unless a verified `.npz` `MIMII_PUMP_6DB` artifact is set via `ACOUSTIC_MODEL_PATH`. | Physical robot hardware or unverified live AE claims. |
| `LIVE_FACILITY_FUTURE` | Reserved schema contract for future BMS integration. | Implemented today. |

---

## Quickstart by Laptop RAM Profile

| Profile | RAM Needed | Command | Includes |
| :--- | :--- | :--- | :--- |
| **Core** | 8 GB | `docker compose --profile core up -d --build --wait` | PG 17, Mosquitto, Core API (`:8000`), Ingestion, Notifier, Simulator (`:8010`), Dashboard (`:3001`) |
| **Core + Robotics** | 8–12 GB | `docker compose --profile core --profile robotics up -d --build --wait` | Adds `ROVER-01` (`LOOPBACK_2D`, `~120 MiB` RSS) |
| **Full Stack (+ Obs)** | 16 GB+ | `docker compose --profile core --profile robotics --profile obs up -d --build --wait` | Adds Prometheus (`:9090`) & Grafana (`:3002`, anonymous Viewer) |

Default `.env` flags stay zero-cost and offline-safe:
```dotenv
AI_MODE=OFF
TELEGRAM_ENABLED=false
VOICE_ENABLED=false
ROBOT_SIM_MODE=LOOPBACK_2D
```

### Live URLs
- **SRE Dashboard (2D Map + E-Stop + AI Briefing):** `http://127.0.0.1:3001`
- **Core API & Swagger:** `http://127.0.0.1:8000/docs`
- **Prometheus Metrics / UI:** `http://127.0.0.1:8000/metrics` · `http://127.0.0.1:9090`
- **Grafana SRE Dashboards:** `http://127.0.0.1:3002`
- **Digital Twin Control Plane:** `http://127.0.0.1:8010/state`

---

## Reproducible Live Demos & Testing

```bash
# Run end-to-end bearing degradation -> approval -> 60s recovery -> NABH postmortem
python scripts/demo_bearing_fault.py

# Run fixed-sensor thermal drift -> ROVER-01 IR -> auto-dismiss FALSE_POSITIVE
python scripts/demo_sensor_drift.py

# Lint & full test suite (Unit + M1-M5 Integration + S01-S14 E2E & Chaos)
ruff check .
pytest tests/unit tests/integration tests/e2e tests/chaos -v

# Headless ROS 2 Jazzy rover mission tests (inside container)
docker compose --profile core --profile robotics exec -T careops-rover \
  python3 -m pytest /workspace/tests/robotics/test_rover_missions.py -v
```

`Makefile` shortcuts: `make up-all`, `make test-all`, `make demo-bearing-fault`, `make demo-sensor-drift`, `make lint`, `make migrate`.

---

## SRE SLIs/SLOs (`GET /metrics`)
- `careops_mttd_seconds`, `careops_mtta_seconds`, `careops_mttm_seconds` (Histograms)
- `careops_incidents_total{severity, final_state}`
- `careops_false_positives_total{source="STARTUP_TRANSIENT|ROVER_IR_DRIFT|OPERATOR"}`
- `careops_rover_tasks_total{outcome}`
- `careops_ai_investigations_total{mode, outcome}` & `careops_ai_grounding_rejections_total`
- `careops_recovery_verifications_total{outcome="PASSED|RESET|REVERTED"}`
- `careops_slo_error_budget_remaining_ratio`

## Security Invariants
- **`careops_ai_ro`** PostgreSQL role is strictly `SELECT`-only (denied `INSERT`/`UPDATE`/`DELETE` and `users`/`outbox_events`).
- **`audit_events`** is append-only (SHA-256 hash-chained with `pg_advisory_xact_lock` + DB trigger blocking `UPDATE`/`DELETE`).
- **Telegram callbacks** strictly `<= 64` UTF-8 bytes for both approvals (`apv:{A|R|E|I}:{nonce}`) and Work Order completion (`wo:C:{nonce}`); atomic SQL redemption enforces RBAC, single-use, cross-channel invalidation, and TTL. `httpx` INFO URL logging is silenced to prevent token leaks.
- **Network isolation:** `careops-simulator` and `careops-rover` attach only to `careops_iot` (Docker) and are blocked from PostgreSQL `5432` by Kubernetes `NetworkPolicy` (Helm).

## Cloud-Native Packaging & ₹0 Cost Breakdown
- **Helm Chart:** `infrastructure/k8s/helm/careops/` (Traefik Ingress, HPA, PG 17 StatefulSet, NetworkPolicy).
- **Optional Terraform (AWS Mumbai `ap-south-1`):** `infrastructure/terraform/` (static validate only — includes mandatory `aws_budgets_budget`).
- **Architecture Decisions:** [`docs/adr/0001-architecture-decisions.md`](docs/adr/0001-architecture-decisions.md).
- **Total Spend:** **₹0** (100% FOSS local stack; optional free-tier Gemini/Telegram/AssemblyAI strictly opt-in).

## License
Apache License 2.0 — see [`LICENSE`](LICENSE).
