from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from fleet.core import Fleet
from fleet.metrics import render_metrics
from fleet.storage import SQLiteStorage


class MetricsTests(unittest.TestCase):
    def test_gauges_follow_failover(self):
        now = [0.0]
        fleet = Fleet(clock=lambda: now[0])
        fleet.heartbeat("a", 0, 0, 100)
        fleet.heartbeat("b", 10, 0, 90)
        fleet.submit(1, 0, "m")
        fleet.tick()
        now[0] = 4.0
        fleet.heartbeat("b", 10, 0, 90)
        fleet.tick()
        metrics = render_metrics(fleet.snapshot())
        self.assertIn('fleet_robots{state="online"} 1\n', metrics)
        self.assertIn('fleet_robots{state="offline"} 1\n', metrics)
        self.assertIn('fleet_missions{status="assigned"} 1\n', metrics)
        self.assertIn('fleet_missions_reassigned 1\n', metrics)
        self.assertIn('fleet_robot_heartbeat_age_seconds{robot_id="a"} 4.0\n', metrics)
        self.assertTrue(fleet.complete("b", "m", 2))
        metrics = render_metrics(fleet.snapshot())
        self.assertIn('fleet_missions{status="completed"} 1\n', metrics)
        self.assertIn('fleet_missions{status="assigned"} 0\n', metrics)

    def test_recovered_robot_has_no_current_heartbeat_age(self):
        with TemporaryDirectory() as directory:
            storage = SQLiteStorage(Path(directory) / "fleet.db")
            fleet = Fleet(storage=storage)
            fleet.heartbeat('robot"\\\n1', 1, 2, 88)
            recovered = Fleet(storage=storage)
            metrics = render_metrics(recovered.snapshot())
            self.assertIn('fleet_robots{state="offline"} 1\n', metrics)
            self.assertIn('fleet_robot_battery_percent{robot_id="robot\\\"\\\\\\n1"} 88.0\n', metrics)
            self.assertNotIn("fleet_robot_heartbeat_age_seconds{", metrics)


if __name__ == "__main__":
    unittest.main()
