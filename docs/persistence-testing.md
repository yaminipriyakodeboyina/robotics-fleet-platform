# SQLite persistence: testing and interview preparation

**Verified December 31, 2026** · Python/SQLite · ROS 2 Jazzy · Docker

This guide records what we built, how we tested it, what each test proves, and what to discuss in an interview. The test output is preserved separately as evidence; the commands below reproduce the experiments with fresh test data.

## 1. Why we added persistence

Originally, the fleet controller kept robots, missions, and events in Python dictionaries and a list. This was fast and simple, but all controller state disappeared if the process crashed. We added an optional SQLite database to retain mission history, robot telemetry, and recovery information without introducing a separate database server.

```mermaid
flowchart LR
    Dashboard[Dashboard / REST client] --> API[HTTP API]
    Robots[ROS 2 robots] <--> ROS[ROS 2 controller]
    API --> Fleet[Fleet scheduler]
    ROS <--> Fleet
    Fleet <-->|Transaction and recovery| DB[(SQLite fleet.db)]
    DB --- Volume[Docker named volume fleet-data]
```

| Table | Data | Why it matters |
| --- | --- | --- |
| `robots` | Robot ID, x/y, battery, last-seen UTC timestamp | Retain last-known telemetry. Fresh heartbeats determine availability. |
| `missions` | Mission ID, target x/y, status, nullable robot ID, attempt | Recover pending work and prevent duplicate requests or stale completions. |
| `events` | Event ID, kind, UTC timestamp, JSON details | Retain the recovery history for troubleshooting and display the latest 100 events in the dashboard. |

Source files: [schema](../fleet/schema.sql), [SQLite storage](../fleet/storage.py), [fleet controller core](../fleet/core.py), [ROS 2 adapter](../fleet/ros2_controller.py), [REST adapter](../fleet/api.py).

## 2. How the write path works

When a robot sends a heartbeat, a mission is submitted, the scheduler assigns work, or a robot reports completion, `Fleet._mutation()` performs the following:

1. Acquire the shared `RLock` to serialize changes from ROS 2 callbacks and HTTP threads.
2. Copy the previous in-memory state when SQLite is enabled.
3. Apply the requested state transition and collect new events.
4. Call `SQLiteStorage.save()` with changed robot and mission rows and the new events.
5. Commit all related writes together. The database connection context manager commits on success or rolls back on an exception.
6. If the write fails, restore the previous in-memory state and re-raise the error. The HTTP API returns `503` for a failed mission write; a failed scheduling update does not publish new commands.

UPSERT (`INSERT ... ON CONFLICT ... DO UPDATE`) avoids duplicate rows for a robot or mission ID. Events are appended, not overwritten. A matching repeat submission returns the original mission; the same mission ID with different destination coordinates is a conflict.

**Important distinction:** a database transaction makes the database writes atomic. The in-memory backup is what keeps Python state consistent when an unsuccessful database write rolls back. This prototype assumes one authoritative controller, not multiple writers with independently cached fleet state.

## 3. What we verified

| Level | Verification | Result | Evidence |
| --- | --- | --- | --- |
| Python unit/API tests | Storage constraints, UPSERT, atomicity, recovery, stale attempts, bounded event buffer, HTTP idempotency and errors; existing scheduling and simulation | 21 passed | [Python test output](evidence/python-tests.txt) |
| ROS 2 integration | Actual controller crash and robot process failure using independent ROS nodes | 2 passed in 60.532 s | [ROS integration output](evidence/sqlite-recovery.txt) |
| Docker container recreation | Completed mission survives removal and recreation of the container using the same named volume | Passed | [Docker terminal output](evidence/docker-volume-persistence.txt) |

### Test A — Database operations and atomic rollback

Run from the repository root (host or ROS 2 container):

```bash
python3 -m unittest discover -s tests -p test_storage.py -v
```

In [test_storage.py](../tests/test_storage.py):

| Test | How we test | What it proves |
| --- | --- | --- |
| `test_create_and_update` | Insert a robot, assigned mission, and event; update the robot battery and mission to COMPLETED; append another event. | UPSERT updates the original rows and event history keeps both events. |
| `test_reopen_preserves_data` | Create a new `SQLiteStorage` instance using the same database file. | Schema initialization is idempotent and committed rows are readable after reopening. |
| `test_transaction_rolls_back` | Insert a valid robot alongside a mission referencing an unknown robot ID. | Foreign-key checking fails the transaction; the robot, mission, and event tables remain empty. |

### Test B — Recovering controller state and handling database errors

```bash
python3 -m unittest discover -s tests -p test_persistence.py -v
```

In [test_persistence.py](../tests/test_persistence.py):

