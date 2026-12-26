"""Coupled deterministic physics engine for the synthetic hospital plant room."""

import math
import random
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from careops_schemas import DataOrigin, OperatingState, QualityFlag, SensorReading
from simulation.sensor_simulator.catalog import CHANNELS, HOSPITAL_ID
from simulation.sensor_simulator.models import (
    AssetStateSnapshot,
    FaultProfile,
    SimulatorStateResponse,
)

STATE_CODES: dict[OperatingState, float] = {
    OperatingState.OFF: 0.0,
    OperatingState.STARTING: 1.0,
    OperatingState.RUNNING_STEADY: 2.0,
    OperatingState.STOPPING: 3.0,
    OperatingState.FAULTED: 4.0,
    OperatingState.MAINTENANCE: 5.0,
}

_TAU_NOMINAL_SEC = 120.0
_TAU_COOLDOWN_SEC = 45.0


@dataclass
class _AssetDynamics:
    asset_id: str
    zone_id: str
    profile: FaultProfile = FaultProfile.NORMAL
    operating_state: OperatingState = OperatingState.RUNNING_STEADY
    latent_d: float = 0.0
    true_bearing_temp_c: float = 51.0
    true_motor_temp_c: float = 55.0
    sensor_bias_c: float = 0.0
    transient_elapsed_sec: float = 0.0
    cavitation: float = 0.0
    leak_active: bool = False
    filter_dp_pa: float = 110.0
    last_vibration_mms: float = 1.15
    extra_metrics: dict[str, float] = field(default_factory=dict)


