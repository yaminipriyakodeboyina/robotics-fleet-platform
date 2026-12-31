from contextlib import closing
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from fleet.storage import SQLiteStorage


class StorageTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "fleet.db"
        self.storage = SQLiteStorage(self.path)
        self.robot = dict(robot_id="robot-1", x=0.0, y=0.0, battery=100.0,
                          last_seen_at="2026-12-31T08:41:00+00:00")
        self.mission = dict(mission_id="m1", x=2.0, y=0.0, status="ASSIGNED",
                            robot_id="robot-1", attempt=1)
        self.event = dict(kind="MISSION_ASSIGNED", mission_id="m1", attempt=1,
                          timestamp=1.0, recorded_at="2026-12-31T08:41:01+00:00")

    def rows(self, table):
        with closing(self.storage.connect()) as connection:
            return [dict(row) for row in connection.execute("SELECT * FROM " + table)]

    def test_create_and_update(self):
        self.storage.save([self.robot], [self.mission], [self.event])
        self.storage.save(
            [dict(self.robot, x=2.0, battery=98.0)],
            [dict(self.mission, status="COMPLETED")],
            [dict(self.event, kind="MISSION_COMPLETED")],
        )
        self.assertEqual(len(self.rows("robots")), 1)
        self.assertEqual(self.rows("robots")[0]["battery"], 98.0)
        self.assertEqual(len(self.rows("missions")), 1)
        self.assertEqual(self.rows("missions")[0]["status"], "COMPLETED")
        events = self.rows("events")
        self.assertEqual([e["kind"] for e in events],
                         ["MISSION_ASSIGNED", "MISSION_COMPLETED"])
        self.assertEqual(json.loads(events[0]["details"])["attempt"], 1)

    def test_reopen_preserves_data(self):
        self.storage.save([self.robot], [self.mission], [self.event])
        self.storage = SQLiteStorage(self.path)
        self.assertEqual(self.rows("robots"), [self.robot])
        self.assertEqual(self.rows("missions"), [self.mission])
        self.assertEqual(len(self.rows("events")), 1)

    def test_transaction_rolls_back(self):
        with self.assertRaises(sqlite3.IntegrityError):
            self.storage.save([self.robot], [dict(self.mission, robot_id="unknown")],
                              [self.event])
        self.assertEqual(self.rows("robots"), [])
        self.assertEqual(self.rows("missions"), [])
        self.assertEqual(self.rows("events"), [])


if __name__ == "__main__":
    unittest.main()
