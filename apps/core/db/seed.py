"""Idempotent seed script for CareOps synthetic hospital plant room (`hosp_blr_sim_01`).

Usage:
    python -m apps.core.db.seed
"""

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid5

from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.db.models import (
    Asset,
    Hospital,
    InventoryItem,
    MaintenanceAssignmentRow,
    RobotFleet,
    Sensor,
    User,
    Zone,
)
from apps.core.db.session import dispose_engines, get_rw_session
from careops_schemas import MaintenanceStatus, RemediationActionType, RobotStatus, Severity

_NS = UUID("6f4f8e3b-4c6e-4c0f-9a21-6c8b4e1e2a10")


def _det_id(kind: str, code: str) -> UUID:
    return uuid5(_NS, f"careops:{kind}:{code}")


HOSPITAL_CODE = "hosp_blr_sim_01"

ZONES: tuple[dict[str, Any], ...] = (
    {
        "code": "ROOM_MECH_A",
        "name": "Chiller & Hydronic Pump Room",
        "zone_type": "CHILLER_PUMP_ROOM",
        "map_bounds_jsonb": {"x_min": 0.0, "x_max": 12.0, "y_min": 0.0, "y_max": 8.0},
    },
    {
        "code": "ROOM_MECH_B",
        "name": "HVAC & Air Handling Unit Room",
        "zone_type": "HVAC_AHU_ROOM",
        "map_bounds_jsonb": {"x_min": 12.0, "x_max": 24.0, "y_min": 0.0, "y_max": 8.0},
    },
    {
        "code": "ROOM_ELEC_C",
        "name": "Electrical, UPS & Rover Charging Bay",
        "zone_type": "ELECTRICAL_UPS_BAY",
        "map_bounds_jsonb": {"x_min": 0.0, "x_max": 10.0, "y_min": 8.0, "y_max": 14.0},
    },
)

