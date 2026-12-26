"""Asset listing and telemetry history API routes."""

from typing import Any

from fastapi import APIRouter, Query
from sqlalchemy import func, select

from apps.core.db.models import (
    TERMINAL_INCIDENT_STATES_SQL,
    Asset,
    Incident,
    Sensor,
    SensorReadingRow,
    Zone,
)
from apps.core.db.session import get_rw_session
from apps.core.incidents.errors import ResourceNotFoundError
from careops_schemas import DataOrigin

router = APIRouter(prefix="/api/v1/assets", tags=["assets"])
_TERMINAL = tuple(s.strip(" '") for s in TERMINAL_INCIDENT_STATES_SQL.split(","))


@router.get("")
async def list_assets() -> dict[str, Any]:
    async with get_rw_session() as session:
        rows = (
            await session.execute(
                select(Asset, Zone).join(Zone, Zone.id == Asset.zone_id).order_by(Asset.asset_code)
            )
        ).all()

        open_incidents = (
            await session.scalars(
                select(Incident).where(Incident.state.not_in(_TERMINAL))
            )
        ).all()
        open_by_asset = {inc.asset_id: inc for inc in open_incidents}

        # Latest reading per sensor via distinct on PostgreSQL 17.
        subq = (
            select(
                Sensor.asset_id,
                Sensor.sensor_code,
                Sensor.metric,
                Sensor.unit,
                SensorReadingRow.value,
                SensorReadingRow.operating_state,
                SensorReadingRow.quality_flag,
                SensorReadingRow.recorded_at,
                func.row_number()
                .over(
                    partition_by=Sensor.id,
                    order_by=SensorReadingRow.recorded_at.desc(),
                )
                .label("rn"),
            )
            .join(SensorReadingRow, SensorReadingRow.sensor_id == Sensor.id)
            .subquery()
        )
        latest_rows = (await session.execute(select(subq).where(subq.c.rn == 1))).all()

        readings_by_asset: dict[object, dict[str, Any]] = {}
        op_state_by_asset: dict[object, str] = {}
        for r in latest_rows:
            readings_by_asset.setdefault(r.asset_id, {})[r.metric] = {
                "sensor_code": r.sensor_code,
                "value": r.value,
                "unit": r.unit,
                "quality_flag": r.quality_flag,
                "recorded_at": r.recorded_at.isoformat(),
            }
            op_state_by_asset[r.asset_id] = r.operating_state

        items = []
        for asset, zone in rows:
            inc = open_by_asset.get(asset.id)
            items.append(
                {
                    "id": str(asset.id),
                    "asset_code": asset.asset_code,
                    "zone_code": zone.code,
                    "zone_name": zone.name,
                    "zone_type": zone.zone_type,
                    "brick_class": asset.brick_class,
                    "criticality": asset.criticality,
                    "iso_group": asset.iso_group,
                    "nabh_tag": asset.nabh_tag,
                    "specs": asset.specs_jsonb,
                    "operating_state": op_state_by_asset.get(asset.id, "RUNNING_STEADY"),
                    "latest_metrics": readings_by_asset.get(asset.id, {}),
                    "open_incident": (
                        {
                            "id": str(inc.id),
                            "incident_number": inc.incident_number,
                            "severity": inc.severity,
                            "state": inc.state,
                            "version": inc.version,
                        }
                        if inc is not None
                        else None
                    ),
                    "data_origin": DataOrigin.SYNTHETIC_TWIN.value,
                }
            )

        return {
            "data_origin": DataOrigin.SYNTHETIC_TWIN.value,
            "count": len(items),
            "assets": items,
        }


@router.get("/{asset_code}/telemetry")
async def get_asset_telemetry(
    asset_code: str,
    limit: int = Query(default=120, ge=1, le=600),
) -> dict[str, Any]:
    async with get_rw_session() as session:
        asset = await session.scalar(select(Asset).where(Asset.asset_code == asset_code))
        if asset is None:
            raise ResourceNotFoundError(f"Asset '{asset_code}' not found.")

        rows = (
            await session.execute(
                select(
                    Sensor.sensor_code,
                    Sensor.metric,
                    Sensor.unit,
                    SensorReadingRow.value,
                    SensorReadingRow.operating_state,
                    SensorReadingRow.quality_flag,
                    SensorReadingRow.recorded_at,
                )
                .join(Sensor, Sensor.id == SensorReadingRow.sensor_id)
                .where(Sensor.asset_id == asset.id)
                .order_by(SensorReadingRow.recorded_at.desc())
                .limit(limit)
            )
        ).all()

        points_by_ts: dict[str, dict[str, Any]] = {}
        for r in reversed(rows):
            ts_key = r.recorded_at.isoformat()
            bucket = points_by_ts.setdefault(
                ts_key,
                {
                    "recorded_at": ts_key,
                    "operating_state": r.operating_state,
                    "quality_flag": r.quality_flag,
                },
            )
            bucket[r.metric] = r.value

        return {
            "data_origin": DataOrigin.SYNTHETIC_TWIN.value,
            "asset_code": asset_code,
            "series": list(points_by_ts.values()),
            "readings_count": len(rows),
        }

