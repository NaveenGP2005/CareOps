#!/bin/bash
set -e

source /opt/ros/jazzy/setup.bash
source /workspace/robotics/ros2_ws/install/setup.bash

exec ros2 launch careops_nav bringup_launch.py

