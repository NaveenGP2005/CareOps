"""Optional Gazebo Harmonic launch for >=16 GB RAM hosts (`GAZEBO_HEADLESS`/`GAZEBO_GUI`)."""

import os
from pathlib import Path

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import ExecuteProcess


def generate_launch_description() -> LaunchDescription:
    sim_dir = Path(get_package_share_directory("careops_sim"))
    world_path = str(sim_dir / "worlds" / "hospital_plant_room.sdf")
    headless = os.environ.get("ROBOT_SIM_MODE", "GAZEBO_HEADLESS").upper() == "GAZEBO_HEADLESS"
    cmd = ["gz", "sim", "-r"]
    if headless:
        cmd.append("-s")
    cmd.append(world_path)
    return LaunchDescription([ExecuteProcess(cmd=cmd, output="screen")])