ASSETS: tuple[dict[str, Any], ...] = (
    {
        "zone_code": "ROOM_MECH_A",
        "asset_code": "CHW-PUMP-01",
        "brick_class": "brick:Chilled_Water_Pump",
        "criticality": Severity.SEV_1.value,
        "iso_group": "ISO_20816_3_GROUP_2_RIGID",
        "insulation_class": "Class F",
        "standby_code": "CHW-PUMP-02",
        "waypoint_jsonb": {"x": 4.2, "y": 2.1, "yaw": 1.57, "frame_id": "map"},
        "specs_jsonb": {"power_kw": 30, "poles": 4, "hz": 50, "rpm": 1480, "mount": "rigid_plinth"},
        "nabh_tag": "FMS.7.b",
    },
    {
        "zone_code": "ROOM_MECH_A",
        "asset_code": "CHW-PUMP-02",
        "brick_class": "brick:Chilled_Water_Pump",
        "criticality": Severity.SEV_2.value,
        "iso_group": "ISO_20816_3_GROUP_2_RIGID",
        "insulation_class": "Class F",
        "standby_code": "CHW-PUMP-01",
        "waypoint_jsonb": {"x": 6.4, "y": 2.1, "yaw": 1.57, "frame_id": "map"},
        "specs_jsonb": {
            "power_kw": 30,
            "poles": 4,
            "hz": 50,
            "rpm": 1480,
            "mount": "rigid_plinth",
            "role": "standby",
        },
        "nabh_tag": "FMS.7.b",
    },
    {
        "zone_code": "ROOM_MECH_A",
        "asset_code": "CHILLER-01",
        "brick_class": "brick:Chiller",
        "criticality": Severity.SEV_1.value,
        "iso_group": "ISO_20816_3_GROUP_2_RIGID",
        "insulation_class": "Class F",
        "standby_code": None,
        "waypoint_jsonb": {"x": 9.2, "y": 4.8, "yaw": 3.14, "frame_id": "map"},
        "specs_jsonb": {"capacity_tr": 250, "type": "screw_chiller", "refrigerant": "R134a"},
        "nabh_tag": "FMS.7.b",
    },
    {
        "zone_code": "ROOM_MECH_A",
        "asset_code": "HEADER-MAIN-01",
        "brick_class": "brick:Chilled_Water_Pipe",
        "criticality": Severity.SEV_1.value,
        "iso_group": None,
        "insulation_class": None,
        "standby_code": None,
        "waypoint_jsonb": {"x": 5.3, "y": 5.5, "yaw": 0.0, "frame_id": "map"},
        "specs_jsonb": {"pipe_dn": 200, "service": "primary_chw_header"},
        "nabh_tag": "FMS.2",
    },
    {
        "zone_code": "ROOM_MECH_B",
        "asset_code": "AHU-OT-01",
        "brick_class": "brick:AHU",
        "criticality": Severity.SEV_1.value,
        "iso_group": "ISO_20816_3_GROUP_2_FLEXIBLE",
        "insulation_class": "Class F",
        "standby_code": None,
        "waypoint_jsonb": {"x": 15.0, "y": 2.8, "yaw": 1.57, "frame_id": "map"},
        "specs_jsonb": {"served_area": "OT_BLOCK", "standard": "ASHRAE_170"},
        "nabh_tag": "FMS.7.b",
    },
    {
        "zone_code": "ROOM_MECH_B",
        "asset_code": "AHU-ICU-01",
        "brick_class": "brick:AHU",
        "criticality": Severity.SEV_1.value,
        "iso_group": "ISO_20816_3_GROUP_2_FLEXIBLE",
        "insulation_class": "Class F",
        "standby_code": None,
        "waypoint_jsonb": {"x": 18.5, "y": 2.8, "yaw": 1.57, "frame_id": "map"},
        "specs_jsonb": {"served_area": "ICU_BLOCK", "standard": "ASHRAE_170"},
        "nabh_tag": "FMS.7.b",
    },
    {
        "zone_code": "ROOM_MECH_B",
        "asset_code": "DOM-PUMP-01",
        "brick_class": "brick:Domestic_Water_Pump",
        "criticality": Severity.SEV_2.value,
        "iso_group": "ISO_20816_3_GROUP_2_RIGID",
        "insulation_class": "Class F",
        "standby_code": None,
        "waypoint_jsonb": {"x": 21.5, "y": 5.2, "yaw": 3.14, "frame_id": "map"},
        "specs_jsonb": {"power_kw": 15, "service": "domestic_booster"},
        "nabh_tag": "FMS.2",
    },
    {
        "zone_code": "ROOM_ELEC_C",
        "asset_code": "UPS-CRIT-01",
        "brick_class": "brick:UPS",
        "criticality": Severity.SEV_1.value,
        "iso_group": None,
        "insulation_class": None,
        "standby_code": None,
        "waypoint_jsonb": {"x": 3.4, "y": 11.2, "yaw": 0.0, "frame_id": "map"},
        "specs_jsonb": {"rating_kva": 160, "chemistry": "VRLA"},
        "nabh_tag": "FMS.7.b",
    },
    {
        "zone_code": "ROOM_ELEC_C",
        "asset_code": "PANEL-MDB-01",
        "brick_class": "brick:Electrical_Panel",
        "criticality": Severity.SEV_1.value,
        "iso_group": None,
        "insulation_class": None,
        "standby_code": None,
        "waypoint_jsonb": {"x": 7.0, "y": 11.2, "yaw": 0.0, "frame_id": "map"},
        "specs_jsonb": {"voltage_v": 415, "service": "main_distribution_board"},
        "nabh_tag": "FMS.2",
    },
    {
        "zone_code": "ROOM_ELEC_C",
        "asset_code": "ENV-PLANT-AMB",
        "brick_class": "brick:Temperature_Sensor",
        "criticality": Severity.SEV_3.value,
        "iso_group": None,
        "insulation_class": None,
        "standby_code": None,
        "waypoint_jsonb": {"x": 1.2, "y": 9.0, "yaw": 0.0, "frame_id": "map"},
        "specs_jsonb": {"diurnal_range_c": [24, 36], "note": "SIMULATOR_ASSUMPTION"},
        "nabh_tag": "FMS.2",
    },
)


