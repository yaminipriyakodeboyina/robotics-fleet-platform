import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from fleet.api import FleetHTTPServer
from fleet.core import Fleet
from fleet.storage import SQLiteStorage


class FleetAPITests(unittest.TestCase):
    def setUp(self):
        self.fleet = Fleet(clock=lambda: 0.0)
        self.fleet.heartbeat("robot-1", 0, 0, 100)
        # Port 0 lets the OS choose a free port for each test.
        self.server = FleetHTTPServer(self.fleet, port=0)
        self.addCleanup(self.server.server_close)
        self.thread = Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.thread.join, 5)
        self.addCleanup(self.server.shutdown)
        self.base_url = f"http://127.0.0.1:{self.server.server_port}"

    def request(self, path, payload=None):
        data = None if payload is None else json.dumps(payload).encode("utf-8")
        request = Request(self.base_url + path, data=data,
                          headers={"Content-Type": "application/json"})
        try:
            response = urlopen(request, timeout=5)
        except HTTPError as exc:
            response = exc
        with response:
            return response.status, json.load(response), response.headers

    def test_health_and_fleet_snapshot(self):
        status, payload, _ = self.request("/health")
        self.assertEqual((status, payload), (200, {"status": "ok"}))
        status, robots, _ = self.request("/robots")
        self.assertEqual(status, 200)
        self.assertEqual(robots[0]["robot_id"], "robot-1")
        status, snapshot, _ = self.request("/fleet")
        self.assertEqual(status, 200)
        self.assertEqual(snapshot["robots"], robots)
        self.assertEqual(snapshot["missions"], [])
        self.assertEqual(snapshot["events"][0]["kind"], "ROBOT_REGISTERED")

    def test_metrics_endpoint(self):
        self.fleet.submit(2, 0, "metrics-test")
        self.fleet.tick()
        with urlopen(self.base_url + "/metrics", timeout=5) as response:
            metrics = response.read().decode("utf-8")
            self.assertEqual(response.status, 200)
            self.assertEqual(response.headers.get_content_type(), "text/plain")
            self.assertEqual(response.headers.get_param("version"), "0.0.4")
        self.assertIn('fleet_robots{state="online"} 1\n', metrics)
        self.assertIn('fleet_missions{status="assigned"} 1\n', metrics)
        self.assertIn('fleet_missions{status="queued"} 0\n', metrics)
        self.assertIn('# TYPE fleet_robot_battery_percent gauge', metrics)

    def test_submit_and_read_shared_mission_state(self):
        status, mission, headers = self.request("/missions", {
            "mission_id": "delivery-001", "x": 2, "y": 0,
        })
        self.assertEqual(status, 202)
        self.assertEqual(mission["status"], "QUEUED")
        self.assertEqual(headers["Location"], "/missions/delivery-001")
        self.fleet.tick()
        _, mission, _ = self.request("/missions/delivery-001")
        self.assertEqual(mission["status"], "ASSIGNED")
        self.assertEqual(mission["robot_id"], "robot-1")
        self.assertTrue(self.fleet.complete("robot-1", "delivery-001", 1))
        _, mission, _ = self.request("/missions/delivery-001")
        self.assertEqual(mission["status"], "COMPLETED")
        _, missions, _ = self.request("/missions")
        self.assertEqual(missions, [mission])

    def test_idempotency_and_conflict(self):
        request = {"mission_id": "same", "x": 1, "y": 0}
        self.assertEqual(self.request("/missions", request)[0], 202)
        self.assertEqual(self.request("/missions", request)[0], 202)
        self.assertEqual(len(self.fleet.snapshot()["missions"]), 1)
        self.assertEqual(self.request("/missions", dict(request, x=2))[0], 409)

    def test_persisted_http_submission_survives_restart(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / "api.db"
        self.server.fleet = Fleet(storage=SQLiteStorage(path))
        request = {"mission_id": "durable", "x": 1, "y": 2}
        self.assertEqual(self.request("/missions", request)[0], 202)
        self.server.fleet = Fleet(storage=SQLiteStorage(path))
        self.assertEqual(self.request("/missions/durable")[1]["status"], "QUEUED")
        self.assertEqual(self.request("/missions", request)[0], 202)
        self.assertEqual(self.request("/missions", dict(request, x=99))[0], 409)
        self.assertEqual(len(self.request("/missions")[1]), 1)

    def test_storage_error_returns_service_unavailable(self):
        with patch.object(self.fleet, "submit", side_effect=sqlite3.OperationalError("injected")):
            status, payload, _ = self.request("/missions", {"mission_id": "retry", "x": 1, "y": 2})
        self.assertEqual(status, 503)
        self.assertIn("retry with the same mission ID", payload["error"])
        self.assertEqual(self.fleet.snapshot()["missions"], [])

    def test_invalid_request_and_missing_mission(self):
        self.assertEqual(self.request("/missions", {"x": 1})[0], 400)
        self.assertEqual(self.request("/missions", {"x": "bad", "y": 0})[0], 400)
        self.assertEqual(self.request("/missions/missing")[0], 404)
        self.assertEqual(self.request("/missing")[0], 404)

    def test_dashboard_assets(self):
        for path, content_type, marker in [
            ("/", "text/html", b"Fleet Operations"),
            ("/dashboard.css", "text/css", b".map-frame"),
            ("/dashboard.js", "text/javascript", b'await request("/fleet")'),
        ]:
            with urlopen(self.base_url + path, timeout=5) as response:
                self.assertEqual(response.status, 200)
                self.assertEqual(response.headers.get_content_type(), content_type)
                self.assertIn(marker, response.read())
        # The static-file handler must not expose arbitrary repository files.
        self.assertEqual(self.request("/README.md")[0], 404)


if __name__ == "__main__":
    unittest.main()
