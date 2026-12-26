"""Deterministic NABH-aligned incident postmortem generator (Markdown + JSON)."""

from datetime import UTC, datetime
from typing import Any

from careops_schemas import DataOrigin


def _fmt_duration(start: datetime | None, end: datetime | None) -> str:
    if start is None or end is None:
        return "N/A"
    secs = max(0, int((end - start).total_seconds()))
    mins, rem = divmod(secs, 60)
    hrs, mins = divmod(mins, 60)
    if hrs:
        return f"{hrs}h {mins}m {rem}s"
    if mins:
        return f"{mins}m {rem}s"
    return f"{rem}s"


def build_postmortem(
    *,
    incident_number: str,
    incident_id: str,
    asset_code: str,
    zone_code: str,
    nabh_tag: str | None,
    severity: str,
    opened_at: datetime,
    acknowledged_at: datetime | None,
    mitigated_at: datetime | None,
    closed_at: datetime,
    triage_summary: dict[str, Any] | None,
    evidence_items: list[dict[str, Any]],
    work_order_code: str | None,
    assigned_technician: str | None,
    human_signoff_by: str | None,
    reserved_skus: list[str],
    recovery_status: dict[str, Any],
) -> tuple[str, dict[str, Any]]:
    """Build deterministic NABH (`FMS.2` / `FMS.7.b`) postmortem Markdown and structured JSON."""
    summary = triage_summary or {}
    action_type = summary.get("action_type", "MANUAL_PLANT_INSPECTION")
    briefing = summary.get(
        "briefing_summary",
        "Deterministic rule-tree triage triggered pending operator review.",
    )
    evidence_lines = [
        f"- `{ev.get('evidence_type')}` ({ev.get('captured_at')}): "
        f"{ev.get('payload_jsonb', {}).get('message') or ev.get('source_ref_id') or 'attached'}"
        for ev in evidence_items[:12]
    ]
    evidence_block = "\n".join(evidence_lines) if evidence_lines else "- None recorded."
    parts_str = ", ".join(f"`{sku}`" for sku in reserved_skus) if reserved_skus else "None"

    metrics = {
        "mtta_sec": (
            int((acknowledged_at - opened_at).total_seconds())
            if acknowledged_at is not None
            else None
        ),
        "mttm_sec": (
            int((mitigated_at - opened_at).total_seconds())
            if mitigated_at is not None
            else None
        ),
        "mttr_sec": max(0, int((closed_at - opened_at).total_seconds())),
    }

    md = "\n".join(
        [
            f"# Incident Postmortem — {incident_number}",
            "",
            f"> **Data Provenance:** `{DataOrigin.SYNTHETIC_TWIN.value}` — "
            "Simulated hospital plant-room telemetry (non-clinical MEP). "
            "Not live hospital data.",
            "",
            "## 1. Metadata",
            f"- **Incident ID:** `{incident_id}`",
            f"- **Asset:** `{asset_code}` (`{zone_code}`)",
            f"- **NABH Compliance Tag:** `{nabh_tag or 'FMS.2'}`",
            f"- **Severity:** `{severity}`",
            "- **Investigation Mode:** `DETERMINISTIC_FALLBACK` (`AI_MODE=OFF`)",
            f"- **Work Order:** `{work_order_code or 'N/A'}` "
            f"(Technician: `{assigned_technician or 'N/A'}`)",
            f"- **Human Sign-Off:** `{human_signoff_by or 'N/A'}`",
            "",
            "## 2. Timeline & SRE Metrics",
            f"- **Opened:** `{opened_at.astimezone(UTC).isoformat()}`",
            f"- **Acknowledged (Approval):** "
            f"`{acknowledged_at.astimezone(UTC).isoformat() if acknowledged_at else 'N/A'}` "
            f"(MTTA: {_fmt_duration(opened_at, acknowledged_at)})",
            f"- **Mitigated (Work Order Sign-Off):** "
            f"`{mitigated_at.astimezone(UTC).isoformat() if mitigated_at else 'N/A'}` "
            f"(MTTM: {_fmt_duration(opened_at, mitigated_at)})",
            f"- **Closed (Recovery Verified):** `{closed_at.astimezone(UTC).isoformat()}` "
            f"(MTTR: {_fmt_duration(opened_at, closed_at)})",
            "",
            "## 3. Root-Cause Triage Summary",
            briefing,
            "",
            "## 4. Correlated Evidence",
            evidence_block,
            "",
            "## 5. Corrective Action & Parts",
            f"- **Action Type:** `{action_type}`",
            f"- **Spare Parts Consumed:** {parts_str}",
            "",
            "## 6. Recovery Verification Gate Proof",
            f"- **Window Required:** `{recovery_status.get('window_required_sec', 60)}s` "
            f"(`{recovery_status.get('required_good_readings', 12)}` consecutive clean ticks)",
            f"- **Consecutive Clean Readings:** "
            f"`{recovery_status.get('consecutive_good_readings', 0)} / "
            f"{recovery_status.get('required_good_readings', 12)}`",
            f"- **Latest Vibration RMS:** `{recovery_status.get('vibration_rms_mms', 'N/A')} mm/s`",
            f"- **Latest Bearing Temp:** `{recovery_status.get('bearing_temp_c', 'N/A')} °C`",
            f"- **Failed Windows Before Pass:** `{recovery_status.get('failed_window_count', 0)}`",
            "",
            "## 7. Preventive Follow-Up",
            "- Verify overdue bearing lubrication schedule on asset maintenance register.",
            "- Retain SHA-256 hash-chained `audit_events` record for NABH FMS audit review.",
            "",
        ]
    )

    structured = {
        "incident_id": incident_id,
        "incident_number": incident_number,
        "data_origin": DataOrigin.SYNTHETIC_TWIN.value,
        "asset_code": asset_code,
        "zone_code": zone_code,
        "nabh_tag": nabh_tag or "FMS.2",
        "severity": severity,
        "metrics": metrics,
        "triage_summary": summary,
        "work_order_code": work_order_code,
        "human_signoff_by": human_signoff_by,
        "reserved_skus": reserved_skus,
        "recovery": recovery_status,
        "markdown": md,
    }
    return md, structured

