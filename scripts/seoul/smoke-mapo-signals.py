"""Audit live traffic-light IDs, lane associations and commanded states on an isolated map."""

import argparse
import json
from pathlib import Path

import carla

from _output import write_json


def inventory(world):
    actors = world.get_actors().filter("traffic.traffic_light*")
    rows = []
    for actor in actors:
        location = actor.get_location()
        rows.append({"actor_id": actor.id, "type": actor.type_id, "opendrive_id": actor.get_opendrive_id(),
                     "state": str(actor.get_state()), "location_m": [location.x, location.y, location.z]})
    return {"world_frame": world.get_snapshot().frame, "actors": sorted(rows, key=lambda row: row["actor_id"])}, actors


def waypoints(values):
    return [{"road_id": point.road_id, "lane_id": point.lane_id, "s_m": point.s} for point in values if point is not None]


def association(actor, source):
    affected = waypoints(actor.get_affected_lane_waypoints())
    stops = waypoints(actor.get_stop_waypoints())
    expected_lanes = {lane for first, last in source["lane_validity"]
                      for lane in range(min(first, last), max(first, last) + 1) if lane != 0}
    native_lanes = {(point["road_id"], point["lane_id"]) for point in affected}
    return {"affected_waypoints": affected, "stop_waypoints": stops,
            "source_association_matches": bool(expected_lanes) and
            native_lanes == {(source["road_id"], lane) for lane in expected_lanes}}


def commanded_states(world, actors):
    original = [(actor, actor.get_state()) for actor in actors]
    frozen = actors[0].is_frozen()
    steps = []
    # CARLA 0.9.15 exposes a world-wide freeze here. This probe owns the isolated world.
    actors[0].freeze(True)
    try:
        for state in (carla.TrafficLightState.Red, carla.TrafficLightState.Green):
            for actor in actors:
                actor.set_state(state)
            frame = world.tick()
            steps.append({"world_frame": frame, "requested": str(state), "observed": sorted(
                ({"actor_id": actor.id, "opendrive_id": actor.get_opendrive_id(), "state": str(actor.get_state())}
                 for actor in actors), key=lambda row: row["actor_id"])})
    finally:
        for actor, state in original:
            actor.set_state(state)
        actors[0].freeze(frozen)
        world.tick()
    return steps


def scan(client, reference, path):
    world = client.get_world()
    if not world.get_map().name.endswith("/OpenDriveMap") or not world.get_settings().synchronous_mode:
        raise ValueError("Generate a synchronous standalone OpenDriveMap in a separate process first.")
    expected = {signal["id"]: signal for signal in reference["source_signals"]}
    report = {"scope": "Native OpenDRIVE signal actors and their commanded state in an isolated world.",
              "fixture_sha256": reference["fixture_sha256"], "expected": reference["source_signals"],
              "inventory": [], "associations": [], "forced_states": []}
    frame = 0
    for tick in (0, 1, 2, 5, 10):
        for _ in range(frame, tick):
            world.tick()
        frame = tick
        snapshot, actors = inventory(world)
        report["inventory"].append({"ticks_since_attach": tick, **snapshot})
    write_json(path, report)

    matched = []
    for actor in actors:
        signal_id = actor.get_opendrive_id()
        if signal_id in expected:
            matched.append(actor)
            report["associations"].append({"opendrive_id": signal_id, "actor_id": actor.id,
                                           **association(actor, expected[signal_id])})
    write_json(path, report)

    if matched:
        report["forced_states"] = commanded_states(world, matched)
    report["inventory_matches"] = sorted(row["opendrive_id"] for row in report["associations"]) == sorted(expected)
    report["associations_match"] = report["inventory_matches"] and all(
        row["source_association_matches"] for row in report["associations"])
    report["forced_states_match"] = bool(report["forced_states"]) and all(
        observed["state"] == row["requested"] for row in report["forced_states"] for observed in row["observed"])
    write_json(path, report)
    return report["associations_match"] and report["forced_states_match"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--inventory", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    args.cache.mkdir(parents=True, exist_ok=True)
    client = carla.Client("127.0.0.1", args.port)
    client.set_timeout(10.)
    if not client.set_files_base_folder(str(args.cache.resolve())):
        raise ValueError("CARLA rejected the workspace cache.")
    if not scan(client, json.loads(args.inventory.read_text()), args.report):
        raise SystemExit(2)


if __name__ == "__main__":
    main()
