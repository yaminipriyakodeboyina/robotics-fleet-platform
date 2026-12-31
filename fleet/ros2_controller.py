"""ROS 2 adapter that feeds robot telemetry into the existing fleet controller."""
import json
import os
import sqlite3
from threading import Thread

import rclpy
from rclpy.executors import ExternalShutdownException
from rclpy.node import Node
from std_msgs.msg import String

from fleet.api import FleetHTTPServer
from fleet.core import Fleet
from fleet.storage import SQLiteStorage


class FleetControllerNode(Node):
    def __init__(self):
        super().__init__("fleet_controller")

        # The existing core owns all registration and scheduling logic.
        db_path = os.environ.get("FLEET_DB_PATH")
        self.fleet = Fleet(storage=SQLiteStorage(db_path) if db_path else None)
        if db_path:
            self.get_logger().info(f"SQLite persistence enabled: {db_path}")
        self.subscription = self.create_subscription(
            String, "/fleet/telemetry", self.receive_heartbeat, 10
        )
        self.mission_subscription = self.create_subscription(
            String, "/fleet/mission_requests", self.receive_mission, 10
        )
        self.command_publisher = self.create_publisher(
            String, "/fleet/commands", 10
        )
        self.completion_subscription = self.create_subscription(
            String, "/fleet/completions", self.receive_completion, 10
        )

        # Run the scheduler even when no robot is sending a heartbeat.
        self.timer = self.create_timer(1.0, self.check_fleet)
        self.last_status = {}
        self.last_mission_status = {}
        self.get_logger().info("Fleet controller ready; waiting for robot telemetry")

    def receive_heartbeat(self, message):
        try:
            telemetry = json.loads(message.data)
            self.fleet.heartbeat(**telemetry)
            self.get_logger().info(f"Received heartbeat: {telemetry['robot_id']}")
        except (ValueError, TypeError, KeyError) as exc:
            self.get_logger().warning(f"Invalid telemetry: {exc}")
        except sqlite3.Error as exc:
            self.get_logger().error(f"Could not persist telemetry: {exc}")

    def receive_mission(self, message):
        try:
            request = json.loads(message.data)
            mission = self.fleet.submit(**request)
            self.get_logger().info(f"Mission accepted: {mission['mission_id']}")
        except (ValueError, TypeError, KeyError) as exc:
            self.get_logger().warning(f"Invalid mission request: {exc}")
        except sqlite3.Error as exc:
            self.get_logger().error(f"Could not persist mission: {exc}")

    def receive_completion(self, message):
        try:
            completion = json.loads(message.data)
            if self.fleet.complete(**completion):
                self.get_logger().info(f"Completion accepted: {completion['mission_id']}")
            else:
                self.get_logger().debug("Ignored stale or duplicate completion")
        except (ValueError, TypeError, KeyError) as exc:
            self.get_logger().warning(f"Invalid completion: {exc}")
        except sqlite3.Error as exc:
            self.get_logger().error(f"Could not persist completion: {exc}")

    def check_fleet(self):
        try:
            self.fleet.tick()
        except sqlite3.Error as exc:
            # Never publish commands from a scheduling update that failed to commit.
            self.get_logger().error(f"Could not persist scheduling update: {exc}")
            return
        snapshot = self.fleet.snapshot()
        for robot in snapshot["robots"]:
            robot_id = robot["robot_id"]
            connected = robot["connected"]
            if self.last_status.get(robot_id) != connected:
                status = "ONLINE" if connected else "OFFLINE"
                self.get_logger().info(f"{robot_id}: {status}")
                self.last_status[robot_id] = connected

            # Repeatedly send the controller's authoritative assignment (or idle).
            if connected:
                message = String()
                message.data = json.dumps({
                    "robot_id": robot_id,
                    "command": self.fleet.command(robot_id),
                })
                self.command_publisher.publish(message)

        for mission in snapshot["missions"]:
            mission_id = mission["mission_id"]
            state = (mission["status"], mission["robot_id"], mission["attempt"])
            if self.last_mission_status.get(mission_id) != state:
                self.get_logger().info(
                    f"{mission_id}: {mission['status']}, "
                    f"robot={mission['robot_id']}, attempt={mission['attempt']}"
                )
                self.last_mission_status[mission_id] = state


def main():
    rclpy.init()
    node = None
    http_server = None
    http_thread = None
    try:
        node = FleetControllerNode()
        # Optional local HTTP API runs beside ROS callbacks in the same process.
        http_port = int(os.environ.get("FLEET_HTTP_PORT", "0"))
        if http_port != 0:
            http_host = os.environ.get("FLEET_HTTP_HOST", "127.0.0.1")
            http_server = FleetHTTPServer(node.fleet, port=http_port, host=http_host)
            http_thread = Thread(target=http_server.serve_forever, daemon=True)
            http_thread.start()
            node.get_logger().info(f"Fleet API listening on http://{http_host}:{http_port}")
        rclpy.spin(node)
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        if http_server is not None:
            if http_thread is not None and http_thread.is_alive():
                http_server.shutdown()
                http_thread.join()
            http_server.server_close()
        if node is not None:
            node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == "__main__":
    main()
