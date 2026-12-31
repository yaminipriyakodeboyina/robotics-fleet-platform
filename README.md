# Robotics Fleet Platform

[![CI](https://github.com/yaminipriyakodeboyina/robotics-fleet-platform/actions/workflows/ci.yml/badge.svg)](https://github.com/yaminipriyakodeboyina/robotics-fleet-platform/actions/workflows/ci.yml)

A Python prototype of a fault-tolerant, thread-safe robotics fleet control plane with a deterministic, two-dimensional robot simulator. The control plane schedules work across a fleet, monitors robot health, and automatically reassigns incomplete missions when a robot disconnects.

## Features

- Robot registration, health monitoring, and heartbeat expiration
- Mission submission, idempotent retries, and nearest-eligible-robot scheduling
- Battery-aware assignment and automatic mission reassignment after robot failures
- Attempt identifiers to reject stale mission completion reports
- Timestamped events and virtual time for deterministic tests

## Architecture

```mermaid
flowchart LR
    Client[Mission submission] -->|submit| Fleet
    subgraph Fleet[Fleet control plane]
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
    subgraph Sim[Local 2D simulator]
        R1[Robot 1]
        R2[Robot 2]
        R3[Robot 3]
    end
    Sim -->|Heartbeat and completion| Fleet
    Fleet -->|Current mission command| Sim
```

### Engineering decisions

| Challenge | Approach |
| --- | --- |
| Concurrent updates | A shared reentrant lock serializes access to fleet state so robot and mission assignments remain consistent. |
| Duplicate mission requests | A caller-provided mission ID makes matching submissions idempotent; reuse with a different destination is rejected. |
| Robot availability | Scheduling considers connection state, battery level, and existing assignments, then chooses the nearest eligible robot by Euclidean distance. |
| Failure recovery | Missing heartbeats beyond the configured timeout mark a robot offline and requeue its unfinished mission. |
| Stale completions | Each assignment increments an attempt identifier; completions must match the current robot, mission, and attempt. |
| Reproducible testing | An injectable monotonic clock lets tests advance virtual time without sleeping. |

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

## Run tests

```bash
python3 -m unittest discover -s tests -v
```

The CI workflow runs the unit tests and failover demo on pushes and pull requests targeting `main`, using Python 3.12 and 3.14. Python 3.9 is not part of the CI matrix because it is unavailable on the current hosted Ubuntu runner.

## Project structure

| File | Purpose |
| --- | --- |
| `fleet/core.py` | Fleet state, scheduling, failure detection, and mission lifecycle |
| `fleet/simulator.py` | Virtual clock, robot movement, and telemetry |
| `fleet/demo.py` | Reproducible mission failover demonstration |
| `tests/` | Fleet and simulation unit tests |

## Scope and roadmap

The current implementation is an in-memory local simulation; it does not yet connect to physical robots or provide persistent storage.

- [x] Fleet scheduling, heartbeat monitoring, and deterministic failure simulation
- [ ] ROS 2 communication using independent fleet controller and robot nodes
- [ ] REST API for mission management and fleet health
- [ ] Live fleet visualization and persistent storage
