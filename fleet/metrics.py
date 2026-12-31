"""Prometheus text exposition from a consistent fleet snapshot."""


def _label(value):
    """Escape label values according to the Prometheus text format."""
    return str(value).replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


def render_metrics(snapshot):
    """Expose current fleet state as gauges; no unbounded mission ID labels."""
    robots = snapshot["robots"]
    missions = snapshot["missions"]
    lines = [
        "# HELP fleet_robots Number of known robots by connection state.",
        "# TYPE fleet_robots gauge",
        f'fleet_robots{{state="online"}} {sum(r["connected"] for r in robots)}',
        f'fleet_robots{{state="offline"}} {sum(not r["connected"] for r in robots)}',
        "# HELP fleet_missions Number of missions by lifecycle status.",
        "# TYPE fleet_missions gauge",
    ]
    for status in ("QUEUED", "ASSIGNED", "COMPLETED"):
        count = sum(m["status"] == status for m in missions)
        lines.append(f'fleet_missions{{status="{status.lower()}"}} {count}')

    lines += [
        "# HELP fleet_missions_reassigned Number of missions assigned more than once.",
        "# TYPE fleet_missions_reassigned gauge",
        f'fleet_missions_reassigned {sum(m["attempt"] > 1 for m in missions)}',
        "# HELP fleet_robot_battery_percent Last reported robot battery percentage.",
        "# TYPE fleet_robot_battery_percent gauge",
    ]
    for robot in sorted(robots, key=lambda r: r["robot_id"]):
        lines.append(f'fleet_robot_battery_percent{{robot_id="{_label(robot["robot_id"])}"}} {robot["battery"]}')

    lines += [
        "# HELP fleet_robot_heartbeat_age_seconds Seconds since the last heartbeat in this controller lifetime.",
        "# TYPE fleet_robot_heartbeat_age_seconds gauge",
    ]
    for robot in sorted(robots, key=lambda r: r["robot_id"]):
        age = robot["heartbeat_age"]
        # A recovered offline robot has not yet had a heartbeat in this process.
        if age is not None:
            lines.append(f'fleet_robot_heartbeat_age_seconds{{robot_id="{_label(robot["robot_id"])}"}} {age}')
    return "\n".join(lines) + "\n"
