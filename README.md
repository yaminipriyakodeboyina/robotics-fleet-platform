# Robotics Fleet Platform

A Python prototype of a thread-safe fleet control plane with a deterministic, two-dimensional robot simulator.

## Features

- Robot registration, health monitoring, and heartbeat expiration
- Mission submission, idempotent retries, and nearest-eligible-robot scheduling
- Battery-aware assignment and automatic mission reassignment after robot failures
- Attempt identifiers to reject stale mission completion reports
- Timestamped events and virtual time for deterministic tests

## Run locally

Requires Python 3.9 or later; no third-party packages are needed.

```bash
python3 -m fleet.demo
```

The demo simulates three robots, submits two missions, disconnects one robot, and verifies that both missions complete after failover.

## Run tests

```bash
python3 -m unittest discover -s tests -v
```

## Project structure

| File | Purpose |
| --- | --- |
| `fleet/core.py` | Fleet state, scheduling, failure detection, and mission lifecycle |
| `fleet/simulator.py` | Virtual clock, robot movement, and telemetry |
| `fleet/demo.py` | Reproducible mission failover demonstration |
| `tests/` | Fleet and simulation unit tests |

The current implementation is an in-memory local simulation. ROS 2 communication, a REST API, and persistent storage are potential next steps.
