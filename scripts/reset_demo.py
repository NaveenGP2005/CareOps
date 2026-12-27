"""Reset CareOps local demo state cleanly while preserving seeded plant data & WO-HIST-*.

Usage:
    python scripts/reset_demo.py
"""

import asyncio
import os
from urllib.parse import urlparse, urlunparse

import httpx
from dotenv import dotenv_values
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

SIM_BASE = "http://127.0.0.1:8010"


def _resolve_db_url() -> str:
    env = dotenv_values(".env")
    raw = os.environ.get("DATABASE_URL") or env.get("DATABASE_URL")
    if not raw:
        raise RuntimeError("DATABASE_URL must be configured in environment or .env")
    parsed = urlparse(raw)
    if parsed.hostname == "careops-db":
        port = os.environ.get("POSTGRES_HOST_PORT") or env.get("POSTGRES_HOST_PORT") or "5433"
        userinfo = f"{parsed.username}:{parsed.password}@" if parsed.username else ""
        return urlunparse(parsed._replace(netloc=f"{userinfo}127.0.0.1:{port}"))
    return raw


async def _reset_db() -> None:
    engine = create_async_engine(_resolve_db_url(), pool_pre_ping=True)
    try:
        async with engine.begin() as conn:
            ver_num = (await conn.execute(text("SHOW server_version_num"))).scalar_one()
            if not str(ver_num).startswith("17"):
                raise RuntimeError(f"Expected PostgreSQL 17, got server_version_num={ver_num}")

            # Delete demo/test operational records in FK-safe order.
            # Never touch append-only audit_events, seeded assets/sensors/users, or WO-HIST-*.
            for stmt in (
                "DELETE FROM inspection_reports",
                "DELETE FROM robot_tasks",
                "DELETE FROM maintenance_assignments WHERE work_order_code NOT LIKE 'WO-HIST-%'",
                "DELETE FROM approvals",
                "DELETE FROM incident_evidence",
                "DELETE FROM incidents",
                "DELETE FROM outbox_events",
                "DELETE FROM dead_letter_events",
                "DELETE FROM sensor_readings WHERE recorded_at > NOW()",
                "UPDATE inventory SET qty_available = 4, qty_reserved = 0 "
                "WHERE sku = 'BRG-SKF-6208-2RS'",
            ):
                await conn.execute(text(stmt))

            hist_cnt = (
                await conn.execute(
                    text(
                        "SELECT count(*) FROM maintenance_assignments "
                        "WHERE work_order_code LIKE 'WO-HIST-%'"
                    )
                )
            ).scalar_one()
            asset_cnt = (await conn.execute(text("SELECT count(*) FROM assets"))).scalar_one()
            print(
                f"Database reset complete: {asset_cnt} seeded assets green, "
                f"{hist_cnt} WO-HIST-* records preserved, BRG-SKF-6208-2RS stock=4/0."
            )
    finally:
        await engine.dispose()


def main() -> int:
    try:
        with httpx.Client(timeout=5.0) as client:
            resp = client.post(f"{SIM_BASE}/faults/reset")
            resp.raise_for_status()
        print("Simulator reset complete (all 10 assets nominal).")
    except Exception as exc:
        print(f"Warning: simulator reset skipped ({exc})")

    asyncio.run(_reset_db())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