def _build_sensors() -> list[dict[str, Any]]:
    sensors: list[dict[str, Any]] = []

    def add(
        asset_code: str,
        sensor_code: str,
        metric: str,
        unit: str,
        warn: float | None = None,
        crit: float | None = None,
        baseline: float | None = None,
    ) -> None:
        sensors.append(
            {
                "asset_code": asset_code,
                "sensor_code": sensor_code,
                "metric": metric,
                "unit": unit,
                "warn_threshold": warn,
                "crit_threshold": crit,
                "baseline_mean": baseline,
            }
        )

    # ROOM_MECH_A: CHW-PUMP-01 (6) & CHW-PUMP-02 (6)
    for idx, asset in ((1, "CHW-PUMP-01"), (2, "CHW-PUMP-02")):
        tag = f"CHW0{idx}"
        add(asset, f"SENS-{tag}-VIB-DE", "vibration_rms_mms", "mm/s", 2.8, 4.5, 1.15)
        add(asset, f"SENS-{tag}-BRG-TEMP", "bearing_temp_c", "degC", 70.0, 85.0, 51.0)
        add(asset, f"SENS-{tag}-MTR-TEMP", "motor_surface_temp_c", "degC", 75.0, 90.0, 55.0)
        add(asset, f"SENS-{tag}-DIFF-P", "diff_pressure_bar", "bar", 2.2, 1.8, 3.0)
        add(asset, f"SENS-{tag}-CURR", "motor_current_a", "A", 56.0, 62.0, 50.0)
        add(asset, f"SENS-{tag}-STATE", "operating_state", "enum", None, None, None)

    # ROOM_MECH_A: CHILLER-01 (6)
    add("CHILLER-01", "SENS-CHL01-SUP-T", "chw_supply_temp_c", "degC", 9.0, 11.5, 7.0)
    add("CHILLER-01", "SENS-CHL01-RET-T", "chw_return_temp_c", "degC", 14.5, 16.5, 12.2)
    add("CHILLER-01", "SENS-CHL01-COND-P", "condenser_pressure_bar", "bar", 14.0, 16.0, 10.8)
    add("CHILLER-01", "SENS-CHL01-PWR", "power_kw", "kW", 175.0, 195.0, 140.0)
    add("CHILLER-01", "SENS-CHL01-VIB", "vibration_rms_mms", "mm/s", 2.8, 4.5, 1.2)
    add("CHILLER-01", "SENS-CHL01-STATE", "operating_state", "enum", None, None, None)

    # ROOM_MECH_A: HEADER-MAIN-01 (3)
    add("HEADER-MAIN-01", "SENS-HDR01-FLOW", "flow_lpm", "L/min", 1400.0, 1100.0, 1850.0)
    add("HEADER-MAIN-01", "SENS-HDR01-PRES", "header_pressure_bar", "bar", 2.4, 1.9, 3.1)
    add("HEADER-MAIN-01", "SENS-HDR01-LEAK", "floor_leak_state", "bool", 1.0, 1.0, 0.0)

    # ROOM_MECH_B: AHU-OT-01 (5) & AHU-ICU-01 (5)
    for tag, asset in (("AHUOT01", "AHU-OT-01"), ("AHUICU01", "AHU-ICU-01")):
        add(asset, f"SENS-{tag}-SAT", "supply_air_temp_c", "degC", 21.0, 24.0, 18.0)
        add(asset, f"SENS-{tag}-RH", "supply_rh_pct", "%", 60.0, 68.0, 48.0)
        add(asset, f"SENS-{tag}-DP", "filter_dp_pa", "Pa", 220.0, 300.0, 110.0)
        add(asset, f"SENS-{tag}-FAN-VIB", "fan_vibration_rms_mms", "mm/s", 3.5, 5.5, 1.3)
        add(asset, f"SENS-{tag}-VLV", "cooling_valve_pct", "%", 90.0, 98.0, 52.0)

    # ROOM_MECH_B: DOM-PUMP-01 (3)
    add("DOM-PUMP-01", "SENS-DOM01-VIB", "vibration_rms_mms", "mm/s", 2.8, 4.5, 1.1)
    add("DOM-PUMP-01", "SENS-DOM01-PRES", "discharge_pressure_bar", "bar", 2.5, 1.8, 3.8)
    add("DOM-PUMP-01", "SENS-DOM01-LEAK", "floor_leak_state", "bool", 1.0, 1.0, 0.0)

    # ROOM_ELEC_C: UPS-CRIT-01 (3)
    add("UPS-CRIT-01", "SENS-UPS01-BATT-T", "battery_temp_c", "degC", 32.0, 38.0, 25.0)
    add("UPS-CRIT-01", "SENS-UPS01-LOAD", "load_pct", "%", 80.0, 92.0, 58.0)
    add("UPS-CRIT-01", "SENS-UPS01-HOTSPOT", "cabinet_hotspot_c", "degC", 50.0, 65.0, 36.0)

    # ROOM_ELEC_C: PANEL-MDB-01 (2)
    add("PANEL-MDB-01", "SENS-MDB01-BUS-T", "busbar_temp_c", "degC", 65.0, 80.0, 42.0)
    add("PANEL-MDB-01", "SENS-MDB01-RH", "room_humidity_pct", "%", 65.0, 75.0, 46.0)

    # ROOM_ELEC_C: ENV-PLANT-AMB (1)
    add("ENV-PLANT-AMB", "SENS-ENV01-AMB-T", "ambient_temp_c", "degC", 38.0, 44.0, 30.0)

    return sensors


