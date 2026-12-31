import unittest
from fleet.simulator import LocalSimulation, SimRobot


class SimulationTests(unittest.TestCase):
    def test_motion_and_failover(self):
        sim = LocalSimulation()
        sim.fleet.submit(4, 0, "delivery")
        sim.step(1)
        self.assertEqual(sim.fleet.command("robot-1")["mission_id"], "delivery")
        self.assertEqual(sim.robots["robot-1"].x, 1)
        sim.robots["robot-1"].online = False
        for _ in range(20):
            sim.step(1)
        mission = sim.fleet.snapshot()["missions"][0]
        self.assertEqual(mission["status"], "COMPLETED")
        self.assertEqual(mission["robot_id"], "robot-2")
        self.assertEqual(mission["attempt"], 2)

    def test_robot_moves_without_overshooting(self):
        robot = SimRobot("r", 0, 0)
        command = {"x": 1, "y": 1, "mission_id": "m", "attempt": 1}
        result = robot.advance(command, 10)
        self.assertEqual((robot.x, robot.y), (1, 1))
        self.assertEqual(result["attempt"], 1)
        self.assertLess(robot.battery, 100)


if __name__ == "__main__":
    unittest.main()
