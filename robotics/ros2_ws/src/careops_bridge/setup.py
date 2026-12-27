from setuptools import find_packages, setup

package_name = "careops_bridge"

setup(
    name=package_name,
    version="0.1.0",
    packages=find_packages(exclude=["test"]),
    data_files=[
        ("share/ament_index/resource_index/packages", [f"resource/{package_name}"]),
        (f"share/{package_name}", ["package.xml"]),
    ],
    install_requires=["setuptools"],
    zip_safe=True,
    maintainer="CareOps Maintainers",
    maintainer_email="careops@example.invalid",
    description="CareOps MQTT <-> ROS 2 Jazzy safety-gated inspection rover bridge.",
    license="Apache-2.0",
    entry_points={
        "console_scripts": [
            "careops_bridge_node = careops_bridge.node:main",
            "thermal_sensor_node = careops_bridge.thermal_sensor_node:main",
            "world_thermal_sync_node = careops_bridge.world_thermal_sync_node:main",
        ],
    },
)

