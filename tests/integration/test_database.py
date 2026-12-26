"""Integration tests against live Docker PostgreSQL 17 (host port 5433 by default)."""

import os
from datetime import UTC, datetime
from urllib.parse import urlparse, urlunparse
from uuid import uuid4

import asyncpg
import pytest
from dotenv import dotenv_values
from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import DBAPIError, IntegrityError, ProgrammingError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine

from apps.core.db.audit import append_audit_event, verify_audit_chain
from apps.core.db.models import (
    Asset,
    AuditEvent,
    Hospital,
    Incident,
    InventoryItem,
    MaintenanceAssignmentRow,
    RobotFleet,
    Sensor,
    SensorReadingRow,
    User,
    Zone,
)
from apps.core.db.partitions import ensure_monthly_partitions
from careops_schemas import DataOrigin, IncidentState, OperatingState, QualityFlag, Severity

EXPECTED_TABLES = {
    "hospitals",
    "zones",
    "assets",
    "sensors",
    "sensor_readings",
    "incidents",
    "incident_evidence",
    "robot_fleet",
    "robot_tasks",
    "inspection_reports",
    "approvals",
    "maintenance_assignments",
    "inventory",
    "audit_events",
    "users",
    "outbox_events",
    "dead_letter_events",
}


def _resolve_local_url(env_key: str) -> str:
    dotenv = dotenv_values(".env")
    raw = os.environ.get(env_key) or dotenv.get(env_key)
    if not raw:
        pytest.fail(f"{env_key} must be set in environment or .env to run DB integration tests")
    parsed = urlparse(raw)
    if parsed.hostname == "careops-db":
        host_port = (
            os.environ.get("POSTGRES_HOST_PORT") or dotenv.get("POSTGRES_HOST_PORT") or "5433"
        )
        userinfo = ""
        if parsed.username:
            userinfo = parsed.username
            if parsed.password:
                userinfo += f":{parsed.password}"
            userinfo += "@"
        netloc = f"{userinfo}127.0.0.1:{host_port}"
        return urlunparse(parsed._replace(netloc=netloc))
    return raw


@pytest.fixture
async def rw_engine() -> AsyncEngine:
    engine = create_async_engine(_resolve_local_url("DATABASE_URL"), pool_pre_ping=True)
    async with engine.connect() as conn:
        ver_num = (await conn.execute(text("SHOW server_version_num"))).scalar_one()
        assert str(ver_num).startswith("17"), (
            f"Expected Docker PostgreSQL 17, got server_version_num={ver_num}"
        )
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest.fixture
async def ro_engine() -> AsyncEngine:
    engine = create_async_engine(_resolve_local_url("DATABASE_RO_URL"), pool_pre_ping=True)
    async with engine.connect() as conn:
        ver_num = (await conn.execute(text("SHOW server_version_num"))).scalar_one()
        assert str(ver_num).startswith("17"), (
            f"Expected Docker PostgreSQL 17 for RO role, got server_version_num={ver_num}"
        )
    try:
        yield engine
    finally:
        await engine.dispose()


async def test_schema_tables_and_native_partitioning(rw_engine: AsyncEngine) -> None:
    async with rw_engine.connect() as conn:
        tx = await conn.begin()
        try:
            rows = (
                await conn.execute(
                    text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
                )
            ).scalars().all()
            assert EXPECTED_TABLES.issubset(set(rows))

            relkind = (
                await conn.execute(
                    text("SELECT relkind::text FROM pg_class WHERE relname = 'sensor_readings'")
                )
            ).scalar_one()
            assert relkind == "p", "sensor_readings must be a native PostgreSQL partitioned table"

            parts = await ensure_monthly_partitions(conn, 2027, 1, months_ahead=3)
            assert parts == [
                "sensor_readings_2027_01",
                "sensor_readings_2027_02",
                "sensor_readings_2027_03",
                "sensor_readings_2027_04",
            ]
        finally:
            await tx.rollback()


