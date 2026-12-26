# SOP: NABH 6th Edition FMS.2 & FMS.7.b Non-Fire Utility Escalation

## Scope
Applies to non-clinical hospital MEP utility incidents (chilled water, HVAC, domestic water headers, UPS, electrical MDB) inside `hosp_blr_sim_01`. Excludes patient PHI and life-support devices.

## Authorization & Escalation (RBAC)
- `SEV-1` and `SEV-2` remediations require `DUTY_ENGINEER` or `ADMIN` human approval via single-use hashed token (`APPROVAL_TTL_SEV1_SEC = 900s`, `APPROVAL_TTL_SEV2_SEC = 1800s`).
- `SEV-3` advisories may be approved by `TECHNICIAN` or higher.
- Expired pending approvals automatically transition `AWAITING_APPROVAL -> ESCALATED` and notify `ADMIN` backups.
- Neither AI agents nor inspection rovers may actuate valves, breakers, or pumps.

## Audit Trail & Postmortem Compliance
Every state transition, approval decision (accepted or rejected), work-order sign-off, and AI investigation report MUST be recorded in the append-only SHA-256 hash-chained `audit_events` ledger.
Closed incidents require a deterministic NABH-aligned postmortem containing timeline, correlated evidence, parts consumed, human sign-off identity, and verified 60-second telemetry recovery metrics.

