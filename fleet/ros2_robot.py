"""ROS 2 node that publishes a simulated robot's heartbeat and telemetry."""
import json
import math
import time

import rclpy
from rclpy.executors import ExternalShutdownException
from rclpy.node import Node
from std_msgs.msg import String

from fleet.simulator import SimRobot


class RobotNode(Node):
    def __init__(self):
        super().__init__("robot_heartbeat")

        # ROS parameters let each process use the same code with a different identity.
        self.declare_parameter("robot_id", "robot-1")
        self.declare_parameter("x", 0.0)
        self.declare_parameter("y", 0.0)

        # Reuse our existing simulated robot model.
        self.robot = SimRobot(
            self.get_parameter("robot_id").value,
            self.get_parameter("x").value,
            self.get_parameter("y").value,
        )

        # Publish robot telemetry on a named communication channel.
        self.publisher = self.create_publisher(String, "/fleet/telemetry", 10)
        self.command_subscription = self.create_subscription(
            String, "/fleet/commands", self.receive_command, 10
        )
        self.completion_publisher = self.create_publisher(
            String, "/fleet/completions", 10
        )
        self.command = None
        self.last_command_at = None
        self.command_timeout = 3.0

        # ROS 2 invokes this callback once per second.
        self.timer = self.create_timer(1.0, self.step)
        self.get_logger().info(f"Started heartbeat publisher for {self.robot.robot_id}")

    def receive_command(self, message):
        try:
            envelope = json.loads(message.data)
            if envelope["robot_id"] != self.robot.robot_id:
                return
            command = envelope["command"]
            if command is not None:
                if (command["robot_id"] != self.robot.robot_id
                        or command["status"] != "ASSIGNED"
                        or not isinstance(command["mission_id"], str)
                        or type(command["attempt"]) is not int
                        or command["attempt"] < 1):
                    raise ValueError("invalid mission assignment")
                command["x"], command["y"] = float(command["x"]), float(command["y"])
                if not math.isfinite(command["x"]) or not math.isfinite(command["y"]):
                    raise ValueError("invalid mission coordinates")
            if command != self.command:
                self.get_logger().info(f"New command: {command}")
            self.command = command
            self.last_command_at = time.monotonic()
        except (ValueError, TypeError, KeyError) as exc:
            self.get_logger().warning(f"Invalid command: {exc}")

    def step(self):
        # A disconnected controller must not leave a simulated robot moving forever.
        if (self.command is not None and self.last_command_at is not None
                and time.monotonic() - self.last_command_at >= self.command_timeout):
            self.get_logger().warning("Command timed out; stopping robot")
            self.command = None

        completion = self.robot.advance(self.command, 1.0)
        self.publish_heartbeat()

        if completion is not None:
            message = String()
            message.data = json.dumps(completion)
            self.completion_publisher.publish(message)
            self.get_logger().info(f"Completion reported: {completion['mission_id']}")

    def publish_heartbeat(self):
        message = String()
        message.data = json.dumps(self.robot.telemetry())
        self.publisher.publish(message)
        self.get_logger().info(f"Published heartbeat: {message.data}")


def main():
    rclpy.init()
    node = RobotNode()
    try:
        rclpy.spin(node)
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == "__main__":
    main()
