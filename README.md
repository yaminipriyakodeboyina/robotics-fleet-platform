# Robotics Fleet Platform

[![CI](https://github.com/yaminipriyakodeboyina/robotics-fleet-platform/actions/workflows/ci.yml/badge.svg)](https://github.com/yaminipriyakodeboyina/robotics-fleet-platform/actions/workflows/ci.yml)

A robotics fleet control plane built with Python, ROS 2 Jazzy, SQLite, and Docker. It coordinates simulated mobile robots, schedules missions, monitors connectivity, and recovers unfinished work when either a robot or the controller fails. A REST API and live operations dashboard expose the same authoritative fleet state.

![Live fleet operations dashboard showing robot locations, health, and mission dispatch](docs/evidence/fleet-overview.png)

**[Watch the recorded live robot-failover demo (41 seconds)](docs/evidence/live-failover.gif)** · [Architecture](#architecture) · [Persistence and testing guide](docs/persistence-testing.md) · [CI](https://github.com/yaminipriyakodeboyina/robotics-fleet-platform/actions)

## Quick start

From the repository root, run the deterministic mission-failover demo with Python 3.9+ (no dependencies or ROS installation):

```bash
python3 -m fleet.demo
```

For the full ROS 2 deployment with dashboard, API, metrics, and a persistent database, use Docker Compose:

```bash
docker compose up
```

Open `http://127.0.0.1:8000/`, select a destination on the map, and submit a mission. To browse operational metrics, run `curl http://127.0.0.1:8000/metrics`. Allow a few seconds for ROS 2 and the API to initialize; if the first request fails, retry using the IPv4 loopback literal `127.0.0.1`. Stop the stack with `docker compose down` (without `-v` to preserve the database). If port 8000 is already forwarded by VS Code, use `FLEET_HOST_PORT=8001 docker compose up` and open `http://127.0.0.1:8001/`. The Compose-managed named volume is project-scoped and separate from the manual `fleet-data` volume. The Compose launch, HTTP health check, and mission metrics have been [verified on the host](docs/evidence/compose-metrics.txt).

## Verified engineering outcomes

| Scenario | Result |
| --- | --- |
| Robot process killed during an active mission | Heartbeat timeout, requeue, reassignment, and successful completion on attempt 2. [Demo evidence](docs/evidence/live-failover.gif) |
| Controller killed with SIGKILL | Completed work retained; interrupted work recovered from SQLite and completed on attempt 2. [Integration transcript](docs/evidence/sqlite-recovery.txt) |
| Original Docker container removed | New container restored the same completed mission from the mounted volume without resubmission. [Docker transcript](docs/evidence/docker-volume-persistence.txt) |
| Docker Compose deployment | Host REST and metrics endpoints reachable; completed mission gauge increased from 0 to 1 after submission. [Compose transcript](docs/evidence/compose-metrics.txt) |
| Automated tests | [24 Python tests pass locally](docs/evidence/metrics-tests.txt), and both ROS 2 integration tests passed in Docker and [GitHub Actions](https://github.com/yaminipriyakodeboyina/robotics-fleet-platform/actions/runs/52937619745). The linked hosted run predates the metrics and Compose additions. |

## Features

- Robot registration, health monitoring, and heartbeat expiration
- Mission submission, idempotent retries, and nearest-eligible-robot scheduling
- Battery-aware assignment and automatic mission reassignment after robot failures
- Attempt identifiers to reject stale mission completion reports
- Timestamped events and virtual time for deterministic tests
- Independent ROS 2 controller and robot nodes with configurable robot identities and positions
- ROS 2 mission submission, command delivery, telemetry, and completion reporting
- Runtime mission failover demonstrated across three simulated robot processes
- Optional local REST API for mission submission, fleet state, and health checks
- Browser-based fleet map, robot health, mission dispatch, and recent controller events
- Optional SQLite persistence for robot telemetry, missions, and event history, with controller restart recovery
- Prometheus-compatible metrics for robot availability, battery, heartbeat age, missions, and reassignments

## Architecture

```mermaid
flowchart LR
    Dashboard["Browser fleet dashboard"] <-->|"GET /fleet; POST /missions"| API
    Client["HTTP client / curl"] <-->|"REST requests and responses"| API
    CLI["ROS 2 CLI"] -->|Mission request| Adapter
    subgraph ControllerProcess["Fleet controller process"]
        API["REST API - localhost:8000"]
        Adapter[ROS 2 controller node]
        subgraph Fleet[Shared Fleet control plane]
            Scheduler[Nearest eligible robot scheduler]
            Health[Heartbeat monitoring and failover]
            State[(In-memory robot and mission registries)]
            Events[Timestamped event log]
            Health -->|Requeue mission| Scheduler
            Scheduler <--> State
            Health <--> State
            Scheduler --> Events
            Health --> Events
        end
        API <--> Fleet
        Adapter <--> Fleet
    end
    Monitor["Metrics scraper"] -->|GET /metrics| API
    Fleet <-->|"Atomic writes and startup recovery"| DB[(Optional SQLite database)]
    subgraph Sim[Independent simulated ROS 2 robot nodes]
        R1[Robot 1]
        R2[Robot 2]
        R3[Robot 3]
    end
    Sim -->|ROS 2 telemetry and completions| Adapter
    Adapter -->|ROS 2 mission commands| Sim
```

The diagram shows the distributed deployment with the optional browser dashboard, API, and SQLite storage enabled. The deterministic local simulator uses the same `Fleet` control plane directly, without ROS 2, HTTP, or a database.

### Engineering decisions

The mission lifecycle is intentionally small: a queued mission becomes assigned to an eligible robot, then completes only on a matching assignment attempt. Robot timeout or controller restart returns interrupted work to the queue.

```mermaid
stateDiagram-v2
    [*] --> QUEUED: submit mission
    QUEUED --> ASSIGNED: select robot and increment attempt
    ASSIGNED --> COMPLETED: matching completion
    ASSIGNED --> QUEUED: robot timeout or controller restart
    COMPLETED --> [*]
```

| Challenge | Approach |
| --- | --- |
| Concurrent updates | A shared reentrant lock serializes access to fleet state so robot and mission assignments remain consistent. |
| Duplicate mission requests | A caller-provided mission ID makes matching submissions idempotent; reuse with a different destination is rejected. |
| Robot availability | Scheduling considers connection state, battery level, and existing assignments, then chooses the nearest eligible robot by Euclidean distance. |
| Failure recovery | Missing heartbeats beyond the configured timeout mark a robot offline and requeue its unfinished mission. |
| Stale completions | Each assignment increments an attempt identifier; completions must match the current robot, mission, and attempt. |
| Reproducible testing | An injectable monotonic clock lets tests advance virtual time without sleeping. |
| Controller disconnection | Robot nodes stop advancing their simulated position if command updates are missing for three seconds. |
| Controller restart | SQLite saves changed robot and mission rows and appends new events in a transaction; interrupted missions return to the queue and robots require fresh heartbeats. |
| Database write failure | Restore the previous in-memory state under the fleet lock; do not publish commands from a failed scheduler update. |

## Run locally

The simulator works with Python 3.9 or later; Python 3.12 or later is recommended. No third-party packages are needed.

```bash
python3 -m fleet.demo
```

The demo simulates three robots, submits two missions, disconnects one robot, and verifies that both missions complete after failover.

### Sample run and output

In the demo, robot-1 goes offline after its first assignment. The scheduler detects the missed heartbeats four simulated seconds later, requeues the delivery, and assigns it to robot-2. The inspection mission completes independently on robot-3.

```text
Injected failure: robot-1 stopped sending heartbeats.

{"kind": "ROBOT_REGISTERED", "timestamp": 0.0, "robot_id": "robot-1"}
{"kind": "ROBOT_REGISTERED", "timestamp": 0.0, "robot_id": "robot-2"}
{"kind": "ROBOT_REGISTERED", "timestamp": 0.0, "robot_id": "robot-3"}
{"kind": "MISSION_QUEUED", "timestamp": 0.0, "mission_id": "delivery-001"}
{"kind": "MISSION_QUEUED", "timestamp": 0.0, "mission_id": "inspection-001"}
{"kind": "MISSION_ASSIGNED", "timestamp": 1.0, "mission_id": "delivery-001", "robot_id": "robot-1", "attempt": 1}
{"kind": "MISSION_ASSIGNED", "timestamp": 1.0, "mission_id": "inspection-001", "robot_id": "robot-3", "attempt": 1}
{"kind": "MISSION_COMPLETED", "timestamp": 2.0, "mission_id": "inspection-001", "robot_id": "robot-3", "attempt": 1}
{"kind": "ROBOT_OFFLINE", "timestamp": 5.0, "robot_id": "robot-1"}
{"kind": "MISSION_REQUEUED", "timestamp": 5.0, "mission_id": "delivery-001", "previous_robot": "robot-1", "attempt": 1}
{"kind": "MISSION_ASSIGNED", "timestamp": 5.0, "mission_id": "delivery-001", "robot_id": "robot-2", "attempt": 2}
{"kind": "MISSION_COMPLETED", "timestamp": 10.0, "mission_id": "delivery-001", "robot_id": "robot-2", "attempt": 2}

PASS: both missions completed; the disconnected robot's mission was reassigned.
```

| Virtual time (s) | Result |
| ---: | --- |
| 0 | Three robots registered; both missions queued. |
| 1 | Delivery assigned to robot-1 and inspection to robot-3. |
| 2 | Inspection completed. |
| 5 | Robot-1 declared offline; delivery reassigned to robot-2 (attempt 2). |
| 10 | Delivery completed; both missions successful. |

## Run the distributed ROS 2 simulation

The ROS 2 adapters reuse the same `Fleet` and `SimRobot` classes as the local simulation. The controller and three robot nodes run as separate processes, with messages exchanged over ROS 2 topics.

```mermaid
flowchart LR
    Launcher["ROS 2 Launch: fleet.launch.py"]
    CLI["ROS 2 CLI: submit mission"] --> Requests["/fleet/mission_requests"]
    Requests --> Controller
    Dashboard["Browser fleet dashboard"] <-->|"GET /fleet every 1 s; POST /missions"| API
    HTTPClient["HTTP client / curl"] <-->|"GET /robots; GET /missions; GET /health"| API
    subgraph ControllerProcess["Fleet controller process"]
        Controller[Fleet controller node]
        Core[Fleet scheduler and shared state]
        API["Optional local REST API - port 8000"]
        Controller <--> Core
        API <--> Core
    end
    Core <-->|"Transactional state and events; restore on startup"| DB[(Optional SQLite database)]
    subgraph Robots[Independent ROS 2 robot processes]
        R1[Robot 1]
        R2[Robot 2]
        R3[Robot 3]
    end
    Controller --> Commands["/fleet/commands"]
    Commands --> Robots
    Robots --> Telemetry["/fleet/telemetry"]
    Telemetry --> Controller
    Robots --> Completions["/fleet/completions"]
    Completions --> Controller
    Launcher -. starts and stops .-> ControllerProcess
    Launcher -. starts and stops .-> Robots
```

The launch file manages the lifecycle of the four processes. The ROS 2 CLI is a separate client used to submit missions after those processes are running. Dashed arrows represent process orchestration; solid arrows represent runtime data flow.

When enabled, the HTTP server serves the dashboard and REST endpoints. The dashboard polls `GET /fleet` once per second and sends `POST /missions` when an operator submits work. The HTTP server runs in a separate thread inside the fleet controller process, reading and updating the same `Fleet` instance as the ROS 2 callbacks. It does not launch a second scheduler or create a separate mission registry. All available REST endpoints are listed in the API section below.

| Topic | Publisher | Subscriber | Payload |
| --- | --- | --- | --- |
| `/fleet/telemetry` | Robot nodes | Controller | Robot ID, position, battery |
| `/fleet/mission_requests` | CLI or client | Controller | Mission ID and target coordinates |
| `/fleet/commands` | Controller | Robot nodes | Robot ID and current mission, or `null` for idle |
| `/fleet/completions` | Robot nodes | Controller | Robot ID, mission ID, and assignment attempt |

All four topics use `std_msgs/msg/String` carrying JSON for this prototype. The controller sends authoritative commands every second, while each robot publishes telemetry and advances its simulated position on its own one-second timer. The controller expires missing robot heartbeats after four seconds and reassigns unfinished missions.

### 1. Start a ROS 2 environment

With Docker running, execute these commands from the repository root. The read-only mount shares the local source code with the container.

```bash
docker pull ros:jazzy-ros-base
docker run -it --rm --name ros2-fleet \
  -v "$PWD:/workspace:ro" \
  -w /workspace ros:jazzy-ros-base bash
```

### Quick launch: start the entire fleet with one command

Inside `/workspace` in the container, load ROS 2 and run the launch file:

```bash
source /opt/ros/jazzy/setup.bash
ros2 launch launch/fleet.launch.py
```

This starts the controller and three independent robot processes with the same identities and starting positions as the manual commands below. Their output appears in one terminal. The launch file uses ROS 2 `ExecuteProcess` actions so the existing Python modules do not need to be installed as a ROS package. Press Ctrl+C in the launch terminal to shut down the fleet. Use a separate terminal for mission submission and inspection (step 3 onward).

**Verified sample output** (selected lines from the Docker-based ROS 2 Jazzy launch test):

```text
[INFO] [fleet_controller-1]: process started with pid [64376]
[INFO] [robot_1-2]: process started with pid [64378]
[INFO] [robot_2-3]: process started with pid [64380]
[INFO] [robot_3-4]: process started with pid [64382]
[fleet_controller-1] [INFO] [1798702446.262428254] [fleet_controller]: robot-1: ONLINE
[fleet_controller-1] [INFO] [1798702447.261810087] [fleet_controller]: robot-3: ONLINE
[fleet_controller-1] [INFO] [1798702447.262089712] [fleet_controller]: robot-2: ONLINE
...
[WARNING] [launch]: user interrupted with ctrl-c (SIGINT)
[INFO] [robot_3-4]: process has finished cleanly [pid 64382]
[INFO] [fleet_controller-1]: process has finished cleanly [pid 64376]
[INFO] [robot_1-2]: process has finished cleanly [pid 64378]
[INFO] [robot_2-3]: process has finished cleanly [pid 64380]
```

The four processes started with distinct process IDs, all three robots registered and published heartbeats, and the launcher shut all four processes down cleanly on Ctrl+C. Mission execution and failure recovery were verified separately using the manual launch method described below.

Stop any manually started controller and robot processes before launching the fleet to avoid duplicate nodes. For the manual failover experiment in step 5, use the separate-terminal method below so you can stop a single robot independently.

### Manual launch (alternative)

Inside the container, load the ROS 2 environment and start the controller:

```bash
source /opt/ros/jazzy/setup.bash
python3 -m fleet.ros2_controller
```

### 2. Launch three independent robots

Open three additional terminals. In each terminal, join the same container with `docker exec -it ros2-fleet bash` and run `source /opt/ros/jazzy/setup.bash` before starting one of the following nodes:

```bash
# Terminal 2: Robot 1 starts at (0, 0)
python3 -m fleet.ros2_robot --ros-args \
  -r __node:=robot_1 -p robot_id:=robot-1
```

```bash
# Terminal 3: Robot 2 starts at (10, 0)
python3 -m fleet.ros2_robot --ros-args \
  -r __node:=robot_2 -p robot_id:=robot-2 -p x:=10.0
```

```bash
# Terminal 4: Robot 3 starts at (0, 10)
python3 -m fleet.ros2_robot --ros-args \
  -r __node:=robot_3 -p robot_id:=robot-3 -p y:=10.0
```

### 3. Inspect the running system

From another sourced terminal in the same container:

```bash
ros2 node list
ros2 topic info /fleet/telemetry
ros2 topic echo /fleet/telemetry
```

With all four nodes active and no additional monitoring subscriber, the telemetry topic reports three publishers and one subscriber.

### 4. Complete a mission

Submit a destination at `(4, 0)`:

```bash
ros2 topic pub --once /fleet/mission_requests \
  std_msgs/msg/String \
  "data: '{\"mission_id\":\"delivery-001\",\"x\":4.0,\"y\":0.0}'"
```

Robot 1 is the nearest eligible robot, moves toward the destination, and sends a completion report. The controller validates the mission ID, robot ID, and assignment attempt before marking the mission complete.

### 5. Demonstrate automatic failover

After the previous mission completes, submit a longer mission at `(20, 0)`:

```bash
ros2 topic pub --once /fleet/mission_requests \
  std_msgs/msg/String \
  "data: '{\"mission_id\":\"failover-001\",\"x\":20.0,\"y\":0.0}'"
```

Once robot-2 is assigned, stop its process with Ctrl+C before it reaches the target. Keep the controller and the other robot nodes running.

**Verified sample output** (selected lines from a manual ROS 2 Jazzy run):

```text
[INFO] [1798700702.469161002] [fleet_controller]: Mission accepted: failover-001
[INFO] [1798700703.022148669] [fleet_controller]: failover-001: ASSIGNED, robot=robot-2, attempt=1
[INFO] [1798700704.392752753] [fleet_controller]: Received heartbeat: robot-2
[INFO] [1798700709.019710672] [fleet_controller]: robot-2: OFFLINE
[INFO] [1798700709.020254214] [fleet_controller]: failover-001: ASSIGNED, robot=robot-1, attempt=2
[INFO] [1798700724.324483763] [fleet_controller]: Completion accepted: failover-001
[INFO] [1798700725.025508513] [fleet_controller]: failover-001: COMPLETED, robot=robot-1, attempt=2
```

Robot 2 was marked offline approximately 4.63 seconds after its last received heartbeat, and the mission was reassigned during the same scheduler cycle. Robot 1 completed the mission on attempt 2. These observed timings are specific to this simulated run, not a production latency benchmark.

For IDE navigation in a VS Code window attached to the Jazzy container, select `/usr/bin/python3` and add `/opt/ros/jazzy/lib/python3.12/site-packages` to the remote Python analysis extra paths if Pylance cannot resolve ROS 2 imports.

## REST API for mission management

Enable the optional API when starting the fleet inside the ROS 2 Jazzy container:

```bash
source /opt/ros/jazzy/setup.bash
FLEET_HTTP_PORT=8000 ros2 launch launch/fleet.launch.py
```

The API binds to `127.0.0.1` inside the container and is disabled by default when `FLEET_HTTP_PORT` is unset or zero. Run the following commands from a separate terminal inside the same container after the robots register.

| Method | Endpoint | Purpose |
| --- | --- | --- |
| GET | `/` | Fleet operations dashboard |
| GET | `/health` | HTTP service liveness |
| GET | `/metrics` | Prometheus-compatible fleet gauges |
| GET | `/fleet` | Consistent snapshot of robots, missions, and recent events |
| GET | `/robots` | Robot positions, battery, and connection status |
| GET | `/missions` | List missions |
| GET | `/missions/{mission_id}` | Read the current mission status |
| POST | `/missions` | Submit a mission with optional caller-defined ID |

```bash
curl http://127.0.0.1:8000/health
curl http://127.0.0.1:8000/robots

curl -i -X POST http://127.0.0.1:8000/missions \
  -H 'Content-Type: application/json' \
  -d '{"mission_id":"api-delivery-001","x":4.0,"y":0.0}'

curl http://127.0.0.1:8000/missions/api-delivery-001
curl http://127.0.0.1:8000/fleet
```

The mission submission returns HTTP `202 Accepted` for pending work, along with a `Location` header for polling the mission. The scheduler runs asynchronously; a completed mission returns its authoritative state when queried. Repeating the same request does not create another mission; a retry of an already completed mission returns `200 OK`. Reusing the ID with another destination returns `409 Conflict`. Invalid requests return `400 Bad Request` and missing resources return `404 Not Found`.

**Verified output** (selected HTTP responses from the ROS 2 Jazzy Docker run):

```text
HTTP/1.0 202 Accepted
Location: /missions/api-delivery-001

{"mission_id": "api-delivery-001", "x": 4.0, "y": 0.0, "status": "QUEUED", "robot_id": null, "attempt": 0}

GET /missions/api-delivery-001
{"mission_id": "api-delivery-001", "x": 4.0, "y": 0.0, "status": "COMPLETED", "robot_id": "robot-1", "attempt": 1}
```

The controller logged the assignment to robot-1, received its completion report over ROS 2, and marked the same HTTP-submitted mission complete. The `/robots` endpoint also returned all three registered robots as connected.

The HTTP adapter uses Python's standard library without additional dependencies. It is intended only for local development: it does not implement authentication or TLS. It shares the controller's optional SQLite persistence. If a database write fails, mission submission returns `503 Service Unavailable`; callers should retry with the same mission ID. `/health` reports HTTP service liveness, not database readiness. Automated HTTP tests exercise real requests against a shared `Fleet` instance, including persistence and error handling; the original combined HTTP and ROS 2 mission flow was verified manually in Docker.

### Operational metrics

`GET /metrics` serves Prometheus text exposition format 0.0.4 without an additional dependency. The metrics read a consistent fleet snapshot under the fleet lock; they do not modify the scheduler.

| Metric | Meaning |
| --- | --- |
| `fleet_robots{state}` | Count of online or offline robots |
| `fleet_missions{status}` | Count of queued, assigned, or completed missions |
| `fleet_missions_reassigned` | Count of missions assigned more than once |
| `fleet_robot_battery_percent{robot_id}` | Last reported battery percentage |
| `fleet_robot_heartbeat_age_seconds{robot_id}` | Time since the last heartbeat in this controller lifetime; omitted until a recovered robot sends fresh telemetry |

All are gauges derived from current state. No mission ID labels are exported, so each mission does not create a new monitoring time series. Per-robot series still increase with the number of robots. These metrics can be scraped by a Prometheus-compatible collector; a collector, alert rules, and Grafana deployment are not included. The endpoint and its changing values during deterministic failover are covered by Python tests.

**Verified live Compose smoke test:** the fleet registered all three robots, the internal `/health` request returned `{"status": "ok"}`, and the host API accepted one mission. The metrics changed from zero to one completed mission, without any queued or assigned work remaining. See [the actual terminal output](docs/evidence/compose-metrics.txt).

When launching manually, the API binds to `127.0.0.1` by default. `FLEET_HTTP_HOST` can explicitly set another listen address. Compose sets `0.0.0.0` inside the container and maps the host port to `127.0.0.1` for local development. Do not expose this unauthenticated prototype to untrusted networks.

## Live fleet dashboard

Start the same fleet with the HTTP API enabled:

```bash
source /opt/ros/jazzy/setup.bash
FLEET_HTTP_PORT=8000 ros2 launch launch/fleet.launch.py
```

In the VS Code window attached to the container, open the **Ports** tab, select **Forward a Port**, and enter `8000`. Open the displayed local address in a browser (normally `http://localhost:8000/`). Forwarding the port allows access to the container's loopback-only API without binding it to a network interface. Use the local port shown by VS Code if it selects a different one.

The dashboard shows:

- A fleet map with live robot positions, pending mission destinations, and assignment paths.
- Connection status, battery levels, and current assignments for each robot.
- Online robot and mission counts, mission history, and the most recent controller events.
- A mission form that accepts coordinates or a target selected by clicking the map.

The browser loads its HTML, CSS, and JavaScript from the same HTTP server. JavaScript polls `GET /fleet` every second and submits missions using `POST /missions`. No extra web server, JavaScript framework, or external service is required. If a submission fails, the form retains its mission ID for a safe retry. If communication is lost, the dashboard labels the previous snapshot as stale and disables mission submission.

**Verified dashboard run:** the browser displayed the live positions and battery levels of three simulated robots, accepted missions selected on the map, and showed ten completed missions. During a failure experiment, robot-2 went offline and the dashboard showed two of three robots connected. Its unfinished mission was requeued, assigned to robot-3 on attempt 2, and successfully completed. The mission table and recent events made the full recovery sequence visible without reading terminal logs.

The dashboard routes, JavaScript syntax, and browser functionality with the ROS 2 simulation have been verified. The screenshot-based dashboard verification is manual; the automated suite covers the HTTP asset routes and fleet API, not browser interactions.

### Demo & failure recovery

**Live failover recording** — In a real Docker-based ROS 2 demo, the mission `failover-demo-final` was assigned to robot-2. Robot-2 was stopped while traveling, the controller detected the missed heartbeats, and robot-3 completed the mission on attempt 2. The animated capture uses actual browser frames sampled from the live dashboard (approximately 41 seconds of playback, including a final hold).

![Animated live dashboard recording showing a robot failure, mission reassignment, and successful completion](docs/evidence/live-failover.gif)

**Live mission execution** — Robot 2 has been assigned a mission to `(24, 16)`. The fleet map shows its observed position and route to the destination, while the mission table records attempt 1.

![Live fleet dashboard showing robot-2 executing an assigned mission](docs/evidence/active-mission.jpg)

**Fleet health during failure** — In a separate demo run, ten missions completed and the dashboard shows that robot-2 is offline, with two robots still online.

![Fleet overview with two online robots, one offline robot, and ten completed missions](docs/evidence/fleet-overview.png)

**Automatic failover** — The same demo's event feed records robot-2 going offline, its active mission being requeued, and robot-3 completing the reassigned mission on attempt 2.

![Mission history and event feed showing robot-2 failure and successful reassignment to robot-3](docs/evidence/mission-failover.png)

## SQLite persistence and controller recovery

Set `FLEET_DB_PATH` to enable file-backed persistence in the ROS 2 controller. If it is unset, the controller continues to use memory only. The schema initializes automatically with `CREATE TABLE IF NOT EXISTS`, so restarting does not erase existing data. No separate database server is required.

| Table | Durable data |
| --- | --- |
| `robots` | Robot ID (primary key), last reported x/y coordinates, battery, UTC heartbeat time |
| `missions` | Mission ID (primary key), target x/y, status, assigned robot ID (nullable foreign key), attempt counter |
| `events` | Increasing event ID, event kind, UTC timestamp, JSON details |

```mermaid
erDiagram
    robots |o--o{ missions : "assigned to"
    robots {
        TEXT robot_id PK
        REAL x
        REAL y
        REAL battery
        TEXT last_seen_at
    }
    missions {
        TEXT mission_id PK
        REAL x
        REAL y
        TEXT status
        TEXT robot_id FK "nullable while queued"
        INTEGER attempt
    }
    events {
        INTEGER event_id PK
        TEXT kind
        TEXT timestamp_utc
        TEXT details "JSON"
    }
```

The [actual SQLite schema](fleet/schema.sql) includes battery, status, attempt, and assignment constraints. The events table is append-only history; its JSON details can contain mission and robot identifiers, but these are not relational foreign keys. Connection state is intentionally not persisted as an authoritative flag: the controller requires fresh robot heartbeats after restart.

Robot and mission updates use UPSERT. The controller's mutation context holds the fleet lock across the modification and SQLite transaction. It only writes changed rows and new events, restoring an in-memory backup if a write fails. The database retains the full event history while `GET /fleet` returns the latest 100 events. The dashboard displays local wall-clock time for persisted events.

When restarting the controller, completed and queued missions are restored as-is. Assigned missions are requeued with their previous attempt counter and a `MISSION_REQUEUED` event with `reason: controller_restart`. The next assignment increments the attempt, rejecting stale completion reports. Robots are restored with last-known telemetry but marked offline until a fresh heartbeat arrives. The old monotonic heartbeat clock is deliberately not used across restarts; `last_seen_at` records UTC and `heartbeat_age` is null until a new heartbeat arrives.

### Test a process restart in the existing container

Stop any existing fleet launch with Ctrl+C before running a new one. Inside `/workspace`, run:

```bash
source /opt/ros/jazzy/setup.bash
FLEET_DB_PATH=/tmp/fleet.db FLEET_HTTP_PORT=8000 ros2 launch launch/fleet.launch.py
```

In a second container terminal, submit a short mission (choose a new ID if repeating the demo):

```bash
curl -i -X POST http://127.0.0.1:8000/missions \
  -H 'Content-Type: application/json' \
  -d '{"mission_id":"durable-delivery-001","x":4.0,"y":0.0}'
curl http://127.0.0.1:8000/missions/durable-delivery-001
```

Poll until the mission is `COMPLETED`. Then stop the launch with Ctrl+C, restart it with the same `FLEET_DB_PATH`, and query the mission again. It should still be `COMPLETED`, without resubmission. To test interrupted work, submit a new mission with a distant target, wait for `ASSIGNED`, stop the launch before completion, then restart. Its attempt should increment on reassignment, and it should eventually complete. `/tmp/fleet.db` survives a controller restart but not container removal.

### Preserve the database across Docker container recreation

Run these commands on the **host** from the repository root, not inside the existing container. Stop the old fleet launch first to avoid running duplicate robot IDs.

```bash
docker volume create fleet-data
docker run -it --rm --name ros2-fleet-persistent \
  -v "$PWD:/workspace:ro" \
  --mount type=volume,source=fleet-data,target=/data \
  -w /workspace ros:jazzy-ros-base bash
```

Inside the new container:

```bash
source /opt/ros/jazzy/setup.bash
FLEET_DB_PATH=/data/fleet.db FLEET_HTTP_PORT=8000 ros2 launch launch/fleet.launch.py
```

Attach VS Code to `ros2-fleet-persistent` and forward port 8000 as before. To verify container-level persistence, submit and complete a mission, stop the launch, exit the container, rerun the same `docker run` command, and relaunch with `/data/fleet.db`. The named volume remains even though `--rm` removes the container. The mission should remain visible in REST and the dashboard. The new volume is separate from the earlier `/tmp/fleet.db`; it starts empty on its first use.

```bash
docker volume inspect fleet-data
```

**Verified container recreation (December 31, 2026).** A mission was completed on robot-1, the original `--rm` container was stopped and confirmed absent from `docker ps -a`, and the `fleet-data` volume remained. A new container using the same database path returned the original mission through the REST API without resubmission:

| Before container removal | After container recreation |
| --- | --- |
| `volume-check-1798707684` — COMPLETED, robot-1, attempt 1 | `volume-check-1798707684` — COMPLETED, robot-1, attempt 1 |

See the [recorded Docker volume persistence output](docs/evidence/docker-volume-persistence.txt).

To query the database from inside the container without installing the SQLite CLI:

```bash
python3 - <<'PY'
import sqlite3
with sqlite3.connect('/data/fleet.db') as db:
    for row in db.execute('SELECT mission_id, status, robot_id, attempt FROM missions'):
        print(row)
PY
```

This is a single-controller design, not a replicated database or multi-leader scheduler. Storage backups, lifecycle/retention, and migrations are future work. The controller makes a copy of small in-memory registries to support rollback; this and synchronous telemetry writes would need optimization at production fleet scale. Robot processes themselves are simulated and reset their positions if restarted; freshness is established by new telemetry rather than assuming the persisted position is current.

### Persistence testing and interview preparation

The dedicated [persistence testing guide](docs/persistence-testing.md) documents the design, step-by-step test procedures, actual evidence, and interview questions. It distinguishes Python unit/API tests, ROS 2 crash recovery, and Docker container recreation.

| Verification | Result | Evidence |
| --- | --- | --- |
| Python unit, API, and persistence tests | 21 passed | [Test output](docs/evidence/python-tests.txt) |
| ROS 2 controller crash and robot failover | 2 passed in 60.532 seconds | [Test output](docs/evidence/sqlite-recovery.txt) |
| Docker volume persistence | Completed mission restored after container removal and recreation | [Terminal output](docs/evidence/docker-volume-persistence.txt) |

## Run tests

```bash
python3 -m unittest discover -s tests -v
```

The CI workflow runs the transport-independent unit tests and local failover demo on pushes and pull requests targeting `main`, using Python 3.12 and 3.14. Python 3.9 is not part of the CI matrix because it is unavailable on the current hosted Ubuntu runner.

### ROS 2 end-to-end integration test

From `/workspace` inside the ROS 2 Jazzy Docker container, run:

```bash
source /opt/ros/jazzy/setup.bash
ROS_DOMAIN_ID=42 python3 tests/ros2_integration.py
```

The test runs the actual `ros2 launch launch/fleet.launch.py` command to start the controller and three robot processes, waits for all robots to register, submits a mission over the real ROS 2 topic, and checks that it completes. It then submits a second mission, stops robot-2 after it receives an assignment, and verifies the controller detects the missed heartbeats and reassigns the mission to robot-1 for completion on attempt 2. It uses the PID reported by the launcher and checks Linux `/proc` to verify the process identity and parent before stopping only the intended robot.

The additional controller-crash test uses a temporary SQLite database, completes a mission, interrupts a second assigned mission by killing the controller, verifies the committed rows on disk, and relaunches the fleet with the same database. It checks that the completed mission is preserved, the interrupted mission completes on attempt 2, and a recovery event is persisted. Both ROS 2 tests passed in 60.532 seconds in the Jazzy Docker environment. The [recorded integration output](docs/evidence/sqlite-recovery.txt) includes both fault-injection scenarios. The Python persistence and API tests can be run without ROS 2.

**Verified controller crash recovery output** (December 31, 2026):

```text
PASS: persist-completed: COMPLETED, robot=robot-1, attempt=1
PASS: persist-interrupted: ASSIGNED, robot=robot-2, attempt=1
Injected failure: fleet_controller process stopped (pid=36726)
PASS: committed mission state survived controller crash
PASS: persist-completed: COMPLETED, robot=robot-1, attempt=1
PASS: recovered mission completed on attempt 2; recovery event persisted

Ran 2 tests in 60.532s
OK
```

The tests use a separate ROS domain (42 by default) to avoid interference with the standard demo on domain 0. They wait for actual log messages and subscriber discovery with bounded timeouts, capture diagnostic logs on failure, and shut down remaining processes in `finally` blocks. The script is run separately from the regular unit tests because it requires ROS 2.

**Verified original robot-failover integration test output** (ROS 2 Jazzy Docker run, before the controller-crash test was added):

```text
PASS: robot-1: ONLINE
PASS: robot-2: ONLINE
PASS: robot-3: ONLINE
PASS: integration-delivery: ASSIGNED, robot=robot-1, attempt=1
PASS: integration-delivery: COMPLETED, robot=robot-1, attempt=1
PASS: integration-failover: ASSIGNED, robot=robot-2, attempt=1
Injected failure: robot-2 process stopped (pid=70145)
PASS: robot-2: OFFLINE
PASS: integration-failover: ASSIGNED, robot=robot-1, attempt=2
PASS: integration-failover: COMPLETED, robot=robot-1, attempt=2
ok

Ran 1 test in 33.955s
OK
```

The `ros2-integration` CI job runs both tests inside `ros:jazzy-ros-base`, independently of the Python unit-test matrix, on pushes and pull requests targeting `main`. All three jobs passed in the [first hosted integration run](https://github.com/yaminipriyakodeboyina/robotics-fleet-platform/actions/runs/52925932263) before the persistence test was added.

## Project structure

| File | Purpose |
| --- | --- |
| `fleet/core.py` | Fleet state, scheduling, failure detection, and mission lifecycle |
| `fleet/schema.sql` | SQLite robot, mission, and event tables |
| `fleet/storage.py` | Atomic database writes and startup snapshot loading |
| `fleet/simulator.py` | Virtual clock, robot movement, and telemetry |
| `fleet/demo.py` | Reproducible mission failover demonstration |
| `fleet/ros2_controller.py` | ROS 2 adapter for mission submission, telemetry, command publishing, and completion handling |
| `fleet/ros2_robot.py` | ROS 2 robot node with configurable identity and position, motion, heartbeat, and completion reporting |
| `fleet/api.py` | Local HTTP endpoints sharing the controller's thread-safe fleet state |
| `fleet/metrics.py` | Prometheus-compatible operational metrics from a consistent snapshot |
| `fleet/dashboard/` | Browser dashboard, canvas map, and REST API client |
| `launch/fleet.launch.py` | One-command startup of the fleet controller and three independent robot processes |
| `compose.yaml` | ROS 2 fleet, localhost dashboard and API, and project-scoped named database volume |
| `tests/` | Fleet, simulation, HTTP API, storage, and persistence recovery tests |
| `tests/ros2_integration.py` | ROS 2 end-to-end mission completion, robot failover, and controller recovery tests |

## Scope and roadmap

The current implementation supports both a deterministic in-process simulation and a distributed ROS 2 simulation with optional persistent storage. It does not yet connect to physical robots, implement authenticated message transport, guarantee production-grade motion safety, or provide multi-controller high availability.

- [x] Fleet scheduling, heartbeat monitoring, and deterministic failure simulation
- [x] ROS 2 communication using independent fleet controller and robot nodes
- [x] Mission completion and automatic robot failover verified across ROS 2 processes
- [x] One-command ROS 2 fleet launch and clean shutdown verified in Docker
- [x] Automated ROS 2 launch-based mission completion and failover test verified in Docker
- [x] ROS 2 integration job verified in GitHub Actions
- [x] REST API for mission management and fleet health verified with ROS 2 in Docker
- [x] Live fleet visualization, mission dispatch, and visible failover verified in browser with ROS 2
- [x] SQLite persistence and restart recovery implemented and verified with Python tests
- [x] ROS 2 controller crash recovery verified end to end in Docker
- [x] Docker named-volume persistence across container recreation verified with the original completed mission restored through REST
- [x] Operational metrics endpoint implemented and covered by automated tests
- [x] Docker Compose launch, REST mission submission, and operational metrics smoke test verified