SENSORS: list[dict[str, Any]] = _build_sensors()

USERS: tuple[dict[str, Any], ...] = (
    {
        "username": "admin_ops",
        "full_name": "Facility Operations Admin (Synthetic)",
        "role": "ADMIN",
        "telegram_user_id": 900000001,
    },
    {
        "username": "eng_anita",
        "full_name": "Anita Rao — Duty Engineer (Synthetic)",
        "role": "DUTY_ENGINEER",
        "telegram_user_id": 900000002,
    },
    {
        "username": "tech_ravi",
        "full_name": "Ravi Kumar — MEP Technician (Synthetic)",
        "role": "TECHNICIAN",
        "telegram_user_id": 900000003,
    },
)


async def seed_database(session: AsyncSession) -> dict[str, int]:
    """Seed reference hospital, zones, 10 assets, 40 sensors, rover, inventory, users, and WOs."""
    hospital_id = _det_id("hospital", HOSPITAL_CODE)
    await session.execute(
        pg_insert(Hospital)
        .values(
            id=hospital_id,
            code=HOSPITAL_CODE,
            name="CareOps Demo Multi-Specialty Hospital (Synthetic Twin)",
            city="Bengaluru",
            nabh_tier="NABH-6th-Ed-Demo",
        )
        .on_conflict_do_nothing(index_elements=["code"])
    )

    zone_ids: dict[str, UUID] = {}
    for z in ZONES:
        zid = _det_id("zone", z["code"])
        zone_ids[z["code"]] = zid
        await session.execute(
            pg_insert(Zone)
            .values(
                id=zid,
                hospital_id=hospital_id,
                code=z["code"],
                name=z["name"],
                zone_type=z["zone_type"],
                map_bounds_jsonb=z["map_bounds_jsonb"],
            )
            .on_conflict_do_nothing(constraint="uq_zones_hospital_code")
        )

    asset_ids: dict[str, UUID] = {
        a["asset_code"]: _det_id("asset", a["asset_code"]) for a in ASSETS
    }
    # Insert assets first with NULL standby_asset_id, then link standby FKs idempotently.
    for a in ASSETS:
        await session.execute(
            pg_insert(Asset)
            .values(
                id=asset_ids[a["asset_code"]],
                zone_id=zone_ids[a["zone_code"]],
                asset_code=a["asset_code"],
                brick_class=a["brick_class"],
                criticality=a["criticality"],
                iso_group=a["iso_group"],
                insulation_class=a["insulation_class"],
                standby_asset_id=None,
                waypoint_jsonb=a["waypoint_jsonb"],
                specs_jsonb=a["specs_jsonb"],
                nabh_tag=a["nabh_tag"],
            )
            .on_conflict_do_nothing(index_elements=["asset_code"])
        )

    for a in ASSETS:
        standby_code = a["standby_code"]
        if standby_code is not None:
            await session.execute(
                Asset.__table__.update()
                .where(
                    Asset.asset_code == a["asset_code"],
                    Asset.standby_asset_id.is_(None),
                )
                .values(standby_asset_id=asset_ids[standby_code])
            )

    for s in SENSORS:
        await session.execute(
            pg_insert(Sensor)
            .values(
                id=_det_id("sensor", s["sensor_code"]),
                asset_id=asset_ids[s["asset_code"]],
                sensor_code=s["sensor_code"],
                metric=s["metric"],
                unit=s["unit"],
                warn_threshold=s["warn_threshold"],
                crit_threshold=s["crit_threshold"],
                baseline_mean=s["baseline_mean"],
                is_active=True,
            )
            .on_conflict_do_nothing(index_elements=["sensor_code"])
        )

    await session.execute(
        pg_insert(RobotFleet)
        .values(
            id=_det_id("robot", "ROVER-01"),
            robot_code="ROVER-01",
            hospital_id=hospital_id,
            status=RobotStatus.DOCKED.value,
            battery_pct=96.0,
            pose_jsonb={"x": 0.5, "y": 0.5, "yaw": 0.0, "frame_id": "map"},
            e_stop_active=False,
            last_heartbeat_at=datetime(2026, 12, 26, 10, 0, 0, tzinfo=UTC),
        )
        .on_conflict_do_nothing(index_elements=["robot_code"])
    )

    await session.execute(
        pg_insert(InventoryItem)
        .values(
            id=_det_id("inventory", "BRG-SKF-6208-2RS"),
            hospital_id=hospital_id,
            sku="BRG-SKF-6208-2RS",
            part_name="SKF 6208-2RS Deep Groove Ball Bearing (Drive-End)",
            compatible_asset_types=["brick:Chilled_Water_Pump"],
            qty_available=4,
            qty_reserved=0,
            reorder_level=2,
            location_bin="BIN-MECH-A-04",
        )
        .on_conflict_do_nothing(constraint="uq_inventory_hospital_sku")
    )

    for u in USERS:
        await session.execute(
            pg_insert(User)
            .values(
                id=_det_id("user", u["username"]),
                username=u["username"],
                full_name=u["full_name"],
                role=u["role"],
                telegram_user_id=u["telegram_user_id"],
                is_active=True,
            )
            .on_conflict_do_nothing(index_elements=["username"])
        )

    anchor = datetime(2026, 12, 26, 10, 0, 0, tzinfo=UTC)
    historical_wos = (
        {
            "work_order_code": "WO-HIST-2026-0001",
            "assigned_technician": "tech_ravi",
            "action_type": RemediationActionType.MANUAL_PLANT_INSPECTION.value,
            "status": MaintenanceStatus.COMPLETED.value,
            "notes": (
                "[SYNTHETIC] Routine semi-annual coupling alignment and base-bolt torque check "
                "on CHW-PUMP-01. Vibration baseline recorded at 1.12 mm/s RMS."
            ),
            "started_at": anchor - timedelta(days=180),
            "completed_at": anchor - timedelta(days=180, hours=-3),
        },
        {
            "work_order_code": "WO-HIST-2026-0002",
            "assigned_technician": "tech_ravi",
            "action_type": RemediationActionType.MANUAL_PLANT_INSPECTION.value,
            "status": MaintenanceStatus.COMPLETED.value,
            "notes": (
                "[SYNTHETIC] Quarterly drive-end bearing inspection on CHW-PUMP-01. "
                "Minor grease discoloration noted; scheduled follow-up bearing greasing."
            ),
            "started_at": anchor - timedelta(days=95),
            "completed_at": anchor - timedelta(days=95, hours=-2),
        },
        {
            "work_order_code": "WO-HIST-2026-0003",
            "assigned_technician": "tech_ravi",
            "action_type": RemediationActionType.MANUAL_PLANT_INSPECTION.value,
            "status": MaintenanceStatus.OPEN.value,
            "notes": (
                "[SYNTHETIC] OVERDUE: Drive-end bearing greasing on CHW-PUMP-01 "
                "(overdue by 35 days; spare bearing BRG-SKF-6208-2RS in stock)."
            ),
            "started_at": anchor - timedelta(days=35),
            "completed_at": None,
        },
    )

    pump1_id = asset_ids["CHW-PUMP-01"]
    for wo in historical_wos:
        await session.execute(
            pg_insert(MaintenanceAssignmentRow)
            .values(
                id=_det_id("work_order", wo["work_order_code"]),
                work_order_code=wo["work_order_code"],
                asset_id=pump1_id,
                incident_id=None,
                approval_id=None,
                assigned_technician=wo["assigned_technician"],
                action_type=wo["action_type"],
                status=wo["status"],
                notes=wo["notes"],
                started_at=wo["started_at"],
                completed_at=wo["completed_at"],
            )
            .on_conflict_do_nothing(index_elements=["work_order_code"])
        )

    await session.commit()
    return {
        "hospitals": 1,
        "zones": len(ZONES),
        "assets": len(ASSETS),
        "sensors": len(SENSORS),
        "robots": 1,
        "inventory": 1,
        "users": len(USERS),
        "maintenance_assignments": len(historical_wos),
    }


async def _main() -> None:
    try:
        async with get_rw_session() as session:
            summary = await seed_database(session)
        print(f"Seed complete (idempotent): {summary}")
    finally:
        await dispose_engines()


if __name__ == "__main__":
    asyncio.run(_main())

