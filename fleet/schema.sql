-- Last known robot state. Connectivity is determined by fresh heartbeats.
CREATE TABLE IF NOT EXISTS robots (
    robot_id TEXT PRIMARY KEY NOT NULL,
    x REAL NOT NULL,
    y REAL NOT NULL,
    battery REAL NOT NULL CHECK (battery BETWEEN 0 AND 100),
    last_seen_at TEXT NOT NULL
);

-- Mission assignments reference registered robots.
CREATE TABLE IF NOT EXISTS missions (
    mission_id TEXT PRIMARY KEY NOT NULL,
    x REAL NOT NULL,
    y REAL NOT NULL,
    status TEXT NOT NULL DEFAULT 'QUEUED'
        CHECK (status IN ('QUEUED', 'ASSIGNED', 'COMPLETED')),
    robot_id TEXT REFERENCES robots(robot_id),
    attempt INTEGER NOT NULL DEFAULT 0 CHECK (attempt >= 0),
    CHECK ((status = 'QUEUED' AND robot_id IS NULL)
        OR (status IN ('ASSIGNED', 'COMPLETED') AND robot_id IS NOT NULL))
);

-- Append-only event history, ordered by event_id.
CREATE TABLE IF NOT EXISTS events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    timestamp_utc TEXT NOT NULL,
    details TEXT NOT NULL
);
