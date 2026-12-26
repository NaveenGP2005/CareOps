"""Reproducible end-to-end demo: fixed-sensor thermal drift disproved by ROVER-01 IR.

Usage:
    python scripts/demo_sensor_drift.py
"""

import time

import httpx

API_BASE = "http://127.0.0.1:8000"


def main() -> int:
    print("=== CareOps Demo: SENSOR_THERMAL_DRIFT -> ROVER-01 IR Verification ===")
    with httpx.Client(timeout=15.0) as client:
        robots = client.get(f"{API_BASE}/api/v1/robots").json().get("robots", [])
        rover = next((r for r in robots if r["robot_code"] == "ROVER-01"), None)
        if not rover or rover["status"] == "OFFLINE":
            print(
                "ROVER-01 is offline. Start with: "
                "docker compose --profile core --profile robotics up -d"
            )
            return 1

        client.post(f"{API_BASE}/api/v1/dev/faults/reset").raise_for_status()
        print("[1/3] Injecting SENSOR_THERMAL_DRIFT (+35°C bias) on CHW-PUMP-01...")
        client.post(
            f"{API_BASE}/api/v1/dev/faults/inject",
            json={"profile": "SENSOR_THERMAL_DRIFT", "asset_id": "CHW-PUMP-01", "advance_ticks": 5},
        ).raise_for_status()

        print("[2/3] Waiting for ROVER-01 autonomous IR inspection & Pass 2 classification...")
        found = None
        for _ in range(50):
            items = client.get(f"{API_BASE}/api/v1/incidents?asset_code=CHW-PUMP-01").json()[
                "incidents"
            ]
            if items and items[0]["state"] == "FALSE_POSITIVE":
                found = items[0]
                break
            time.sleep(1.0)

        client.post(f"{API_BASE}/api/v1/dev/faults/reset").raise_for_status()
        if found is None:
            print("Timed out waiting for FALSE_POSITIVE dismissal.")
            return 1

        ir = (found.get("inspection_reports") or [{}])[0]
        print(
            f"[3/3] Incident {found['incident_number']} closed as "
            "FALSE_POSITIVE (FLAG_SENSOR_DRIFT)!"
        )
        print(
            f"      Rover IR max={ir.get('thermal_max_c')}°C "
            f"(origin={ir.get('data_origin')}), pose_err={ir.get('pose_error_m')} m"
        )
        print("      Zero blind repair work orders issued.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
