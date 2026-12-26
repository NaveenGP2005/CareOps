"""WebSocket endpoint (`/ws/live`) pushing live telemetry & incident updates."""

import asyncio
import contextlib
from typing import Any

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from sqlalchemy import func, select

from apps.core.db.models import (
    Asset,
    Incident,
    Sensor,
    SensorReadingRow,
)
from apps.core.db.session import get_rw_session
from careops_schemas import DataOrigin

router = APIRouter(tags=["websocket"])


async def _build_live_snapshot() -> dict[str, Any]:
    async with get_rw_session() as session:
        subq = (
            select(
                Asset.asset_code,
                Sensor.metric,
                SensorReadingRow.value,
                SensorReadingRow.operating_state,
                SensorReadingRow.recorded_at,
                func.row_number()
                .over(
                    partition_by=Sensor.id,
                    order_by=SensorReadingRow.recorded_at.desc(),
                )
                .label("rn"),
            )
            .join(Sensor, Sensor.asset_id == Asset.id)
            .join(SensorReadingRow, SensorReadingRow.sensor_id == Sensor.id)
            .subquery()
        )
        rows = (await session.execute(select(subq).where(subq.c.rn == 1))).all()
        assets: dict[str, dict[str, Any]] = {}
        for r in rows:
            bucket = assets.setdefault(
                r.asset_code,
                {
                    "operating_state": r.operating_state,
                    "recorded_at": r.recorded_at.isoformat(),
                    "metrics": {},
                },
            )
            bucket["metrics"][r.metric] = r.value

        inc_rows = (
            await session.scalars(
                select(Incident).order_by(Incident.opened_at.desc()).limit(15)
            )
        ).all()
        incidents = [
            {
                "id": str(inc.id),
                "incident_number": inc.incident_number,
                "severity": inc.severity,
                "state": inc.state,
                "version": inc.version,
                "recovery": (inc.ai_summary_jsonb or {}).get("recovery"),
            }
            for inc in inc_rows
        ]
        return {
            "type": "snapshot",
            "data_origin": DataOrigin.SYNTHETIC_TWIN.value,
            "assets": assets,
            "incidents": incidents,
        }


@router.websocket("/ws/live")
async def websocket_live(websocket: WebSocket) -> None:
    await websocket.accept()
    try:
        while True:
            payload = await _build_live_snapshot()
            await websocket.send_json(payload)
            await asyncio.sleep(2.0)
    except WebSocketDisconnect:
        return
    except Exception:
        with contextlib.suppress(Exception):
            await websocket.close()

