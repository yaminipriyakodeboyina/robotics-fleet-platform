import unittest
from concurrent.futures import ThreadPoolExecutor
from fleet.core import Fleet


class FleetTests(unittest.TestCase):
    def setUp(self):
        self.now = 0.0
        self.fleet = Fleet(clock=lambda: self.now, timeout=4)
        self.fleet.heartbeat("a", 0, 0, 90)
        self.fleet.heartbeat("b", 10, 0, 90)

    def test_nearest_available_robot(self):
        self.fleet.submit(1, 0, "m")
        self.fleet.tick()
        self.assertEqual(self.fleet.command("a")["mission_id"], "m")
        self.assertIsNone(self.fleet.command("b"))

    def test_failover_and_stale_completion(self):
        self.fleet.submit(1, 0, "m")
        self.fleet.tick()
        self.now = 4
        self.fleet.heartbeat("b", 10, 0, 90)
        self.fleet.tick()
        self.assertEqual(self.fleet.command("b")["attempt"], 2)
        self.fleet.heartbeat("a", 0, 0, 90)
        self.assertFalse(self.fleet.complete("a", "m", 1))
        self.assertFalse(self.fleet.complete("b", "m", 1))
        self.assertTrue(self.fleet.complete("b", "m", 2))
        self.assertFalse(self.fleet.complete("b", "m", 2))
        self.assertEqual(self.fleet.snapshot()["missions"][0]["status"], "COMPLETED")

    def test_low_battery_is_not_eligible(self):
        self.fleet.heartbeat("a", 0, 0, 10)
        self.fleet.submit(1, 0, "m")
        self.fleet.tick()
        self.assertEqual(self.fleet.command("b")["mission_id"], "m")

    def test_queue_waits_when_all_busy(self):
        for m in ("m1", "m2", "m3"):
            self.fleet.submit(0, 0, m)
        self.fleet.tick()
        self.assertEqual(self.fleet.snapshot()["missions"][-1]["status"], "QUEUED")
        self.assertTrue(self.fleet.complete("a", "m1", 1))
        self.fleet.tick()
        self.assertEqual(self.fleet.command("a")["mission_id"], "m3")

    def test_idempotency(self):
        self.fleet.submit(1, 0, "m")
        self.fleet.tick()
        self.assertEqual(self.fleet.submit(1, 0, "m")["status"], "ASSIGNED")
        with self.assertRaises(ValueError):
            self.fleet.submit(2, 0, "m")
        self.assertEqual(len(self.fleet.snapshot()["missions"]), 1)

    def test_concurrent_mission_retries(self):
        with ThreadPoolExecutor(max_workers=10) as pool:
            list(pool.map(lambda _: self.fleet.submit(1, 1, "same"), range(100)))
        self.assertEqual(len(self.fleet.snapshot()["missions"]), 1)


if __name__ == "__main__":
    unittest.main()
