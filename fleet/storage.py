"""SQLite storage for the fleet controller."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3


class SQLiteStorage:
    """Initialize a file-backed database using the fleet schema."""

    def __init__(self, path):
        if str(path) in ("", ":memory:"):
            raise ValueError("a database file path is required")
        self.path = path
        schema = Path(__file__).with_name("schema.sql").read_text(encoding="utf-8")
        with closing(self.connect()) as connection:
            connection.executescript(schema)

    def connect(self):
        """Open a connection with foreign-key checking enabled."""
        connection = sqlite3.connect(self.path)
        connection.execute("PRAGMA foreign_keys = ON")
        connection.row_factory = sqlite3.Row
        return connection

    def save(self, robots=(), missions=(), events=()):
        """Save changed rows and append new events in one transaction."""
        with closing(self.connect()) as connection, connection:
            connection.executemany("""
                INSERT INTO robots (robot_id, x, y, battery, last_seen_at)
                VALUES (:robot_id, :x, :y, :battery, :last_seen_at)
                ON CONFLICT(robot_id) DO UPDATE SET
                    x = excluded.x,
                    y = excluded.y,
                    battery = excluded.battery,
                    last_seen_at = excluded.last_seen_at
            """, robots)

            connection.executemany("""
                INSERT INTO missions (mission_id, x, y, status, robot_id, attempt)
                VALUES (:mission_id, :x, :y, :status, :robot_id, :attempt)
                ON CONFLICT(mission_id) DO UPDATE SET
                    x = excluded.x,
                    y = excluded.y,
                    status = excluded.status,
                    robot_id = excluded.robot_id,
                    attempt = excluded.attempt
            """, missions)

            connection.executemany("""
                INSERT INTO events (kind, timestamp_utc, details)
                VALUES (?, ?, ?)
            """, (
                (event["kind"], event["recorded_at"], json.dumps({
                    key: value for key, value in event.items()
                    if key not in ("kind", "recorded_at")
                }, allow_nan=False))
                for event in events
            ))

    def load(self):
        """Read one consistent snapshot, including the latest 100 events."""
        with closing(self.connect()) as connection, connection:
            connection.execute("BEGIN")
            robots = [dict(row) for row in connection.execute(
                "SELECT * FROM robots ORDER BY rowid")]
            missions = [dict(row) for row in connection.execute(
                "SELECT * FROM missions ORDER BY rowid")]
            recent = connection.execute("""
                SELECT kind, timestamp_utc, details FROM events
                ORDER BY event_id DESC LIMIT 100
            """).fetchall()
            events = [dict(json.loads(row["details"]), kind=row["kind"],
                           recorded_at=row["timestamp_utc"])
                      for row in reversed(recent)]
        return {"robots": robots, "missions": missions, "events": events}
