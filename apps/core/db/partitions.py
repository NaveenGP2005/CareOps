"""Helpers for managing plain PostgreSQL 17 monthly RANGE partitions on `sensor_readings`."""

from datetime import UTC, datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection


def month_bounds(year: int, month: int) -> tuple[datetime, datetime]:
    """Return inclusive UTC start and exclusive UTC end for the given calendar month."""
    if month < 1 or month > 12:
        raise ValueError(f"month must be in 1..12, got {month}")
    start = datetime(year, month, 1, tzinfo=UTC)
    if month == 12:
        end = datetime(year + 1, 1, 1, tzinfo=UTC)
    else:
        end = datetime(year, month + 1, 1, tzinfo=UTC)
    return start, end


def partition_name_for_month(year: int, month: int) -> str:
    """Return canonical monthly partition table name."""
    if month < 1 or month > 12:
        raise ValueError(f"month must be in 1..12, got {month}")
    return f"sensor_readings_{year:04d}_{month:02d}"


async def ensure_monthly_partitions(
    conn: AsyncConnection,
    start_year: int,
    start_month: int,
    months_ahead: int = 3,
) -> list[str]:
    """Idempotently ensure monthly partitions exist via the DB helper function."""
    if months_ahead < 0:
        raise ValueError("months_ahead must be >= 0")

    created: list[str] = []
    year, month = start_year, start_month
    for _ in range(months_ahead + 1):
        start_dt, _ = month_bounds(year, month)
        result = await conn.execute(
            text("SELECT ensure_sensor_readings_partition(:target_month)"),
            {"target_month": start_dt},
        )
        created.append(result.scalar_one())
        if month == 12:
            year += 1
            month = 1
        else:
            month += 1
    return created

