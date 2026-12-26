"""Launch robot_state_publisher for ROVER-01."""

from pathlib import Path

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.substitutions import Command
from launch_ros.actions import Node


def generate_launch_description() -> LaunchDescription:
    pkg_dir = Path(get_package_share_directory("careops_description"))
    xacro_path = str(pkg_dir / "urdf" / "rover01.urdf.xacro")
    return LaunchDescription(
        [
            Node(
                package="robot_state_publisher",
                executable="robot_state_publisher",
                name="robot_state_publisher",
                output="screen",
                parameters=[{"robot_description": Command(["xacro ", xacro_path])}],
            )
        ]
    )

