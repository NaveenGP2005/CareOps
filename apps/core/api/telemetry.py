"""HTTP fallback telemetry ingestion endpoint (`POST /api/v1/telemetry/readings`)."""

from fastapi import APIRouter, status
from pydantic import BaseModel

from apps.core.db.session import get_rw_session_factory
from apps.core.ingestion.service import TelemetryIngestionService
from careops_schemas import DataOrigin, SensorReading

router = APIRouter(prefix="/api/v1/telemetry", tags=["telemetry"])

_service: TelemetryIngestionService | None = None


def get_ingestion_service() -> TelemetryIngestionService:
    global _service
    if _service is None:
        _service = TelemetryIngestionService(get_rw_session_factory())
    return _service


class TelemetryIngestResponse(BaseModel):
    status: str = "accepted"
    received: int
    inserted: int
    deduplicated: int
    dead_lettered: int
    data_origin: DataOrigin


@router.post(
    "/readings",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=TelemetryIngestResponse,
)
async def ingest_readings_http(
    payload: SensorReading | list[SensorReading],
) -> TelemetryIngestResponse:
    readings = [payload] if isinstance(payload, SensorReading) else payload
    service = get_ingestion_service()
    res = await service.ingest_readings(readings, source="http")
    origin = readings[0].data_origin if readings else DataOrigin.SYNTHETIC_TWIN
    return TelemetryIngestResponse(
        status="accepted",
        received=res.received,
        inserted=res.inserted,
        deduplicated=res.deduplicated,
        dead_lettered=res.dead_lettered,
        data_origin=origin,
    )