- **`test_restart_recovery`**: Create a completed mission, an assigned mission, and a queued mission. Instantiate a new `Fleet` with the same database and a reset monotonic clock. Verify that completed work stays completed, interrupted work becomes queued, robot telemetry is retained but the robot starts offline, and a fresh heartbeat allows assignment on attempt 2. Verify that an old attempt-1 completion is rejected, a matching retry does not create a duplicate mission, and a conflicting retry fails.
- **`test_database_failure_rolls_back_memory`**: Inject a real SQLite trigger that aborts assignment updates. Compare both the in-memory snapshot and database snapshot before and after the error. Both must be unchanged. Drop the trigger and retry; the assignment must succeed on attempt 1, proving that the failed transition did not advance the attempt counter.
- **`test_full_history_is_durable_and_recent_events_are_bounded`**: Submit 105 missions. Verify the database contains all 105 events but the latest-event snapshot contains only 100. Reopen the database and verify that the recent history and generated IDs remain correct.

The checkout also includes HTTP tests in [test_api.py](../tests/test_api.py): a mission submitted through REST remains available after recreating the `Fleet` object, its ID remains idempotent, and an injected database error returns `503 Service Unavailable` without accepting a mission.

Run the complete Python suite:

```bash
python3 -m unittest discover -s tests -v
```

Actual result from the local run:

```text
Ran 21 tests in 3.897s
OK
```

Full output: [python-tests.txt](evidence/python-tests.txt).

### Test C — Real ROS 2 controller crash and mission recovery

Run inside the ROS 2 Jazzy container at `/workspace`:

```bash
source /opt/ros/jazzy/setup.bash
ROS_DOMAIN_ID=42 python3 tests/ros2_integration.py
```

The [integration test](../tests/ros2_integration.py) uses the same launch file as the manual demo, starts three robot nodes and the controller, and injects process failures using verified child PIDs. It runs in a separate ROS domain from the manual demo.

**Controller crash experiment:**

1. Start the fleet using a temporary SQLite database.
2. Submit `persist-completed`; wait for robot-1 to complete it on attempt 1.
3. Submit `persist-interrupted`; wait until robot-2 receives the mission on attempt 1.
4. Kill the controller with `SIGKILL` (no graceful shutdown or final save). Verify the previously committed mission rows directly in SQLite.
5. Stop the remaining launch processes, then relaunch with the same database.
6. Verify that the first mission remains COMPLETED and that the interrupted mission is automatically assigned and completed on attempt 2. Check SQLite for a `MISSION_REQUEUED` event with `reason=controller_restart`.

```mermaid
sequenceDiagram
    participant C as Controller
    participant DB as SQLite
    participant R as Robot
    C->>DB: Commit mission ASSIGNED, attempt 1
    C->>R: Send attempt 1 command
    Note over C: Controller killed with SIGKILL
    Note over DB: Committed state remains
    C->>DB: New controller loads persisted missions
    C->>DB: Requeue interrupted mission (attempt 1)
    R->>C: Fresh heartbeat
    C->>DB: Commit assignment attempt 2
    C->>R: Send attempt 2 command
    R->>C: Completion with attempt 2
    C->>DB: Commit mission COMPLETED
```

Actual output (selected lines):

```text
PASS: persist-completed: COMPLETED, robot=robot-1, attempt=1
PASS: persist-interrupted: ASSIGNED, robot=robot-2, attempt=1
Injected failure: fleet_controller process stopped (pid=36726)
PASS: committed mission state survived controller crash
PASS: persist-completed: COMPLETED, robot=robot-1, attempt=1
PASS: recovered mission completed on attempt 2; recovery event persisted
```

The second integration test kills robot-2 while the controller stays running; the heartbeat timeout triggers failover and robot-1 completes the work on attempt 2. Both tests passed in **60.532 seconds**. See [the full ROS 2 test output](evidence/sqlite-recovery.txt).

### Test D — Docker named volume and complete container recreation

**Why a separate test?** A controller process restart does not prove storage survives removal of its Docker container. Files in the container's writable filesystem (such as `/tmp/fleet.db`) disappear when the container is removed. A named volume has an independent lifecycle.

```mermaid
flowchart LR
    A[Original container: mission completed] --> V[(fleet-data volume)]
    A --> X[Container removed]
    V --> B[Recreated container: same completed mission]
```

Run on the Mac host from the repository root in the same terminal. Use a fresh database path so the test does not overwrite existing fleet data:

```bash
docker volume create fleet-data
MISSION_ID="volume-check-$(date +%s)"
DB_PATH="/data/${MISSION_ID}.db"
```

Start the original container:

