"""Continuous-time differential-drive kinematics & pure-pursuit velocity controller."""

import math
from dataclasses import dataclass

DT_SEC = 0.05  # 20 Hz physics/odometry integration
MAX_LIN_VEL_MPS = 0.50
MAX_ANG_VEL_RADS = 1.20
MAX_LIN_ACC_MPS2 = 0.60
MAX_ANG_ACC_RADS2 = 2.00
TURN_IN_PLACE_RAD = 0.65


def normalize_angle(angle: float) -> float:
    """Wrap angle in radians to `[-pi, pi]`."""
    return math.atan2(math.sin(angle), math.cos(angle))


def clamp(val: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, val))


@dataclass
class DifferentialDriveState:
    """Integrated unicycle pose & actual wheel-limited velocities (`odom -> base_link`)."""

    x: float
    y: float
    yaw: float = 0.0
    v: float = 0.0
    w: float = 0.0

    def halt(self) -> None:
        self.v = 0.0
        self.w = 0.0

    def step(self, cmd_v: float, cmd_w: float, dt: float = DT_SEC) -> tuple[float, float, float]:
        """Advance pose strictly by integrating acceleration-limited velocity commands."""
        target_v = clamp(cmd_v, -MAX_LIN_VEL_MPS, MAX_LIN_VEL_MPS)
        target_w = clamp(cmd_w, -MAX_ANG_VEL_RADS, MAX_ANG_VEL_RADS)

        dv = clamp(target_v - self.v, -MAX_LIN_ACC_MPS2 * dt, MAX_LIN_ACC_MPS2 * dt)
        dw = clamp(target_w - self.w, -MAX_ANG_ACC_RADS2 * dt, MAX_ANG_ACC_RADS2 * dt)
        self.v = clamp(self.v + dv, -MAX_LIN_VEL_MPS, MAX_LIN_VEL_MPS)
        self.w = clamp(self.w + dw, -MAX_ANG_VEL_RADS, MAX_ANG_VEL_RADS)

        self.yaw = normalize_angle(self.yaw + self.w * dt)
        self.x += self.v * math.cos(self.yaw) * dt
        self.y += self.v * math.sin(self.yaw) * dt
        return self.x, self.y, self.yaw


def compute_pursuit_cmd(
    state: DifferentialDriveState,
    target: tuple[float, float],
    *,
    is_final_waypoint: bool = False,
    goal_tol_m: float = 0.14,
) -> tuple[float, float, float]:
    """Return `(cmd_v, cmd_w, dist_to_target)` for smooth differential-drive tracking."""
    dx = target[0] - state.x
    dy = target[1] - state.y
    dist = math.hypot(dx, dy)
    if dist <= goal_tol_m:
        return 0.0, 0.0, dist

    desired_yaw = math.atan2(dy, dx)
    heading_err = normalize_angle(desired_yaw - state.yaw)
    cmd_w = clamp(2.0 * heading_err, -MAX_ANG_VEL_RADS, MAX_ANG_VEL_RADS)

    if abs(heading_err) > TURN_IN_PLACE_RAD:
        # Rotate cleanly in place on sharp corridor turns.
        return 0.0, cmd_w, dist

    align_scale = max(0.2, math.cos(heading_err))
    if is_final_waypoint and dist < 0.8:
        speed = min(MAX_LIN_VEL_MPS, max(0.14, dist * 0.7))
    else:
        speed = MAX_LIN_VEL_MPS
    return speed * align_scale, cmd_w, dist


def compute_align_yaw_cmd(
    state: DifferentialDriveState,
    target_yaw: float,
    *,
    yaw_tol_rad: float = 0.08,
) -> tuple[float, float, float]:
    """Rotate in place to face the asset's inspection camera heading."""
    err = normalize_angle(target_yaw - state.yaw)
    if abs(err) <= yaw_tol_rad:
        return 0.0, 0.0, abs(err)
    return 0.0, clamp(2.0 * err, -MAX_ANG_VEL_RADS, MAX_ANG_VEL_RADS), abs(err)

