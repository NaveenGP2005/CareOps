"""Deterministic rover safety monitors: battery <20%, /e_stop, AMCL loss & vel cap."""

from dataclasses import dataclass

MAX_VEL_X_MPS = 0.50
LOW_BATTERY_ABORT_PCT = 20.0
MAX_AMCL_COVARIANCE = 0.50


@dataclass(frozen=True, slots=True)
class SafetyCheckResult:
    ok: bool
    abort_reason: str | None = None
    return_to_dock: bool = False
    zero_velocity: bool = False


def clamp_linear_velocity(vel_x: float, *, max_vel: float = MAX_VEL_X_MPS) -> float:
    """Enforce hard linear velocity cap (`|v_x| <= 0.50 m/s`)."""
    cap = min(max_vel, MAX_VEL_X_MPS)
    if vel_x > cap:
        return cap
    if vel_x < -cap:
        return -cap
    return vel_x


def evaluate_safety(
    *,
    battery_pct: float,
    e_stop_active: bool,
    cancelled: bool = False,
    amcl_covariance: float = 0.02,
    low_battery_abort_pct: float = LOW_BATTERY_ABORT_PCT,
) -> SafetyCheckResult:
    """Check active safety interlocks on every navigation control tick."""
    if e_stop_active:
        return SafetyCheckResult(
            ok=False,
            abort_reason="E_STOP_ACTIVE",
            return_to_dock=False,
            zero_velocity=True,
        )
    if cancelled:
        return SafetyCheckResult(
            ok=False,
            abort_reason="TASK_CANCELLED",
            return_to_dock=True,
            zero_velocity=True,
        )
    if battery_pct < low_battery_abort_pct:
        return SafetyCheckResult(
            ok=False,
            abort_reason=f"LOW_BATTERY ({battery_pct:.1f}% < {low_battery_abort_pct:.1f}%)",
            return_to_dock=True,
            zero_velocity=True,
        )
    if amcl_covariance > MAX_AMCL_COVARIANCE:
        return SafetyCheckResult(
            ok=False,
            abort_reason=f"AMCL_LOCALIZATION_LOST (cov={amcl_covariance:.2f})",
            return_to_dock=False,
            zero_velocity=True,
        )
    return SafetyCheckResult(ok=True)