async def test_seed_data_counts_and_overdue_history(rw_engine: AsyncEngine) -> None:
    async with AsyncSession(rw_engine) as session:
        assert await session.scalar(select(func.count()).select_from(Hospital)) == 1
        assert await session.scalar(select(func.count()).select_from(Zone)) == 3
        assert await session.scalar(select(func.count()).select_from(Asset)) == 10
        assert await session.scalar(select(func.count()).select_from(Sensor)) == 40
        assert await session.scalar(select(func.count()).select_from(RobotFleet)) == 1
        assert await session.scalar(select(func.count()).select_from(User)) == 3

        bearing = await session.scalar(
            select(InventoryItem).where(InventoryItem.sku == "BRG-SKF-6208-2RS")
        )
        assert bearing is not None
        assert bearing.qty_available >= 0

        pump1_id = await session.scalar(
            select(Asset.id).where(Asset.asset_code == "CHW-PUMP-01")
        )
        assert pump1_id is not None

        wos = (
            await session.scalars(
                select(MaintenanceAssignmentRow).where(
                    MaintenanceAssignmentRow.asset_id == pump1_id,
                    MaintenanceAssignmentRow.work_order_code.like("WO-HIST-%"),
                )
            )
        ).all()
        assert len(wos) == 3
        assert any("OVERDUE" in (wo.notes or "") for wo in wos)


async def test_duplicate_sensor_reading_is_idempotent(rw_engine: AsyncEngine) -> None:
    async with rw_engine.connect() as conn:
        tx = await conn.begin()
        try:
            async with AsyncSession(bind=conn) as session:
                sensor_id = await session.scalar(
                    select(Sensor.id).where(Sensor.sensor_code == "SENS-CHW01-VIB-DE")
                )
                assert sensor_id is not None

                ts = datetime(2026, 12, 26, 10, 15, 5, tzinfo=UTC)
                stmt = (
                    pg_insert(SensorReadingRow)
                    .values(
                        sensor_id=sensor_id,
                        recorded_at=ts,
                        value=3.64,
                        operating_state=OperatingState.RUNNING_STEADY.value,
                        quality_flag=QualityFlag.GOOD.value,
                        data_origin=DataOrigin.SYNTHETIC_TWIN.value,
                        message_id="msg_dup_test_001",
                    )
                    .on_conflict_do_nothing(index_elements=["sensor_id", "recorded_at"])
                )
                await session.execute(stmt)
                await session.execute(stmt)

                count = await session.scalar(
                    select(func.count())
                    .select_from(SensorReadingRow)
                    .where(
                        SensorReadingRow.sensor_id == sensor_id,
                        SensorReadingRow.recorded_at == ts,
                    )
                )
                assert count == 1
        finally:
            await tx.rollback()


async def test_partial_unique_open_incident_index(rw_engine: AsyncEngine) -> None:
    async with rw_engine.connect() as conn:
        tx = await conn.begin()
        try:
            async with AsyncSession(bind=conn) as session:
                asset_id = await session.scalar(
                    select(Asset.id).where(Asset.asset_code == "ENV-PLANT-AMB")
                )
                assert asset_id is not None
                now = datetime(2026, 12, 26, 11, 0, 0, tzinfo=UTC)

                inc1 = Incident(
                    id=uuid4(),
                    incident_number=f"INC-TEST-{uuid4().hex[:8]}",
                    asset_id=asset_id,
                    severity=Severity.SEV_2.value,
                    state=IncidentState.DETECTED.value,
                    version=1,
                    opened_at=now,
                )
                session.add(inc1)
                await session.flush()

                # Second concurrent open incident must fail partial unique index.
                with pytest.raises(IntegrityError):
                    async with session.begin_nested():
                        inc2 = Incident(
                            id=uuid4(),
                            incident_number=f"INC-TEST-{uuid4().hex[:8]}",
                            asset_id=asset_id,
                            severity=Severity.SEV_1.value,
                            state=IncidentState.AWAITING_APPROVAL.value,
                            version=1,
                            opened_at=now,
                        )
                        session.add(inc2)
                        await session.flush()

                # Closing inc1 allows a new open incident for the same asset.
                inc1.state = IncidentState.CLOSED.value
                inc1.closed_at = now
                inc1.version = 2
                await session.flush()

                inc3 = Incident(
                    id=uuid4(),
                    incident_number=f"INC-TEST-{uuid4().hex[:8]}",
                    asset_id=asset_id,
                    severity=Severity.SEV_2.value,
                    state=IncidentState.DETECTED.value,
                    version=1,
                    opened_at=now,
                )
                session.add(inc3)
                await session.flush()
        finally:
            await tx.rollback()


