"""Standalone 40-channel catalog matching `hosp_blr_sim_01` (Blueprint Section 4)."""

from dataclasses import dataclass

HOSPITAL_ID = "hosp_blr_sim_01"


@dataclass(frozen=True, slots=True)
class SensorChannel:
    zone_id: str
    asset_id: str
    sensor_id: str
    metric: str
    unit: str


def _build_channels() -> tuple[SensorChannel, ...]:
    channels: list[SensorChannel] = []

    def add(zone_id: str, asset_id: str, sensor_id: str, metric: str, unit: str) -> None:
        channels.append(
            SensorChannel(
                zone_id=zone_id,
                asset_id=asset_id,
                sensor_id=sensor_id,
                metric=metric,
                unit=unit,
            )
        )

    # ROOM_MECH_A: CHW-PUMP-01 (6) & CHW-PUMP-02 (6)
    for idx, asset in ((1, "CHW-PUMP-01"), (2, "CHW-PUMP-02")):
        tag = f"CHW0{idx}"
        add("ROOM_MECH_A", asset, f"SENS-{tag}-VIB-DE", "vibration_rms_mms", "mm/s")
        add("ROOM_MECH_A", asset, f"SENS-{tag}-BRG-TEMP", "bearing_temp_c", "degC")
        add("ROOM_MECH_A", asset, f"SENS-{tag}-MTR-TEMP", "motor_surface_temp_c", "degC")
        add("ROOM_MECH_A", asset, f"SENS-{tag}-DIFF-P", "diff_pressure_bar", "bar")
        add("ROOM_MECH_A", asset, f"SENS-{tag}-CURR", "motor_current_a", "A")
        add("ROOM_MECH_A", asset, f"SENS-{tag}-STATE", "operating_state", "enum")

    # ROOM_MECH_A: CHILLER-01 (6)
    add("ROOM_MECH_A", "CHILLER-01", "SENS-CHL01-SUP-T", "chw_supply_temp_c", "degC")
    add("ROOM_MECH_A", "CHILLER-01", "SENS-CHL01-RET-T", "chw_return_temp_c", "degC")
    add("ROOM_MECH_A", "CHILLER-01", "SENS-CHL01-COND-P", "condenser_pressure_bar", "bar")
    add("ROOM_MECH_A", "CHILLER-01", "SENS-CHL01-PWR", "power_kw", "kW")
    add("ROOM_MECH_A", "CHILLER-01", "SENS-CHL01-VIB", "vibration_rms_mms", "mm/s")
    add("ROOM_MECH_A", "CHILLER-01", "SENS-CHL01-STATE", "operating_state", "enum")

    # ROOM_MECH_A: HEADER-MAIN-01 (3)
    add("ROOM_MECH_A", "HEADER-MAIN-01", "SENS-HDR01-FLOW", "flow_lpm", "L/min")
    add("ROOM_MECH_A", "HEADER-MAIN-01", "SENS-HDR01-PRES", "header_pressure_bar", "bar")
    add("ROOM_MECH_A", "HEADER-MAIN-01", "SENS-HDR01-LEAK", "floor_leak_state", "bool")

    # ROOM_MECH_B: AHU-OT-01 (5) & AHU-ICU-01 (5)
    for tag, asset in (("AHUOT01", "AHU-OT-01"), ("AHUICU01", "AHU-ICU-01")):
        add("ROOM_MECH_B", asset, f"SENS-{tag}-SAT", "supply_air_temp_c", "degC")
        add("ROOM_MECH_B", asset, f"SENS-{tag}-RH", "supply_rh_pct", "%")
        add("ROOM_MECH_B", asset, f"SENS-{tag}-DP", "filter_dp_pa", "Pa")
        add("ROOM_MECH_B", asset, f"SENS-{tag}-FAN-VIB", "fan_vibration_rms_mms", "mm/s")
        add("ROOM_MECH_B", asset, f"SENS-{tag}-VLV", "cooling_valve_pct", "%")

    # ROOM_MECH_B: DOM-PUMP-01 (3)
    add("ROOM_MECH_B", "DOM-PUMP-01", "SENS-DOM01-VIB", "vibration_rms_mms", "mm/s")
    add("ROOM_MECH_B", "DOM-PUMP-01", "SENS-DOM01-PRES", "discharge_pressure_bar", "bar")
    add("ROOM_MECH_B", "DOM-PUMP-01", "SENS-DOM01-LEAK", "floor_leak_state", "bool")

    # ROOM_ELEC_C: UPS-CRIT-01 (3)
    add("ROOM_ELEC_C", "UPS-CRIT-01", "SENS-UPS01-BATT-T", "battery_temp_c", "degC")
    add("ROOM_ELEC_C", "UPS-CRIT-01", "SENS-UPS01-LOAD", "load_pct", "%")
    add("ROOM_ELEC_C", "UPS-CRIT-01", "SENS-UPS01-HOTSPOT", "cabinet_hotspot_c", "degC")

    # ROOM_ELEC_C: PANEL-MDB-01 (2)
    add("ROOM_ELEC_C", "PANEL-MDB-01", "SENS-MDB01-BUS-T", "busbar_temp_c", "degC")
    add("ROOM_ELEC_C", "PANEL-MDB-01", "SENS-MDB01-RH", "room_humidity_pct", "%")

    # ROOM_ELEC_C: ENV-PLANT-AMB (1)
    add("ROOM_ELEC_C", "ENV-PLANT-AMB", "SENS-ENV01-AMB-T", "ambient_temp_c", "degC")

    return tuple(channels)


CHANNELS: tuple[SensorChannel, ...] = _build_channels()
ASSET_IDS: tuple[str, ...] = tuple(dict.fromkeys(ch.asset_id for ch in CHANNELS))

