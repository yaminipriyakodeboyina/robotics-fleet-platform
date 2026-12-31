"""Transport-independent, thread-safe fleet control plane."""
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import math
from threading import RLock
import time
from typing import Callable, Dict, Optional


@dataclass
class Robot:
    robot_id: str
    x: float
    y: float
    battery: float
    last_seen: Optional[float]
    connected: bool = True
    mission_id: Optional[str] = None
    last_seen_at: Optional[str] = None


@dataclass
class Mission:
    mission_id: str
    x: float
    y: float
    status: str = "QUEUED"
    robot_id: Optional[str] = None
    attempt: int = 0


class MissionConflictError(ValueError):
    """A mission ID was reused with a different destination."""


class Fleet:
    """One authoritative scheduler; a mission attempt fences stale reports."""

    def __init__(self, timeout=4.0, min_battery=20.0,
                 clock: Callable[[], float] = time.monotonic, storage=None):
        self.timeout = timeout
        self.min_battery = min_battery
        self.clock = clock
        self.robots: Dict[str, Robot] = {}
        self.missions: Dict[str, Mission] = {}
        self.events = []
        self.next_id = 1
        self.lock = RLock()
        self.storage = storage
        self._pending_events = None
        if self.storage is not None:
            self._restore()

    @contextmanager
    def _mutation(self):
        """Keep memory and SQLite consistent under the same fleet lock."""
        with self.lock:
            if self.storage is None:
                yield
                return

            # Keep the previous state until the database commits successfully.
            old_robots = deepcopy(self.robots)
            old_missions = deepcopy(self.missions)
            old_events = list(self.events)
            old_next_id = self.next_id
            self._pending_events = []
            try:
                yield
                changed_robots = [asdict(robot) for robot in self.robots.values()
                                  if robot != old_robots.get(robot.robot_id)]
                changed_missions = [asdict(mission) for mission in self.missions.values()
                                    if mission != old_missions.get(mission.mission_id)]
                if changed_robots or changed_missions or self._pending_events:
                    self.storage.save(changed_robots, changed_missions, self._pending_events)
            except BaseException:
                self.robots = old_robots
                self.missions = old_missions
                self.events = old_events
                self.next_id = old_next_id
                raise
            finally:
                self._pending_events = None

    def _restore(self):
        """Restore durable state; wait for fresh heartbeats before dispatching."""
        data = self.storage.load()
        self.robots = {row["robot_id"]: Robot(**row, last_seen=None, connected=False)
                       for row in data["robots"]}
        self.missions = {row["mission_id"]: Mission(**row) for row in data["missions"]}
        self.events = data["events"]
        with self._mutation():
            for mission in self.missions.values():
                if mission.status == "ASSIGNED":
                    previous_robot = mission.robot_id
                    mission.status, mission.robot_id = "QUEUED", None
                    self._event("MISSION_REQUEUED", mission_id=mission.mission_id,
                                previous_robot=previous_robot, attempt=mission.attempt,
                                reason="controller_restart")

    @staticmethod
    def _utc_now():
        return datetime.now(timezone.utc).isoformat()

    def _event(self, kind, **fields):
        event = dict(kind=kind, timestamp=self.clock(), **fields)
        if self._pending_events is not None:
            event["recorded_at"] = self._utc_now()
            self._pending_events.append(event)
        self.events.append(event)
        del self.events[:-100]

    @staticmethod
    def _position(x, y):
        x, y = float(x), float(y)
        if not math.isfinite(x) or not math.isfinite(y):
            raise ValueError("coordinates must be finite")
        return x, y

    def heartbeat(self, robot_id, x, y, battery):
        """Record robot liveness using server-side monotonic time."""
        x, y = self._position(x, y)
        battery = float(battery)
        if not isinstance(robot_id, str) or not robot_id or not math.isfinite(battery) or not 0 <= battery <= 100:
            raise ValueError("invalid robot ID or battery")
        with self._mutation():
            self._expire()
            robot = self.robots.get(robot_id)
            if robot is None:
                robot = Robot(robot_id, x, y, battery, self.clock())
                self.robots[robot_id] = robot
                self._event("ROBOT_REGISTERED", robot_id=robot_id)
            else:
                if not robot.connected:
                    self._event("ROBOT_RECOVERED", robot_id=robot_id)
                robot.x, robot.y, robot.battery = x, y, battery
                robot.last_seen, robot.connected = self.clock(), True
            if self.storage is not None:
                robot.last_seen_at = self._utc_now()

    def submit(self, x, y, mission_id=None):
        """A caller-provided ID makes retries idempotent for matching payloads."""
        x, y = self._position(x, y)
        with self._mutation():
            if mission_id is None:
                while "mission-%d" % self.next_id in self.missions:
                    self.next_id += 1
                mission_id = "mission-%d" % self.next_id
                self.next_id += 1
            if not isinstance(mission_id, str) or not mission_id:
                raise ValueError("invalid mission ID")
            existing = self.missions.get(mission_id)
            if existing:
                if (existing.x, existing.y) != (x, y):
                    raise MissionConflictError("mission ID already used for a different target")
                return asdict(existing)
            mission = Mission(mission_id, x, y)
            self.missions[mission_id] = mission
            self._event("MISSION_QUEUED", mission_id=mission_id)
            return asdict(mission)

    def _expire(self):
        for robot in self.robots.values():
            if robot.connected and self.clock() - robot.last_seen >= self.timeout:
                robot.connected = False
                self._event("ROBOT_OFFLINE", robot_id=robot.robot_id)
                if robot.mission_id is not None:
                    mission = self.missions[robot.mission_id]
                    mission.status, mission.robot_id = "QUEUED", None
                    self._event("MISSION_REQUEUED", mission_id=mission.mission_id,
                                previous_robot=robot.robot_id, attempt=mission.attempt)
                    robot.mission_id = None

    def tick(self):
        """Expire disconnected robots, then assign queued work nearest-first."""
        with self._mutation():
            self._expire()
            for mission in self.missions.values():
                if mission.status != "QUEUED":
                    continue
                eligible = [r for r in self.robots.values()
                            if r.connected and r.mission_id is None and r.battery >= self.min_battery]
                if not eligible:
                    break
                robot = min(eligible, key=lambda r: (
                    math.hypot(r.x - mission.x, r.y - mission.y), r.robot_id))
                mission.status, mission.robot_id = "ASSIGNED", robot.robot_id
                mission.attempt += 1
                robot.mission_id = mission.mission_id
                self._event("MISSION_ASSIGNED", mission_id=mission.mission_id,
                            robot_id=robot.robot_id, attempt=mission.attempt)

    def complete(self, robot_id, mission_id, attempt):
        """Reject stale, duplicate, offline or wrong-owner completion."""
        with self._mutation():
            self._expire()
            mission = self.missions.get(mission_id)
            robot = self.robots.get(robot_id)
            if not (mission and robot and robot.connected
                    and mission.status == "ASSIGNED" and mission.robot_id == robot_id
                    and mission.attempt == attempt and robot.mission_id == mission_id):
                return False
            mission.status = "COMPLETED"
            robot.mission_id = None
            self._event("MISSION_COMPLETED", mission_id=mission_id, robot_id=robot_id,
                        attempt=attempt)
            return True

    def command(self, robot_id):
        """Return authoritative current assignment, or None (idle/cancel)."""
        with self.lock:
            robot = self.robots.get(robot_id)
            if not robot or not robot.connected or robot.mission_id is None:
                return None
            return asdict(self.missions[robot.mission_id])

    def snapshot(self):
        with self.lock:
            now = self.clock()
            return {
                "robots": [dict(asdict(r), heartbeat_age=(None if r.last_seen is None
                                                        else round(max(0, now-r.last_seen), 2)))
                           for r in self.robots.values()],
                "missions": [asdict(m) for m in self.missions.values()],
                "events": [dict(e) for e in self.events],
            }
