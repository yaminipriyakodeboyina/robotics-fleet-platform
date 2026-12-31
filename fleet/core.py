"""Transport-independent, thread-safe in-memory fleet control plane."""
from dataclasses import asdict, dataclass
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
    last_seen: float
    connected: bool = True
    mission_id: Optional[str] = None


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
                 clock: Callable[[], float] = time.monotonic):
        self.timeout = timeout
        self.min_battery = min_battery
        self.clock = clock
        self.robots: Dict[str, Robot] = {}
        self.missions: Dict[str, Mission] = {}
        self.events = []
        self.next_id = 1
        self.lock = RLock()

    def _event(self, kind, **fields):
        self.events.append(dict(kind=kind, timestamp=self.clock(), **fields))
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
        with self.lock:
            self._expire()
            robot = self.robots.get(robot_id)
            if robot is None:
                self.robots[robot_id] = Robot(robot_id, x, y, battery, self.clock())
                self._event("ROBOT_REGISTERED", robot_id=robot_id)
            else:
                if not robot.connected:
                    self._event("ROBOT_RECOVERED", robot_id=robot_id)
                robot.x, robot.y, robot.battery = x, y, battery
                robot.last_seen, robot.connected = self.clock(), True

    def submit(self, x, y, mission_id=None):
        """A caller-provided ID makes retries idempotent for matching payloads."""
        x, y = self._position(x, y)
        with self.lock:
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
        with self.lock:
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
        with self.lock:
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
                "robots": [dict(asdict(r), heartbeat_age=round(max(0, now-r.last_seen), 2))
                           for r in self.robots.values()],
                "missions": [asdict(m) for m in self.missions.values()],
                "events": [dict(e) for e in self.events],
            }