class PlantRoomSimulator:
    """Deterministic coupled-physics simulator emitting 40 `SensorReading` payloads per tick."""

    def __init__(
        self,
        *,
        seed: int = 42,
        tick_seconds: float = 5.0,
        start_time: datetime | None = None,
    ) -> None:
        self.seed = seed
        self.tick_seconds = tick_seconds
        self._rng = random.Random(seed)
        self.tick_count = 0
        self.sim_time = (start_time or datetime.now(UTC)).astimezone(UTC)
        self.ambient_temp_c = 30.0
        self.cooling_load_norm = 0.65

        asset_zones = {ch.asset_id: ch.zone_id for ch in CHANNELS}
        self._assets: dict[str, _AssetDynamics] = {
            asset_id: _AssetDynamics(asset_id=asset_id, zone_id=zone_id)
            for asset_id, zone_id in asset_zones.items()
        }
        self._assets["CHW-PUMP-02"].operating_state = OperatingState.RUNNING_STEADY

    def _noise(self, sigma: float) -> float:
        return self._rng.gauss(0.0, sigma)

    def _clamp(self, value: float, lo: float, hi: float) -> float:
        return max(lo, min(hi, value))

    def _update_environment(self) -> None:
        hour = self.sim_time.hour + self.sim_time.minute / 60.0 + self.sim_time.second / 3600.0
        diurnal = math.sin(2.0 * math.pi * ((hour - 8.0) / 24.0))
        amb = self._clamp(30.0 + 6.0 * diurnal + self._noise(0.15), 24.0, 36.0)
        load = self._clamp(0.65 + 0.25 * diurnal + self._noise(0.01), 0.35, 0.95)
        self.ambient_temp_c = round(amb, 3)
        self.cooling_load_norm = round(load, 4)

    def reset_all(self) -> None:
        """Reset all assets back to healthy nominal baseline (`NORMAL`)."""
        for st in self._assets.values():
            st.profile = FaultProfile.NORMAL
            st.operating_state = OperatingState.RUNNING_STEADY
            st.latent_d = 0.0
            st.true_bearing_temp_c = 51.0
            st.true_motor_temp_c = 55.0
            st.sensor_bias_c = 0.0
            st.transient_elapsed_sec = 0.0
            st.cavitation = 0.0
            st.leak_active = False
            st.filter_dp_pa = 110.0
            st.last_vibration_mms = 1.15
            st.extra_metrics = {}

    def inject_fault(
        self,
        profile: FaultProfile,
        asset_id: str = "CHW-PUMP-01",
        *,
        drift_bias_c: float = 35.0,
    ) -> None:
        """Apply one of the 7 fault profiles cleanly to the target asset (or plant)."""
        if asset_id not in self._assets:
            raise ValueError(f"Unknown asset_id: {asset_id!r}")

        if profile == FaultProfile.CONCURRENT_INCIDENTS:
            self.inject_fault(FaultProfile.SUDDEN_BREAKDOWN, "CHW-PUMP-01")
            ahu = self._assets["AHU-OT-01"]
            ahu.profile = FaultProfile.CONCURRENT_INCIDENTS
            ahu.filter_dp_pa = 268.0
            pump = self._assets["CHW-PUMP-01"]
            pump.profile = FaultProfile.CONCURRENT_INCIDENTS
            return

        st = self._assets[asset_id]
        st.profile = profile

        if profile == FaultProfile.NORMAL:
            st.operating_state = OperatingState.RUNNING_STEADY
            st.latent_d = 0.0
            st.sensor_bias_c = 0.0
            st.transient_elapsed_sec = 0.0
            st.cavitation = 0.0
            st.leak_active = False
            st.filter_dp_pa = 110.0
            st.true_bearing_temp_c = 51.0
            st.true_motor_temp_c = 55.0
            st.last_vibration_mms = 1.15
        elif profile == FaultProfile.GRADUAL_BEARING_DEGRADATION:
            st.operating_state = OperatingState.RUNNING_STEADY
            st.sensor_bias_c = 0.0
            st.leak_active = False
            st.latent_d = max(st.latent_d, 0.05)
        elif profile == FaultProfile.SUDDEN_BREAKDOWN:
            st.sensor_bias_c = 0.0
            if asset_id in ("HEADER-MAIN-01", "DOM-PUMP-01"):
                st.leak_active = True
                st.operating_state = OperatingState.FAULTED
            else:
                st.latent_d = 1.0
                st.cavitation = 0.45
                st.operating_state = OperatingState.FAULTED
        elif profile == FaultProfile.SENSOR_THERMAL_DRIFT:
            st.operating_state = OperatingState.RUNNING_STEADY
            st.latent_d = 0.0
            st.cavitation = 0.0
            st.sensor_bias_c = drift_bias_c
            st.true_bearing_temp_c = self._clamp(st.true_bearing_temp_c, 48.0, 54.0)
        elif profile == FaultProfile.STARTUP_TRANSIENT:
            st.latent_d = 0.0
            st.sensor_bias_c = 0.0
            st.cavitation = 0.0
            st.leak_active = False
            st.operating_state = OperatingState.STARTING
            st.transient_elapsed_sec = 0.0
        elif profile == FaultProfile.EQUIPMENT_RECOVERY:
            st.operating_state = OperatingState.RUNNING_STEADY
            st.latent_d = 0.0
            st.sensor_bias_c = 0.0
            st.cavitation = 0.0
            st.leak_active = False
            st.filter_dp_pa = 115.0

    def _step_asset(self, st: _AssetDynamics, dt: float) -> dict[str, float]:
        load = self.cooling_load_norm
        amb = self.ambient_temp_c

        if st.profile == FaultProfile.GRADUAL_BEARING_DEGRADATION:
            # Ramp d(t) smoothly toward 0.85 (~30 ticks at 5s or configurable advance_ticks)
            st.latent_d = min(0.85, st.latent_d + 0.03 * (dt / 5.0))
        elif st.profile == FaultProfile.STARTUP_TRANSIENT:
            if st.transient_elapsed_sec < 15.0:
                st.operating_state = OperatingState.STARTING
            else:
                st.operating_state = OperatingState.RUNNING_STEADY
                st.profile = FaultProfile.NORMAL
            st.transient_elapsed_sec += dt
        elif st.profile == FaultProfile.EQUIPMENT_RECOVERY:
            st.latent_d = max(0.0, st.latent_d - 0.1 * (dt / 5.0))

        # Coupled first-order thermal inertia
        tau = (
            _TAU_COOLDOWN_SEC
            if st.profile == FaultProfile.EQUIPMENT_RECOVERY
            else _TAU_NOMINAL_SEC
        )
        target_bearing = 49.0 + 3.5 * load + 33.0 * st.latent_d + 0.12 * (amb - 30.0)
        if st.profile == FaultProfile.SENSOR_THERMAL_DRIFT:
            target_bearing = 50.0 + 2.5 * load
        if st.profile == FaultProfile.EQUIPMENT_RECOVERY:
            target_bearing = 50.5 + 1.5 * load
        alpha = self._clamp(dt / tau, 0.0, 1.0)
        delta_b = alpha * (target_bearing - st.true_bearing_temp_c) + self._noise(0.08)
        st.true_bearing_temp_c += delta_b

        target_motor = 53.0 + 4.0 * load + 18.0 * st.latent_d + 0.15 * (amb - 30.0)
        st.true_motor_temp_c += alpha * (target_motor - st.true_motor_temp_c) + self._noise(0.08)

        # Quadratic vibration growth: v(t) = v0 + k1*d^2 + k2*max(0, c_cav) + eps
        v0 = 1.12 + 0.12 * load
        k1 = 3.65 if st.profile != FaultProfile.SUDDEN_BREAKDOWN else 4.9
        k2 = 1.85
        vib = v0 + k1 * (st.latent_d**2) + k2 * max(0.0, st.cavitation) + self._noise(0.03)
        is_breakdown_pump = (
            st.profile == FaultProfile.SUDDEN_BREAKDOWN
            and st.asset_id not in ("HEADER-MAIN-01", "DOM-PUMP-01")
        ) or (
            st.profile == FaultProfile.CONCURRENT_INCIDENTS
            and st.asset_id == "CHW-PUMP-01"
        )
        if is_breakdown_pump:
            vib = 6.8 + self._noise(0.08)
        elif (
            st.profile == FaultProfile.STARTUP_TRANSIENT
            and st.operating_state == OperatingState.STARTING
        ):
            # Peaks near 4.2 mm/s during the 15s starting window before settling to ~1.2 mm/s
            phase = min(1.0, max(0.0, (st.transient_elapsed_sec - dt) / 15.0))
            vib = 4.2 - 1.6 * phase + self._noise(0.04)
        vib = round(max(0.2, vib), 3)
        st.last_vibration_mms = vib

        bearing_reported = round(st.true_bearing_temp_c + st.sensor_bias_c, 3)
        motor_reported = round(st.true_motor_temp_c, 3)

        metrics: dict[str, float] = {}
        if st.asset_id in ("CHW-PUMP-01", "CHW-PUMP-02"):
            diff_p = round(3.0 + 0.15 * load - 0.55 * st.latent_d + self._noise(0.03), 3)
            curr = round(49.5 + 1.8 * load + 8.0 * st.latent_d + self._noise(0.15), 3)
            metrics = {
                "vibration_rms_mms": vib,
                "bearing_temp_c": bearing_reported,
                "motor_surface_temp_c": motor_reported,
                "diff_pressure_bar": diff_p,
                "motor_current_a": curr,
                "operating_state": STATE_CODES[st.operating_state],
            }
        elif st.asset_id == "CHILLER-01":
            supply_t = round(6.8 + 0.7 * load + 3.2 * st.latent_d + self._noise(0.08), 3)
            return_t = round(supply_t + 5.0 + 0.6 * load + self._noise(0.08), 3)
            cond_p = round(10.5 + 1.4 * load + 0.08 * (amb - 30.0) + self._noise(0.06), 3)
            pwr = round(128.0 + 34.0 * load + 18.0 * st.latent_d + self._noise(0.5), 3)
            metrics = {
                "chw_supply_temp_c": supply_t,
                "chw_return_temp_c": return_t,
                "condenser_pressure_bar": cond_p,
                "power_kw": pwr,
                "vibration_rms_mms": round(1.15 + 3.2 * (st.latent_d**2) + self._noise(0.03), 3),
                "operating_state": STATE_CODES[st.operating_state],
            }
        elif st.asset_id == "HEADER-MAIN-01":
            pres_drop = 1.2 if st.leak_active else 0.0
            flow_drop = 520.0 if st.leak_active else 0.0
            metrics = {
                "flow_lpm": round(1820.0 + 90.0 * load - flow_drop + self._noise(6.0), 3),
                "header_pressure_bar": round(3.1 - pres_drop + self._noise(0.03), 3),
                "floor_leak_state": 1.0 if st.leak_active else 0.0,
            }
        elif st.asset_id in ("AHU-OT-01", "AHU-ICU-01"):
            if st.profile == FaultProfile.CONCURRENT_INCIDENTS and st.asset_id == "AHU-OT-01":
                st.filter_dp_pa = min(285.0, st.filter_dp_pa + 1.5 * (dt / 5.0))
            elif st.profile == FaultProfile.NORMAL:
                st.filter_dp_pa = 110.0 + 10.0 * load + self._noise(1.2)
            metrics = {
                "supply_air_temp_c": round(17.8 + 0.8 * load + self._noise(0.06), 3),
                "supply_rh_pct": round(47.5 + 3.5 * load + self._noise(0.25), 3),
                "filter_dp_pa": round(st.filter_dp_pa, 3),
                "fan_vibration_rms_mms": round(
                    1.28 + 2.4 * (st.latent_d**2) + self._noise(0.03), 3
                ),
                "cooling_valve_pct": round(46.0 + 20.0 * load + self._noise(0.4), 3),
            }
        elif st.asset_id == "DOM-PUMP-01":
            pres_drop = 1.2 if st.leak_active else 0.0
            metrics = {
                "vibration_rms_mms": round(1.08 + 3.5 * (st.latent_d**2) + self._noise(0.03), 3),
                "discharge_pressure_bar": round(3.8 - pres_drop + self._noise(0.04), 3),
                "floor_leak_state": 1.0 if st.leak_active else 0.0,
            }
        elif st.asset_id == "UPS-CRIT-01":
            batt_t = 24.5 + 2.5 * load + 0.08 * (amb - 30.0) + self._noise(0.08)
            metrics = {
                "battery_temp_c": round(batt_t, 3),
                "load_pct": round(52.0 + 18.0 * load + self._noise(0.4), 3),
                "cabinet_hotspot_c": round(35.0 + 5.5 * load + self._noise(0.15), 3),
            }
        elif st.asset_id == "PANEL-MDB-01":
            bus_t = 41.0 + 6.5 * load + 0.12 * (amb - 30.0) + self._noise(0.15)
            metrics = {
                "busbar_temp_c": round(bus_t, 3),
                "room_humidity_pct": round(45.5 + 4.0 * load + self._noise(0.3), 3),
            }
        elif st.asset_id == "ENV-PLANT-AMB":
            metrics = {"ambient_temp_c": amb}

        st.extra_metrics = {k: v for k, v in metrics.items() if k != "operating_state"}
        return metrics

    def step(self, *, now: datetime | None = None) -> list[SensorReading]:
        """Advance simulation by one tick and emit all 40 validated `SensorReading` payloads."""
        self.tick_count += 1
        if now is not None:
            self.sim_time = now.astimezone(UTC)
        else:
            self.sim_time = self.sim_time + timedelta(seconds=self.tick_seconds)

        self._update_environment()
        per_asset: dict[str, dict[str, float]] = {
            asset_id: self._step_asset(st, self.tick_seconds)
            for asset_id, st in self._assets.items()
        }

        readings: list[SensorReading] = []
        for idx, ch in enumerate(CHANNELS):
            st = self._assets[ch.asset_id]
            val = per_asset[ch.asset_id][ch.metric]
            readings.append(
                SensorReading(
                    schema_version="1.0",
                    message_id=f"sim_{self.seed}_t{self.tick_count:06d}_{idx:02d}",
                    data_origin=DataOrigin.SYNTHETIC_TWIN,
                    hospital_id=HOSPITAL_ID,
                    zone_id=ch.zone_id,
                    asset_id=ch.asset_id,
                    sensor_id=ch.sensor_id,
                    metric=ch.metric,
                    value=val,
                    unit=ch.unit,
                    operating_state=st.operating_state,
                    quality_flag=QualityFlag.GOOD,
                    recorded_at=self.sim_time,
                )
            )
        return readings

    def snapshot(self) -> SimulatorStateResponse:
        """Return full internal twin state including true physical vs. biased sensor temps."""
        active_faults = {
            aid: st.profile for aid, st in self._assets.items() if st.profile != FaultProfile.NORMAL
        }
        assets_out: dict[str, AssetStateSnapshot] = {}
        for aid, st in self._assets.items():
            is_pump = aid in ("CHW-PUMP-01", "CHW-PUMP-02")
            assets_out[aid] = AssetStateSnapshot(
                asset_id=aid,
                zone_id=st.zone_id,
                active_profile=st.profile,
                operating_state=st.operating_state,
                latent_health_d=round(st.latent_d, 4),
                true_bearing_temp_c=round(st.true_bearing_temp_c, 3) if is_pump else None,
                sensor_bearing_temp_c=(
                    round(st.true_bearing_temp_c + st.sensor_bias_c, 3) if is_pump else None
                ),
                sensor_bias_c=round(st.sensor_bias_c, 3),
                true_motor_temp_c=round(st.true_motor_temp_c, 3) if is_pump else None,
                vibration_rms_mms=st.last_vibration_mms if is_pump else None,
                extra_metrics=dict(st.extra_metrics),
            )
        return SimulatorStateResponse(
            data_origin=DataOrigin.SYNTHETIC_TWIN,
            hospital_id=HOSPITAL_ID,
            seed=self.seed,
            tick_seconds=self.tick_seconds,
            tick_count=self.tick_count,
            sim_time_utc=self.sim_time,
            ambient_temp_c=self.ambient_temp_c,
            cooling_load_norm=self.cooling_load_norm,
            active_faults=active_faults,
            assets=assets_out,
        )

