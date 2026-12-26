# CareOps ROS 2 Workspace (`robotics/ros2_ws/src/`)

This directory is reserved for the **ROS 2 Jazzy Jalisco + Nav2** inspection rover (`ROVER-01`) packages (implemented in **Phase 5 / M5**).

Planned packages (see [`docs/CAREOPS_SYSTEM_BLUEPRINT.md`](../../../docs/CAREOPS_SYSTEM_BLUEPRINT.md)):
- `careops_description/` — `ROVER-01` URDF/Xacro (LiDAR, RGB, thermal IR, battery)
- `careops_sim/` — 2D plant-room map (`.yaml`/`.pgm`) and optional Gazebo Harmonic SDF world
- `careops_nav/` — Nav2 parameters, `twist_mux`, `nav2_loopback_sim` (baseline) and Gazebo launch files
- `careops_bridge/` — MQTT ↔ Nav2 bridge enforcing `geofence_allowlist.yaml`, `max_vel_x <= 0.5 m/s`, `/e_stop`, and low-battery return-to-dock

