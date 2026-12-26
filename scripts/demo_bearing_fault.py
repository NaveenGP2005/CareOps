"""Reproducible end-to-end demo: CHW-PUMP-01 bearing fault -> approval -> recovery -> postmortem.

Usage:
    python scripts/demo_bearing_fault.py
"""

import time
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx

API_BASE = "http://127.0.0.1:8000"


def _send_readings(
    client: httpx.Client, vib: float, temp: float, count: int, *, step_sec: int = 5
) -> None:
    base = datetime.now(UTC) + timedelta(seconds=1)
    batch = []
    for i in range(count):
        ts = (base + timedelta(seconds=i * step_sec)).isoformat()
        for code, metric, val, unit in (
            ("SENS-CHW01-VIB-DE", "vibration_rms_mms", vib, "mm/s"),
            ("SENS-CHW01-BRG-TEMP", "bearing_temp_c", temp, "degC"),
        ):
            batch.append(
                {
                    "schema_version": "1.0",
                    "message_id": f"demo-brg-{uuid4().hex[:10]}",
                    "data_origin": "SYNTHETIC_TWIN",
                    "hospital_id": "hosp_blr_sim_01",
                    "zone_id": "ROOM_MECH_A",
                    "asset_id": "CHW-PUMP-01",
                    "sensor_id": code,
                    "metric": metric,
                    "value": val,
                    "unit": unit,
                    "operating_state": "RUNNING_STEADY",
                    "quality_flag": "GOOD",
                    "recorded_at": ts,
                }
            )
    resp = client.post(f"{API_BASE}/api/v1/telemetry/readings", json=batch)
    resp.raise_for_status()


def main() -> int:
    print("=== CareOps Demo: CHW-PUMP-01 Bearing Degradation Closed Loop ===")
    with httpx.Client(timeout=15.0) as client:
        client.post(f"{API_BASE}/api/v1/dev/faults/reset").raise_for_status()
        print("[1/5] Injecting GRADUAL_BEARING_DEGRADATION on CHW-PUMP-01...")
        client.post(
            f"{API_BASE}/api/v1/dev/faults/inject",
            json={
                "profile": "GRADUAL_BEARING_DEGRADATION",
                "asset_id": "CHW-PUMP-01",
                "advance_ticks": 75,
            },
        ).raise_for_status()

        # Ensure 3 consecutive steady-state fault readings drive detection.
        _send_readings(client, vib=3.85, temp=78.0, count=3)

        inc = None
        for _ in range(45):
            items = client.get(f"{API_BASE}/api/v1/incidents?asset_code=CHW-PUMP-01").json()[
                "incidents"
            ]
            open_items = [
                i for i in items if i["state"] not in ("CLOSED", "FALSE_POSITIVE", "REJECTED")
            ]
            if open_items and open_items[0]["state"] == "AWAITING_APPROVAL":
                inc = open_items[0]
                break
            time.sleep(1.0)

        if inc is None:
            print("No CHW-PUMP-01 incident reached AWAITING_APPROVAL (clean state or busy).")
            return 1

        print(
            f"[2/5] Incident {inc['incident_number']} reached "
            f"AWAITING_APPROVAL ({inc['severity']})"
        )
        token = (inc.get("pending_approval") or {}).get("demo_token")
        if not token:
            print("No demo_token available (check CAREOPS_ENV=local).")
            return 1

        apv = client.post(
            f"{API_BASE}/api/v1/approvals/{token}/decide",
            json={"decision": "APPROVE", "username": "eng_anita"},
        )
        apv.raise_for_status()
        wo_code = apv.json()["work_order_code"]
        print(f"[3/5] Approved by eng_anita -> Work Order {wo_code} created & bearing reserved.")

        client.post(
            f"{API_BASE}/api/v1/maintenance/{wo_code}/complete",
            json={"human_signoff_by": "eng_anita", "notes": "SKF 6208-2RS replaced."},
        ).raise_for_status()
        print("[4/5] Work order completed -> feeding 12 clean ticks (60s recovery gate)...")
        _send_readings(client, vib=1.12, temp=50.5, count=14, step_sec=1)

        pm = client.get(f"{API_BASE}/api/v1/incidents/{inc['id']}/postmortem")
        if pm.status_code == 200:
            print("\n--- NABH Postmortem (excerpt) ---")
            print(pm.json()["markdown"][:900])
        else:
            print(f"Recovery gate status: {pm.status_code} ({pm.text[:160]})")

        metrics = client.get(f"{API_BASE}/metrics").text
        print("\n[5/5] Live Prometheus SLI snapshot:")
        for line in metrics.splitlines():
            if line.startswith(
                (
                    "careops_incidents_total",
                    "careops_slo_error_budget",
                    "careops_recovery_verifications_total",
                )
            ):
                print(" ", line)

        client.post(f"{API_BASE}/api/v1/dev/faults/reset").raise_for_status()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
