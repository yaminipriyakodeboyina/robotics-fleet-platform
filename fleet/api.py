"""Local HTTP interface to the fleet controller's authoritative state."""

from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sqlite3
from urllib.parse import quote, unquote, urlsplit

from fleet.core import MissionConflictError
from fleet.metrics import render_metrics


DASHBOARD_DIRECTORY = Path(__file__).with_name("dashboard")
DASHBOARD_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/dashboard.css": ("style.css", "text/css; charset=utf-8"),
    "/dashboard.js": ("app.js", "text/javascript; charset=utf-8"),
}


class FleetRequestHandler(BaseHTTPRequestHandler):
    def send_json(self, status, payload, location=None):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        if location is not None:
            self.send_header("Location", location)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = urlsplit(self.path).path
        if path in DASHBOARD_FILES:
            # Serve only these explicitly permitted files, not arbitrary paths.
            filename, content_type = DASHBOARD_FILES[path]
            body = (DASHBOARD_DIRECTORY / filename).read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(body)
            return
        if path == "/health":
            self.send_json(HTTPStatus.OK, {"status": "ok"})
            return

        # snapshot() reads a consistent copy while holding the fleet lock.
        snapshot = self.server.fleet.snapshot()
        if path == "/metrics":
            body = render_metrics(snapshot).encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif path == "/fleet":
            self.send_json(HTTPStatus.OK, snapshot)
        elif path == "/robots":
            self.send_json(HTTPStatus.OK, snapshot["robots"])
        elif path == "/missions":
            self.send_json(HTTPStatus.OK, snapshot["missions"])
        elif path.startswith("/missions/"):
            mission_id = unquote(path[len("/missions/"):])
            mission = next((m for m in snapshot["missions"]
                            if m["mission_id"] == mission_id), None)
            if mission is None:
                self.send_json(HTTPStatus.NOT_FOUND, {"error": "mission not found"})
            else:
                self.send_json(HTTPStatus.OK, mission)
        else:
            self.send_json(HTTPStatus.NOT_FOUND, {"error": "route not found"})

    def do_POST(self):
        if urlsplit(self.path).path != "/missions":
            self.send_json(HTTPStatus.NOT_FOUND, {"error": "route not found"})
            return
        if self.headers.get_content_type() != "application/json":
            self.send_json(HTTPStatus.UNSUPPORTED_MEDIA_TYPE,
                           {"error": "expected application/json"})
            return

        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0:
                raise ValueError("request body is required")
            if length > 16384:
                self.send_json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                               {"error": "request body exceeds 16 KiB"})
                return
            request = json.loads(self.rfile.read(length))
            if not isinstance(request, dict) or not {"x", "y"} <= request.keys():
                raise ValueError("x and y are required")
            if request.keys() - {"x", "y", "mission_id"}:
                raise ValueError("unknown mission request field")
            if any(type(request[key]) not in (int, float) for key in ("x", "y")):
                raise ValueError("x and y must be numbers")

            # Same scheduling and idempotency rules as a ROS mission request.
            mission = self.server.fleet.submit(**request)
        except MissionConflictError as exc:
            self.send_json(HTTPStatus.CONFLICT, {"error": str(exc)})
            return
        except sqlite3.Error:
            self.send_json(HTTPStatus.SERVICE_UNAVAILABLE,
                           {"error": "mission storage unavailable; retry with the same mission ID"})
            return
        except (ValueError, TypeError, OverflowError) as exc:
            self.send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            return

        # A request is accepted, not completed synchronously by this handler.
        status = (HTTPStatus.OK if mission["status"] == "COMPLETED"
                  else HTTPStatus.ACCEPTED)
        location = "/missions/" + quote(mission["mission_id"], safe="")
        self.send_json(status, mission, location=location)


class FleetHTTPServer(ThreadingHTTPServer):
    """Serve concurrent HTTP requests against one shared Fleet instance."""

    daemon_threads = True

    def __init__(self, fleet, port=8000, host="127.0.0.1"):
        self.fleet = fleet
        # Loopback by default; Compose can opt into a container-network listener.
        super().__init__((host, port), FleetRequestHandler)
