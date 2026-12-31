from contextlib import closing
from datetime import datetime
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from fleet.core import Fleet, MissionConflictError
from fleet.storage import SQLiteStorage


class PersistenceTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "fleet.db"
        self.storage = SQLiteStorage(self.path)
        self.now = 10.0
        self.fleet = Fleet(storage=self.storage, clock=lambda: self.now)

    def test_restart_recovery(self):
        self.fleet.heartbeat("robot-1", 1, 2, 90)
        self.fleet.submit(2, 2, "done")
        self.fleet.tick()
        self.assertTrue(self.fleet.complete("robot-1", "done", 1))
        self.fleet.submit(5, 6, "interrupted")
        self.fleet.tick()
        self.fleet.submit(7, 8, "waiting")
        before = self.fleet.snapshot()
        self.assertEqual(datetime.fromisoformat(before["robots"][0]["last_seen_at"]).utcoffset().total_seconds(), 0)

        # A new controller uses its own monotonic clock.
        self.now = 0.0
        recovered = Fleet(storage=SQLiteStorage(self.path), clock=lambda: self.now)
        snapshot = recovered.snapshot()
        robot = snapshot["robots"][0]
        self.assertEqual((robot["x"], robot["y"], robot["battery"]), (1, 2, 90))
        self.assertEqual(robot["last_seen_at"], before["robots"][0]["last_seen_at"])
        self.assertFalse(robot["connected"])
        self.assertIsNone(robot["last_seen"])
        self.assertIsNone(robot["heartbeat_age"])
        self.assertEqual([m["status"] for m in snapshot["missions"]],
                         ["COMPLETED", "QUEUED", "QUEUED"])
        self.assertEqual(snapshot["missions"][1]["attempt"], 1)
        self.assertIsNone(snapshot["missions"][1]["robot_id"])
        self.assertEqual(snapshot["events"][-1]["reason"], "controller_restart")
        self.assertEqual(self.storage.load()["missions"], snapshot["missions"])

        # The mission must not be dispatched until the robot sends a new heartbeat.
        recovered.tick()
        self.assertIsNone(recovered.command("robot-1"))
        self.assertFalse(recovered.complete("robot-1", "interrupted", 1))
        self.assertEqual(recovered.submit(2, 2, "done")["status"], "COMPLETED")
        with self.assertRaises(MissionConflictError):
            recovered.submit(3, 2, "done")

        recovered.heartbeat("robot-1", 1, 2, 90)
        recovered.tick()
        self.assertEqual(recovered.command("robot-1")["mission_id"], "interrupted")
        self.assertEqual(recovered.command("robot-1")["attempt"], 2)
        self.assertFalse(recovered.complete("robot-1", "interrupted", 1))
        self.assertTrue(recovered.complete("robot-1", "interrupted", 2))
        self.assertEqual(self.storage.load()["missions"][1]["status"], "COMPLETED")

    def test_database_failure_rolls_back_memory(self):
        self.fleet.heartbeat("robot-1", 0, 0, 100)
        self.fleet.submit(1, 0, "m1")
        before = self.fleet.snapshot()
        durable_before = self.storage.load()
        with closing(self.storage.connect()) as connection, connection:
            connection.execute("""
                CREATE TRIGGER reject_assignment BEFORE UPDATE ON missions
                WHEN NEW.status = 'ASSIGNED'
                BEGIN SELECT RAISE(ABORT, 'injected write failure'); END
            """)
        with self.assertRaises(sqlite3.IntegrityError):
            self.fleet.tick()
        self.assertEqual(self.fleet.snapshot(), before)
        self.assertEqual(self.storage.load(), durable_before)
        self.assertIsNone(self.fleet.command("robot-1"))
        with closing(self.storage.connect()) as connection, connection:
            connection.execute("DROP TRIGGER reject_assignment")
        self.fleet.tick()
        self.assertEqual(self.fleet.command("robot-1")["attempt"], 1)

    def test_full_history_is_durable_and_recent_events_are_bounded(self):
        for i in range(105):
            self.fleet.submit(i, 0, "mission-%d" % i)
        self.assertEqual(len(self.fleet.snapshot()["events"]), 100)
        recovered = Fleet(storage=SQLiteStorage(self.path))
        self.assertEqual(recovered.snapshot()["events"], self.fleet.snapshot()["events"])
        with closing(self.storage.connect()) as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM events").fetchone()[0], 105)
        self.assertEqual(recovered.submit(200, 0)["mission_id"], "mission-105")


if __name__ == "__main__":
    unittest.main()
