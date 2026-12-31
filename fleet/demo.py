"""Deterministic demonstration of mission failover."""
import json

from fleet.simulator import LocalSimulation


def main():
    sim = LocalSimulation()
    fleet = sim.fleet
    fleet.submit(4, 0, "delivery-001")
    fleet.submit(0, 8, "inspection-001")
    sim.step(1)
    sim.robots["robot-1"].online = False
    print("Injected failure: robot-1 stopped sending heartbeats.\n")
    for _ in range(20):
        sim.step(1)
    for event in fleet.snapshot()["events"]:
        print(json.dumps(event))
    missions = fleet.snapshot()["missions"]
    assert all(m["status"] == "COMPLETED" for m in missions)
    assert missions[0]["attempt"] == 2
    print("\nPASS: both missions completed; the disconnected robot's mission was reassigned.")


if __name__ == "__main__":
    main()
