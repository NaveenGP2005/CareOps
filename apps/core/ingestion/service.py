"""Shared idempotent telemetry ingestion service + anomaly/recovery hook."""

import json
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID, uuid4

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from apps.core.anomaly.correlator import evaluate_and_correlate_for_sensors
from apps.core.config import get_settings
from apps.core.db.models import DeadLetterEvent, Sensor, SensorReadingRow
from apps.core.db.partitions import ensure_monthly_partitions
from apps.core.incidents.recovery import evaluate_verifying_recoveries_for_assets
from careops_schemas import DataOrigin, SensorReading

logger = logging.getLogger("careops.ingestion")


@dataclass(slots=True)
class IngestResult:
    received: int = 0
    inserted: int = 0
    deduplicated: int = 0
    dead_lettered: int = 0


class TelemetryIngestionService:
    """Batched, partition-aware, idempotent writer into `sensor_readings` + anomaly/recovery."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory
        self._sensor_map: dict[str, tuple[UUID, UUID]] = {}
        self._ensured_months: set[tuple[int, int]] = set()

    async def _load_sensor_map(self, session: AsyncSession) -> None:
        rows = (
            await session.execute(select(Sensor.sensor_code, Sensor.id, Sensor.asset_id))
        ).all()
        self._sensor_map = {code: (sid, aid) for code, sid, aid in rows}

    async def _ensure_partitions_for(
        self, session: AsyncSession, months: set[tuple[int, int]]
    ) -> None:
        missing = sorted(months - self._ensured_months)
        if not missing:
            return
        conn = await session.connection()
        for year, month in missing:
            await ensure_monthly_partitions(conn, year, month, months_ahead=0)
            self._ensured_months.add((year, month))

    async def _write_dead_letter(
        self, session: AsyncSession, *, source: str, raw_payload: str, error_reason: str
    ) -> None:
        session.add(
            DeadLetterEvent(
                id=uuid4(),
                source=source,
                raw_payload=raw_payload[:8000],
                error_reason=error_reason[:2000],
            )
        )

    async def ingest_readings(
        self,
        readings: Sequence[SensorReading],
        *,
        source: str = "http",
    ) -> IngestResult:
        """Persist validated readings idempotently and run anomaly + recovery evaluation."""
        result = IngestResult(received=len(readings))
        if not readings:
            return result

        async with self._session_factory() as session:
            if not self._sensor_map:
                await self._load_sensor_map(session)

            # Reload once if any reading references a sensor not yet in cache.
            if any(r.sensor_id not in self._sensor_map for r in readings):
                await self._load_sensor_map(session)

            values_to_insert: list[dict[str, object]] = []
            months_needed: set[tuple[int, int]] = set()
            sensor_to_asset: dict[UUID, UUID] = {}

            for reading in readings:
                entry = self._sensor_map.get(reading.sensor_id)
                if entry is None:
                    await self._write_dead_letter(
                        session,
                        source=source,
                        raw_payload=reading.model_dump_json(),
                        error_reason=f"unknown_sensor_id: {reading.sensor_id}",
                    )
                    result.dead_lettered += 1
                    continue

                sensor_uuid, asset_uuid = entry
                sensor_to_asset[sensor_uuid] = asset_uuid
                ts = reading.recorded_at
                months_needed.add((ts.year, ts.month))
                values_to_insert.append(
                    {
                        "sensor_id": sensor_uuid,
                        "recorded_at": ts,
                        "value": reading.value,
                        "operating_state": reading.operating_state.value,
                        "quality_flag": reading.quality_flag.value,
                        "data_origin": reading.data_origin.value,
                        "message_id": reading.message_id,
                    }
                )

            inserted_sensor_ids: set[UUID] = set()
            if values_to_insert:
                await self._ensure_partitions_for(session, months_needed)
                stmt = (
                    pg_insert(SensorReadingRow)
                    .values(values_to_insert)
                    .on_conflict_do_nothing(index_elements=["sensor_id", "recorded_at"])
                    .returning(SensorReadingRow.sensor_id)
                )
                inserted_rows = (await session.execute(stmt)).fetchall()
                result.inserted = len(inserted_rows)
                result.deduplicated = len(values_to_insert) - result.inserted
                inserted_sensor_ids = {row[0] for row in inserted_rows}

            if inserted_sensor_ids:
                settings = get_settings()
                origin = readings[0].data_origin if readings else DataOrigin.SYNTHETIC_TWIN
                touched_assets = {
                    sensor_to_asset[sid] for sid in inserted_sensor_ids if sid in sensor_to_asset
                }
                # First check active recovery gates; then run anomaly detection for new faults.
                await evaluate_verifying_recoveries_for_assets(
                    session, asset_ids=touched_assets, settings=settings
                )
                await evaluate_and_correlate_for_sensors(
                    session,
                    sensor_ids=inserted_sensor_ids,
                    settings=settings,
                    data_origin=origin,
                )

            await session.commit()

        return result

    async def ingest_raw_payload(
        self, raw_payload: str | bytes, *, source: str = "mqtt"
    ) -> IngestResult:
        """Validate a single raw JSON payload; route malformed payloads to `dead_letter_events`."""
        text_payload = (
            raw_payload.decode("utf-8", errors="replace")
            if isinstance(raw_payload, bytes)
            else raw_payload
        )
        try:
            parsed = json.loads(text_payload)
        except json.JSONDecodeError as exc:
            async with self._session_factory() as session:
                await self._write_dead_letter(
                    session,
                    source=source,
                    raw_payload=text_payload,
                    error_reason=f"invalid_json: {exc}",
                )
                await session.commit()
            return IngestResult(received=1, dead_lettered=1)

        try:
            reading = SensorReading.model_validate(parsed)
        except ValidationError as exc:
            async with self._session_factory() as session:
                await self._write_dead_letter(
                    session,
                    source=source,
                    raw_payload=text_payload,
                    error_reason=f"schema_validation_error: {exc.error_count()} errors",
                )
                await session.commit()
            return IngestResult(received=1, dead_lettered=1)

        return await self.ingest_readings([reading], source=source)
