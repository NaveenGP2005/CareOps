# CareOps

**Autonomous Hospital Infrastructure Reliability & Inspection Platform** (non-clinical MEP utilities).

> **Data Provenance Disclaimer:** All telemetry, inspection artifacts, and benchmark datasets used in CareOps carry an explicit `data_origin` (`PUBLIC_BENCHMARK`, `SYNTHETIC_TWIN`, `SIMULATED_ROBOT`, or `LIVE_FACILITY_FUTURE`). Synthetic twin data and public benchmarks are **never** presented as real hospital telemetry or clinical data.

## Architecture Blueprint
See [`docs/CAREOPS_SYSTEM_BLUEPRINT.md`](docs/CAREOPS_SYSTEM_BLUEPRINT.md) as the single source of truth for invariants, schemas, state machines, and milestone acceptance criteria.

- **Control Layer (`apps/core/`):** Python 3.12 + FastAPI modular monolith.
- **Shared Contracts (`packages/careops_schemas/`):** Installable Pydantic v2 enums, canonical models, and MQTT topic helpers.
- **Message Bus (`infrastructure/mosquitto/`):** Eclipse Mosquitto 2.x (MQTT 5.0, QoS 1, topic ACLs).
- **Persistence:** PostgreSQL 17 (plain native range partitioning — no TimescaleDB).
- **Zero-AI, Zero-Voice, Zero-Cloud Fallback:** Operates end-to-end with `AI_MODE=OFF`, `VOICE_ENABLED=false`, and ₹0 cloud spend.

## Phase 0 Quickstart

### 1. Create a Python 3.12 Environment (Editable Installs)

**Option A — `pip`:**
```bash
python3.12 -m venv .venv
source .venv/bin/activate   # Windows PowerShell: .\.venv\Scripts\Activate.ps1
pip install -e ./packages/careops_schemas -e ".[dev]"
```

**Option B — `uv`:**
```bash
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -e ./packages/careops_schemas -e ".[dev]"
```

### 2. Configure Environment & Start Docker Core Stack
```bash
cp .env.example .env
docker compose --profile core config
docker compose --profile core up -d
docker compose --profile core ps
```
Verify `careops-db` (PostgreSQL 17) and `careops-mqtt` (Eclipse Mosquitto 2.x) both report `healthy`.

### 3. Lint & Unit Tests
```bash
ruff check .
pytest tests/unit
```

On POSIX systems with `make`, shortcuts are available: `make up`, `make down`, `make logs`, `make lint`, `make test-unit`, `make migrate`.

## Hardware RAM Profiles
- **8 GB RAM:** `core` profile + `ROBOT_SIM_MODE=LOOPBACK_2D`. Do not run Gazebo GUI, Loki, or local Ollama simultaneously.
- **16 GB RAM:** `core` + `obs` + headless/GUI Gazebo + cloud free-tier LLM.
- **32 GB RAM:** Full stack including `obs-full` (Loki), Gazebo GUI, and local Ollama.

## License
Apache License 2.0 — see [`LICENSE`](LICENSE).

