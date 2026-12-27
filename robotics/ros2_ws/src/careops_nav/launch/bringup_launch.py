"""Launch CareOps ROVER-01 (`LOOPBACK_2D` baseline or optional Gazebo Harmonic)."""

import os
from pathlib import Path

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import IncludeLaunchDescription
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch.substitutions import Command
from launch_ros.actions import Node


def generate_launch_description() -> LaunchDescription:
    sim_mode = os.environ.get("ROBOT_SIM_MODE", "LOOPBACK_2D").upper()
    desc_dir = Path(get_package_share_directory("careops_description"))
    sim_dir = Path(get_package_share_directory("careops_sim"))
    nav_dir = Path(get_package_share_directory("careops_nav"))

    xacro_path = str(desc_dir / "urdf" / "rover01.urdf.xacro")
    map_yaml = str(sim_dir / "maps" / "plant_room.yaml")
    geofence_yaml = str(nav_dir / "config" / "geofence_allowlist.yaml")
    twist_mux_yaml = str(nav_dir / "config" / "twist_mux.yaml")
    nav2_params = str(nav_dir / "config" / "nav2_params.yaml")

    if sim_mode in ("GAZEBO_HEADLESS", "GAZEBO_GUI"):
        return LaunchDescription(
            [
                IncludeLaunchDescription(
                    PythonLaunchDescriptionSource(str(nav_dir / "launch" / "gazebo_launch.py"))
                )
            ]
        )

    return LaunchDescription(
        [
            Node(
                package="robot_state_publisher",
                executable="robot_state_publisher",
                name="robot_state_publisher",
                output="screen",
                parameters=[{"robot_description": Command(["xacro ", xacro_path])}],
            ),
            Node(
                package="nav2_map_server",
                executable="map_server",
                name="map_server",
                output="screen",
                parameters=[{"yaml_filename": map_yaml}],
            ),
            Node(
                package="twist_mux",
                executable="twist_mux",
                name="twist_mux",
                output="screen",
                parameters=[twist_mux_yaml],
                remappings=[("cmd_vel_out", "cmd_vel")],
            ),
            Node(
                package="careops_bridge",
                executable="world_thermal_sync_node",
                name="world_thermal_sync_node",
                output="screen",
            ),
            Node(
                package="careops_bridge",
                executable="thermal_sensor_node",
                name="thermal_sensor_node",
                output="screen",
            ),
            Node(
                package="careops_bridge",
                executable="careops_bridge_node",
                name="careops_bridge",
                output="screen",
                parameters=[
                    {
                        "map_yaml": map_yaml,
                        "geofence_yaml": geofence_yaml,
                        "nav2_params": nav2_params,
                    }
                ],
            ),
        ]
    )

