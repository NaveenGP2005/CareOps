# CareOps — Agent Engineering Rules (AGENTS.md)

Read `@docs/CAREOPS_SYSTEM_BLUEPRINT.md` as the single source of truth before planning or implementing any module.

## Non-Negotiable Architecture Invariants
1. **Stack Lock (No Premature Infra):** Use Python 3.12, FastAPI (modular monolith), Pydantic v2, PostgreSQL 17 (plain native range partitioning — NO TimescaleDB), Eclipse Mosquitto 2.x (NO Kafka/Redpanda), Next.js 15 + TypeScript, LangGraph, and ROS 2 Jazzy + Nav2.
2. **Hard Layer Separation:**
   - **Reasoning Layer (AI):** Strictly read-only (`careops_ai_ro` DB role). May only output Pydantic-validated proposals. NEVER writes to DB state, NEVER calls robot actuators, NEVER executes shell commands.
   - **Control Layer (Backend):** Deterministic FastAPI state machine & policy engine owns all transitions, locks, thresholds, and safety gates.
   - **Execution Layer (Rover / Maintenance):** Only executes policy-signed, geofenced tasks or human-approved work orders.
3. **Zero-AI, Zero-Voice, Zero-Cloud Fallback:** The core platform MUST operate end-to-end with `AI_MODE=OFF`, `VOICE_ENABLED=false`, and ₹0 cloud spend.
4. **Data Provenance:** Every telemetry reading, evidence record, and API payload MUST include `data_origin` (`PUBLIC_BENCHMARK | SYNTHETIC_TWIN | SIMULATED_ROBOT | LIVE_FACILITY_FUTURE`). Never present synthetic data as real hospital telemetry.
5. **Security Invariants:**
   - `audit_events` is append-only (SHA-256 hash-chained; DB trigger blocks UPDATE/DELETE).
   - Telegram `callback_data` MUST be <= 64 UTF-8 bytes containing opaque tokens only.
   - Approval redemption MUST be atomic, single-use, RBAC-verified, incident-bound, and TTL-enforced.
   - Never hardcode secrets; load all config via `pydantic-settings` from `.env`.

## Workflow & Verification Discipline
- Stay strictly within the milestone scope requested in the user prompt. Do NOT modify unrelated modules or jump ahead to later milestones.
- Always run linters, unit tests, and integration checks (`pytest`, `ruff`, `docker compose config`) before reporting a task complete.
- Never claim a command or test passed unless you actually executed it and observed exit code 0.