```bash
docker run -d --rm --name ros2-fleet-volume-test \
  -v "$PWD:/workspace:ro" \
  -v fleet-data:/data \
  -w /workspace \
  -e ROS_DOMAIN_ID=43 \
  -e FLEET_DB_PATH="$DB_PATH" \
  -e FLEET_HTTP_PORT=8000 \
  ros:jazzy-ros-base \
  bash -c 'source /opt/ros/jazzy/setup.bash && exec ros2 launch launch/fleet.launch.py'
```

Wait for the robots to register. Submit and check a mission:

```bash
docker logs --tail 20 ros2-fleet-volume-test
docker exec ros2-fleet-volume-test \
  curl -s -X POST http://127.0.0.1:8000/missions \
  -H 'Content-Type: application/json' \
  -d "{\"mission_id\":\"$MISSION_ID\",\"x\":2.0,\"y\":0.0}"
docker exec ros2-fleet-volume-test \
  curl -s "http://127.0.0.1:8000/missions/$MISSION_ID"
```

Poll until COMPLETED. Stop and confirm the container no longer exists:

```bash
docker stop ros2-fleet-volume-test
docker ps -a --filter name=ros2-fleet-volume-test
docker volume inspect fleet-data
```

Rerun the same `docker run` command with the original `DB_PATH` and wait for startup. Query the same mission **without submitting it again**:

```bash
docker exec ros2-fleet-volume-test \
  curl -s "http://127.0.0.1:8000/missions/$MISSION_ID"
```

In the actual test, the mission was `volume-check-1798707684`. The GET response was identical before removal and after recreation:

```json
{"mission_id": "volume-check-1798707684", "x": 2.0, "y": 0.0, "status": "COMPLETED", "robot_id": "robot-1", "attempt": 1}
```

The empty `docker ps -a` result proved the original container was removed. `docker volume inspect` proved that `fleet-data` remained. The original container ID was `ce9ce0675d15…`, and the new container ID was `6481bbc5274c…`, independently confirming that they were two different container instances. The final REST response proved that the new controller restored the completed mission without rerunning it. The recorded output also includes the initial QUEUED response and telemetry showing robot-1 arriving at (2, 0). See [the recorded terminal output](evidence/docker-volume-persistence.txt).

When finished, stop the test container with `docker stop ros2-fleet-volume-test`. Do not delete the volume if you want to retain the test data.

## 4. Interview questions and answers

| Question | Answer to remember |
| --- | --- |
| Why SQLite? | Embedded file-backed transactions, foreign keys, and no external database dependency make it a good fit for a single-controller prototype. |
| How do commit and rollback work? | The `sqlite3.Connection` context manager commits successful transactions and rolls back on exceptions. Our `closing()` context manager separately closes the connection. |
| Why persist last-seen UTC but use monotonic time for timeouts? | UTC records when a heartbeat actually occurred. Monotonic time is suitable for measuring elapsed duration but must not be treated as a durable wall-clock timestamp. |
| How do robots recover? | Restore last-known telemetry and mark robots offline. Require a new heartbeat before making a scheduling decision. |
| How do missions recover? | Preserve COMPLETED and QUEUED; requeue ASSIGNED missions, keep the old attempt number, then increment on reassignment. |
| How do you prevent duplicate work? | Caller-supplied mission ID provides idempotent submission, and assignment attempt fences stale completion reports. It does not guarantee exactly-once physical execution; real robots need their own command deduplication and reconciliation. |
| Why not save only at shutdown? | A crash can bypass shutdown code. Every successful mutation is written before returning or dispatching new work, so the committed state survives abrupt process termination. |
| How does Docker storage survive recreation? | The named volume is mounted at `/data`. Container removal deletes the container writable layer, not this named volume. A new container opens the same database. |
| What does this not prove? | Not high availability, physical robot safety, storage survivability after disk loss, or behavior under multi-controller concurrent writes. We tested a single controller with simulated robots, one database, and actual process/container failures. |

**Short interview explanation:** I extended a ROS 2 fleet control plane with transactional SQLite persistence for robot telemetry, mission state and events. The scheduler keeps its state in memory for straightforward decision-making and persists each mutation atomically. A controller crash requeues unfinished missions with fenced attempts while requiring fresh robot heartbeats. I verified it at three levels: 21 Python tests, two launch-based ROS 2 integration tests including an abrupt controller crash, and a Docker recreation test where the original completed mission was restored from a named volume without resubmission.

## 5. Production improvements to discuss

- Avoid copying entire registries and synchronously writing each heartbeat at higher scale; measure throughput and latency first, then introduce targeted undo/change tracking or batched telemetry persistence.
- Add schema versioning, migrations, backups, retention policies, disk monitoring, and a database readiness health check.
- Use a durable command reconciliation design and robot-side idempotency before deploying to physical robots; attempt fencing alone cannot guarantee exactly-once physical effects.
- Add leader election/leases and appropriate shared storage if multiple controllers are required; SQLite on one local volume is not a multi-controller HA architecture.
