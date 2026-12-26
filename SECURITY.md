# Security Policy — CareOps

## Scope & Safety Boundaries
CareOps is strictly limited to **non-clinical hospital mechanical plant-room (MEP) infrastructure** using synthetic/simulated telemetry and offline public benchmarks.
- **No Patient Data (PHI):** No EHR, HL7, or FHIR ingestion.
- **No Clinical Devices:** Never monitors or controls life-support or medical devices.
- **No Autonomous Physical Actuation:** Neither AI models nor the simulated rover may toggle breakers, shut down pumps, or manipulate live facility PLCs.

## Architectural Security Invariants
1. **Read-Only AI Layer:** Reasoning components connect to PostgreSQL exclusively via the `careops_ai_ro` role (`SELECT`-only) and emit validated Pydantic v2 proposals only.
2. **Immutable Audit Ledger:** `audit_events` is append-only (SHA-256 hash-chained; database trigger blocks `UPDATE`/`DELETE`).
3. **Opaque Approval Tokens:** Telegram `callback_data` is restricted to `<= 64` UTF-8 bytes containing opaque tokens only; redemption is atomic, single-use, RBAC-verified, incident-bound, and TTL-enforced.
4. **Least-Privilege MQTT ACLs:** Eclipse Mosquitto requires authentication (`allow_anonymous false`) and enforces separate topic ACLs for simulator publishers (`careops_sim`), rover bridges (`careops_rover`), and core backend (`careops_core`).
5. **Secrets Management:** Never commit `.env` files, API keys, bot tokens, or generated password files. Load all configuration via `pydantic-settings`.

## Reporting a Vulnerability
If you discover a security vulnerability, please do **not** open a public issue with exploit details. Report it privately to the repository maintainers via GitHub Security Advisories with reproduction steps and impact assessment.

