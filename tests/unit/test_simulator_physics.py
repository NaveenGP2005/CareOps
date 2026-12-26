"""Unit tests for deterministic coupled physics and all 7 fault profiles."""

from datetime import UTC, datetime

from careops_schemas import DataOrigin, OperatingState
from simulation.sensor_simulator.catalog import CHANNELS
from simulation.sensor_simulator.models import FaultProfile
from simulation.sensor_simulator.physics import PlantRoomSimulator

_START = datetime(2026, 12, 26, 10, 0, 0, tzinfo=UTC)


def _by_sensor(readings):
    return {r.sensor_id: r for r in readings}


def test_catalog_has_40_channels_and_deterministic_seeding() -> None:
    assert len(CHANNELS) == 40

    sim_a = PlantRoomSimulator(seed=42, tick_seconds=5.0, start_time=_START)
    sim_b = PlantRoomSimulator(seed=42, tick_seconds=5.0, start_time=_START)

    for _ in range(5):
        ra = sim_a.step()
        rb = sim_b.step()
        assert len(ra) == 40
        assert all(r.data_origin == DataOrigin.SYNTHETIC_TWIN for r in ra)
        assert [r.model_dump() for r in ra] == [r.model_dump() for r in rb]


def test_normal_baseline_envelope() -> None:
    sim = PlantRoomSimulator(seed=42, tick_seconds=5.0, start_time=_START)
    for _ in range(5):
        readings = _by_sensor(sim.step())

    assert 0.9 <= readings["SENS-CHW01-VIB-DE"].value <= 1.4
    assert 47.0 <= readings["SENS-CHW01-BRG-TEMP"].value <= 55.0
    assert 51.0 <= readings["SENS-CHW01-MTR-TEMP"].value <= 59.0
    assert 2.7 <= readings["SENS-CHW01-DIFF-P"].value <= 3.3
    assert 47.0 <= readings["SENS-CHW01-CURR"].value <= 53.0
    assert readings["SENS-CHW01-STATE"].operating_state == OperatingState.RUNNING_STEADY
    assert 24.0 <= readings["SENS-ENV01-AMB-T"].value <= 36.0


def test_gradual_bearing_degradation_trajectory() -> None:
    sim = PlantRoomSimulator(seed=42, tick_seconds=5.0, start_time=_START)
    sim.inject_fault(FaultProfile.GRADUAL_BEARING_DEGRADATION, "CHW-PUMP-01")
    for _ in range(70):
        readings = _by_sensor(sim.step())

    snap = sim.snapshot().assets["CHW-PUMP-01"]
    assert snap.latent_health_d >= 0.8
    assert readings["SENS-CHW01-VIB-DE"].value >= 3.6
    assert readings["SENS-CHW01-BRG-TEMP"].value >= 76.0
    assert readings["SENS-CHW01-CURR"].value >= 56.0


def test_sudden_breakdown_pump_and_header_leak() -> None:
    sim = PlantRoomSimulator(seed=42, tick_seconds=5.0, start_time=_START)
    sim.inject_fault(FaultProfile.SUDDEN_BREAKDOWN, "CHW-PUMP-01")
    readings = _by_sensor(sim.step())
    assert readings["SENS-CHW01-VIB-DE"].value >= 6.0
    assert readings["SENS-CHW01-STATE"].operating_state == OperatingState.FAULTED

    sim.inject_fault(FaultProfile.SUDDEN_BREAKDOWN, "HEADER-MAIN-01")
    readings = _by_sensor(sim.step())
    assert readings["SENS-HDR01-LEAK"].value == 1.0
    assert readings["SENS-HDR01-PRES"].value <= 2.1


def test_sensor_thermal_drift_separates_true_and_reported_temps() -> None:
    sim = PlantRoomSimulator(seed=42, tick_seconds=5.0, start_time=_START)
    sim.step()
    sim.inject_fault(FaultProfile.SENSOR_THERMAL_DRIFT, "CHW-PUMP-01", drift_bias_c=35.0)
    readings = _by_sensor(sim.step())
    snap = sim.snapshot().assets["CHW-PUMP-01"]

    assert snap.sensor_bias_c == 35.0
    assert snap.true_bearing_temp_c is not None
    assert snap.sensor_bearing_temp_c is not None
    assert 48.0 <= snap.true_bearing_temp_c <= 55.0
    assert abs((snap.sensor_bearing_temp_c - snap.true_bearing_temp_c) - 35.0) < 0.05
    assert readings["SENS-CHW01-BRG-TEMP"].value >= 83.0
    assert readings["SENS-CHW01-VIB-DE"].value < 1.5
    assert readings["SENS-CHW01-CURR"].value < 53.0


def test_startup_transient_settles_to_running_steady() -> None:
    sim = PlantRoomSimulator(seed=42, tick_seconds=5.0, start_time=_START)
    sim.inject_fault(FaultProfile.STARTUP_TRANSIENT, "CHW-PUMP-01")

    first = _by_sensor(sim.step())
    assert first["SENS-CHW01-STATE"].operating_state == OperatingState.STARTING
    assert first["SENS-CHW01-VIB-DE"].value >= 3.8

    for _ in range(5):
        settled = _by_sensor(sim.step())
    assert settled["SENS-CHW01-STATE"].operating_state == OperatingState.RUNNING_STEADY
    assert settled["SENS-CHW01-VIB-DE"].value < 1.5


def test_equipment_recovery_cools_down_and_clears_drift() -> None:
    sim = PlantRoomSimulator(seed=42, tick_seconds=5.0, start_time=_START)
    sim.inject_fault(FaultProfile.GRADUAL_BEARING_DEGRADATION, "CHW-PUMP-01")
    for _ in range(45):
        sim.step()
    assert sim.snapshot().assets["CHW-PUMP-01"].true_bearing_temp_c > 70.0

    sim.inject_fault(FaultProfile.EQUIPMENT_RECOVERY, "CHW-PUMP-01")
    for _ in range(25):
        recovered = _by_sensor(sim.step())
    assert recovered["SENS-CHW01-VIB-DE"].value < 2.0
    assert recovered["SENS-CHW01-BRG-TEMP"].value < 60.0
    assert sim.snapshot().assets["CHW-PUMP-01"].sensor_bias_c == 0.0


def test_concurrent_incidents_triggers_pump_and_ahu() -> None:
    sim = PlantRoomSimulator(seed=42, tick_seconds=5.0, start_time=_START)
    sim.inject_fault(FaultProfile.CONCURRENT_INCIDENTS, "CHW-PUMP-01")
    readings = _by_sensor(sim.step())

    assert readings["SENS-CHW01-VIB-DE"].value >= 6.0
    assert readings["SENS-AHUOT01-DP"].value > 220.0

