"""Pydantic v2 models for the simulator control API on port 8010."""

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

from careops_schemas import DataOrigin, OperatingState


class FaultProfile(StrEnum):
    """All 7 injectable digital twin fault profiles (Blueprint Section 4)."""

    NORMAL = "NORMAL"
    GRADUAL_BEARING_DEGRADATION = "GRADUAL_BEARING_DEGRADATION"
    SUDDEN_BREAKDOWN = "SUDDEN_BREAKDOWN"
    SENSOR_THERMAL_DRIFT = "SENSOR_THERMAL_DRIFT"
    STARTUP_TRANSIENT = "STARTUP_TRANSIENT"
    EQUIPMENT_RECOVERY = "EQUIPMENT_RECOVERY"
    CONCURRENT_INCIDENTS = "CONCURRENT_INCIDENTS"


class FaultInjectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    profile: FaultProfile
    asset_id: str = Field(default="CHW-PUMP-01", min_length=1, max_length=64)
    advance_ticks: int = Field(default=0, ge=0, le=200)
    drift_bias_c: float = Field(default=35.0, ge=-100.0, le=100.0)


class AssetStateSnapshot(BaseModel):
    asset_id: str
    zone_id: str
    active_profile: FaultProfile
    operating_state: OperatingState
    latent_health_d: float = Field(ge=0.0, le=1.0)
    true_bearing_temp_c: float | None = None
    sensor_bearing_temp_c: float | None = None
    sensor_bias_c: float = 0.0
    true_motor_temp_c: float | None = None
    vibration_rms_mms: float | None = None
    extra_metrics: dict[str, float] = Field(default_factory=dict)


class SimulatorStateResponse(BaseModel):
    data_origin: DataOrigin = DataOrigin.SYNTHETIC_TWIN
    hospital_id: str
    seed: int
    tick_seconds: float
    tick_count: int
    sim_time_utc: datetime
    ambient_temp_c: float
    cooling_load_norm: float
    active_faults: dict[str, FaultProfile]
    assets: dict[str, AssetStateSnapshot]


class FaultInjectResponse(BaseModel):
    status: str = "applied"
    data_origin: DataOrigin = DataOrigin.SYNTHETIC_TWIN
    profile: FaultProfile
    asset_id: str
    advanced_ticks: int
    state: SimulatorStateResponse


class HealthResponse(BaseModel):
    status: str = "healthy"
    service: str = "careops-simulator"
    data_origin: DataOrigin = DataOrigin.SYNTHETIC_TWIN
    tick_count: int
    mqtt_connected: bool
    channels: int

