"""End-to-end ROS 2 tests; run inside a sourced ROS 2 environment."""

import json
from contextlib import closing
import os
from pathlib import Path
import re
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest

import rclpy
from std_msgs.msg import String


PROJECT_ROOT = Path(__file__).resolve().parents[1]


class FleetIntegrationTest(unittest.TestCase):
    def setUp(self):
        # Use a separate ROS domain from the usual manual demo (domain 0).
        os.environ.setdefault("ROS_DOMAIN_ID", "42")
        self.launcher = None
        self.log_directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.log_directory.cleanup)
        self.log_path = Path(self.log_directory.name) / "fleet.log"

        rclpy.init()
        self.addCleanup(rclpy.try_shutdown)
        self.node = rclpy.create_node("fleet_integration_test")
        self.addCleanup(self.node.destroy_node)
        self.publisher = self.node.create_publisher(
            String, "/fleet/mission_requests", 10
        )

    def start_fleet(self, db_path=None):
        # Exercise the same launch file used by the manual demo.
        with self.log_path.open("w") as log:
            self.launcher = subprocess.Popen(
                ["ros2", "launch", "launch/fleet.launch.py"],
                cwd=PROJECT_ROOT,
                stdout=log,
                stderr=subprocess.STDOUT,
                env=dict(os.environ, PYTHONUNBUFFERED="1", FLEET_HTTP_PORT="0",
                         FLEET_DB_PATH=str(db_path) if db_path else ""),
                start_new_session=True,
            )

    def read_log(self):
        return self.log_path.read_text(errors="replace")

    def wait_for(self, condition, description, timeout=20.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.launcher.poll() is not None:
                self.fail(f"Launch exited unexpectedly: {self.launcher.returncode}")
            if condition():
                return
            rclpy.spin_once(self.node, timeout_sec=0.1)
        self.fail(f"Timed out waiting for {description}")

    def wait_for_controller(self, expected, timeout=20.0):
        self.wait_for(
            lambda: any("[fleet_controller-" in line and expected in line
                        for line in self.read_log().splitlines()),
            expected,
            timeout,
        )
        print(f"PASS: {expected}", flush=True)

    def submit(self, mission_id, x, y):
        # Wait until DDS discovers the controller's mission subscriber.
        self.wait_for(
            lambda: self.publisher.get_subscription_count() >= 1,
            "mission request subscriber",
        )
        message = String()
        message.data = json.dumps({"mission_id": mission_id, "x": x, "y": y})
        self.publisher.publish(message)

    def kill_child(self, name, module, expected_arg=None):
        # ROS launch reports a separate PID for every child process.
        match = re.search(rf"\[{re.escape(name)}-\d+\]: process started with pid \[(\d+)\]",
                          self.read_log())
        self.assertIsNotNone(match, f"{name} PID was not found in the launch log")
        pid = int(match.group(1))

        # Linux /proc verifies this is our launcher's child, not another process.
        proc = Path(f"/proc/{pid}")
        status = (proc / "status").read_text()
        parent = re.search(r"^PPid:\s+(\d+)$", status, re.MULTILINE)
        self.assertIsNotNone(parent, "Child parent PID was not found")
        self.assertEqual(int(parent.group(1)), self.launcher.pid)
        cmdline = (proc / "cmdline").read_bytes().split(b"\0")
        self.assertIn(module.encode(), cmdline)
        if expected_arg is not None:
            self.assertIn(expected_arg.encode(), cmdline)

        os.kill(pid, signal.SIGKILL)
        print(f"Injected failure: {name} process stopped (pid={pid})", flush=True)

    def stop_robot_2(self):
        self.kill_child("robot_2", "fleet.ros2_robot", "robot_id:=robot-2")

    def stop_all(self):
        # Ctrl+C the launcher so it shuts down the remaining nodes.
        if self.launcher is None:
            return
        if self.launcher.poll() is None:
            self.launcher.send_signal(signal.SIGINT)
            try:
                self.launcher.wait(timeout=10)
                return
            except subprocess.TimeoutExpired:
                pass
        # Fallback cleanup for an unexpectedly exited or stuck launcher.
        try:
            os.killpg(self.launcher.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        self.launcher.wait(timeout=5)

    def test_mission_completion_and_failover(self):
        try:
            self.start_fleet()

            for robot_id in ("robot-1", "robot-2", "robot-3"):
                self.wait_for_controller(f"{robot_id}: ONLINE")

            # A short mission should complete without any reassignment.
            self.submit("integration-delivery", 2.0, 0.0)
            self.wait_for_controller(
                "integration-delivery: ASSIGNED, robot=robot-1, attempt=1"
            )
            self.wait_for_controller(
                "integration-delivery: COMPLETED, robot=robot-1, attempt=1"
            )

            # Robot 2 is closest to this destination. Stop it before arrival.
            self.submit("integration-failover", 18.0, 0.0)
            self.wait_for_controller(
                "integration-failover: ASSIGNED, robot=robot-2, attempt=1"
            )
            self.wait_for(
                lambda: any("[robot_2-" in line and "New command:" in line
                            and "integration-failover" in line
                            for line in self.read_log().splitlines()),
                "robot-2 receiving its mission command",
            )
            self.stop_robot_2()

            self.wait_for_controller("robot-2: OFFLINE")
            self.wait_for_controller(
                "integration-failover: ASSIGNED, robot=robot-1, attempt=2"
            )
            self.wait_for_controller(
                "integration-failover: COMPLETED, robot=robot-1, attempt=2",
                timeout=45.0,
            )
        except Exception:
            # Include recent combined launch and node logs on failure.
            if self.log_path.exists():
                print("\n--- fleet launch log ---", file=sys.stderr)
                print("\n".join(self.read_log().splitlines()[-100:]), file=sys.stderr)
            raise
        finally:
            self.stop_all()

    def test_controller_crash_and_restart(self):
        db_path = Path(self.log_directory.name) / "recovery.db"
        try:
            self.start_fleet(db_path)
            for robot_id in ("robot-1", "robot-2", "robot-3"):
                self.wait_for_controller(f"{robot_id}: ONLINE")

            self.submit("persist-completed", 2.0, 0.0)
            self.wait_for_controller("persist-completed: COMPLETED, robot=robot-1, attempt=1")
            self.submit("persist-interrupted", 18.0, 0.0)
            self.wait_for_controller("persist-interrupted: ASSIGNED, robot=robot-2, attempt=1")
            self.wait_for(
                lambda: any("[robot_2-" in line and "New command:" in line
                            and "persist-interrupted" in line
                            for line in self.read_log().splitlines()),
                "robot-2 receiving its mission before controller crash",
            )
            self.kill_child("fleet_controller", "fleet.ros2_controller")
            self.stop_all()

            # Check durable state after SIGKILL, before restarting the controller.
            with closing(sqlite3.connect(db_path)) as db:
                rows = dict(db.execute("SELECT mission_id, status FROM missions"))
                self.assertEqual(rows, {"persist-completed": "COMPLETED",
                                        "persist-interrupted": "ASSIGNED"})
            print("PASS: committed mission state survived controller crash", flush=True)

            # Restart the launch with the same database; do not submit either mission again.
            self.start_fleet(db_path)
            self.wait_for_controller("persist-completed: COMPLETED, robot=robot-1, attempt=1")
            # Whichever fresh heartbeat arrives first may win reassignment.
            self.wait_for(lambda: any("[fleet_controller-" in line
                                      and "persist-interrupted: ASSIGNED" in line
                                      and "attempt=2" in line
                                      for line in self.read_log().splitlines()),
                          "interrupted mission assigned on attempt 2")
            self.wait_for(lambda: any("[fleet_controller-" in line
                                      and "persist-interrupted: COMPLETED" in line
                                      and "attempt=2" in line
                                      for line in self.read_log().splitlines()),
                          "interrupted mission completed on attempt 2", timeout=45.0)
            with closing(sqlite3.connect(db_path)) as db:
                rows = list(db.execute("SELECT mission_id, status, attempt FROM missions ORDER BY rowid"))
                self.assertEqual(rows, [("persist-completed", "COMPLETED", 1),
                                        ("persist-interrupted", "COMPLETED", 2)])
                recovery = [json.loads(row[0]) for row in db.execute(
                    "SELECT details FROM events WHERE kind = 'MISSION_REQUEUED'")]
                self.assertTrue(any(e.get("mission_id") == "persist-interrupted"
                                    and e.get("reason") == "controller_restart" for e in recovery))
            print("PASS: recovered mission completed on attempt 2; recovery event persisted", flush=True)
        except Exception:
            if self.log_path.exists():
                print("\n--- fleet launch log ---", file=sys.stderr)
                print("\n".join(self.read_log().splitlines()[-100:]), file=sys.stderr)
            raise
        finally:
            self.stop_all()


if __name__ == "__main__":
    unittest.main(verbosity=2)