async def test_audit_events_immutable_trigger_and_hash_chain(rw_engine: AsyncEngine) -> None:
    async with rw_engine.connect() as conn:
        tx = await conn.begin()
        try:
            async with AsyncSession(bind=conn) as session:
                ev1 = await append_audit_event(
                    session,
                    actor_type="SYSTEM",
                    actor_id="test_suite",
                    entity_type="asset",
                    entity_id="CHW-PUMP-01",
                    action="TEST_EVENT_1",
                    details_jsonb={"step": 1},
                )
                await append_audit_event(
                    session,
                    actor_type="USER",
                    actor_id="eng_anita",
                    entity_type="asset",
                    entity_id="CHW-PUMP-01",
                    action="TEST_EVENT_2",
                    details_jsonb={"step": 2},
                )

                ok, err = await verify_audit_chain(session)
                assert ok is True, err

                with pytest.raises(DBAPIError, match="append-only"):
                    async with session.begin_nested():
                        await session.execute(
                            text("UPDATE audit_events SET action = 'TAMPERED' WHERE id = :id"),
                            {"id": ev1.id},
                        )

                with pytest.raises(DBAPIError, match="append-only"):
                    async with session.begin_nested():
                        await session.execute(
                            text("DELETE FROM audit_events WHERE id = :id"),
                            {"id": ev1.id},
                        )

                still_ok, err2 = await verify_audit_chain(session)
                assert still_ok is True, err2
                assert (
                    await session.scalar(select(func.count()).select_from(AuditEvent)) >= 2
                )
        finally:
            await tx.rollback()


async def test_careops_ai_ro_role_is_strictly_select_only(ro_engine: AsyncEngine) -> None:
    async with ro_engine.connect() as conn:
        asset_count = (await conn.execute(text("SELECT COUNT(*) FROM assets"))).scalar_one()
        assert asset_count == 10
        incident_count = (await conn.execute(text("SELECT COUNT(*) FROM incidents"))).scalar_one()
        assert incident_count >= 0

        # Users table is intentionally withheld from careops_ai_ro.
        with pytest.raises(ProgrammingError) as exc_users:
            await conn.execute(text("SELECT COUNT(*) FROM users"))
        assert isinstance(
            exc_users.value.orig.__cause__, asyncpg.InsufficientPrivilegeError
        ) or ("permission denied" in str(exc_users.value).lower())
        await conn.rollback()

        # INSERT, UPDATE, DELETE must all fail with InsufficientPrivilegeError (no RO tx flag).
        denied_statements = (
            (
                "INSERT INTO incidents "
                "(id, incident_number, asset_id, severity, state, version, opened_at) "
                "VALUES ('00000000-0000-0000-0000-000000000001', 'INC-RO-DENY', "
                "(SELECT id FROM assets LIMIT 1), 'SEV-3', 'DETECTED', 1, NOW())"
            ),
            "UPDATE assets SET nabh_tag = 'HACKED' WHERE asset_code = 'CHW-PUMP-01'",
            "DELETE FROM assets WHERE asset_code = 'CHW-PUMP-01'",
        )
        for stmt in denied_statements:
            with pytest.raises(ProgrammingError) as exc:
                await conn.execute(text(stmt))
            assert "permission denied" in str(exc.value).lower()
            await conn.rollback()
