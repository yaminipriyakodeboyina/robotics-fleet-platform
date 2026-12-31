"""Start the fleet controller and three simulated ROS 2 robot processes."""

from pathlib import Path
import sys

from launch import LaunchDescription
from launch.actions import ExecuteProcess


def generate_launch_description():
    # Run the existing Python modules from the repository root.
    project_root = str(Path(__file__).resolve().parents[1])

    controller = ExecuteProcess(
        cmd=[sys.executable, "-m", "fleet.ros2_controller"],
        cwd=project_root,
        name="fleet_controller",
        output="screen",
    )

    # Each entry contains a robot ID, its ROS node name and its start position.
    robots = [
        ("robot-1", "robot_1", 0.0, 0.0),
        ("robot-2", "robot_2", 10.0, 0.0),
        ("robot-3", "robot_3", 0.0, 10.0),
    ]

    processes = [controller]
    for robot_id, node_name, x, y in robots:
        processes.append(ExecuteProcess(
            cmd=[
                sys.executable, "-m", "fleet.ros2_robot",
                "--ros-args", "-r", f"__node:={node_name}",
                "-p", f"robot_id:={robot_id}",
                "-p", f"x:={x}", "-p", f"y:={y}",
            ],
            cwd=project_root,
            name=node_name,
            output="screen",
        ))

    return LaunchDescription(processes)
