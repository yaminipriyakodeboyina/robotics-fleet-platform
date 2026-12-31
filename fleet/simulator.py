"""Simple 2-D simulated robots; shared by local and ROS 2 transports."""
from dataclasses import dataclass
import math

from fleet.core import Fleet


@dataclass
class SimRobot:
    robot_id: str
    x: float
    y: float
    battery: float = 100.0
    speed: float = 1.0
    online: bool = True

    def advance(self, command, dt):
        """Move towards a target; return a fenced completion when reached."""
        if not self.online or command is None or self.battery <= 0:
            return None
        dx, dy = command["x"] - self.x, command["y"] - self.y
        distance = math.hypot(dx, dy)
        travelled = min(distance, self.speed * dt, self.battery / 0.1)
        if distance > 0:
            self.x += dx * travelled / distance
            self.y += dy * travelled / distance
        self.battery = max(0.0, self.battery - travelled * 0.1)
        if travelled >= distance:
            return {"robot_id": self.robot_id, "mission_id": command["mission_id"],
                    "attempt": command["attempt"]}
        return None

    def telemetry(self):
        return {"robot_id": self.robot_id, "x": self.x, "y": self.y,
                "battery": self.battery}


class LocalSimulation:
    def __init__(self):
        self.now = 0.0
        self.fleet = Fleet(clock=lambda: self.now)
        self.robots = {
            "robot-1": SimRobot("robot-1", 0, 0),
            "robot-2": SimRobot("robot-2", 10, 0),
            "robot-3": SimRobot("robot-3", 0, 10),
        }
        self.step(0)

    def step(self, dt=1):
        if dt < 0:
            raise ValueError("negative time step")
        self.now += dt
        for robot in self.robots.values():
            if robot.online:
                self.fleet.heartbeat(**robot.telemetry())
        self.fleet.tick()
        for robot in self.robots.values():
            if robot.online:
                completion = robot.advance(self.fleet.command(robot.robot_id), dt)
                if completion:
                    self.fleet.heartbeat(**robot.telemetry())
                    self.fleet.complete(**completion)
        self.fleet.tick()
