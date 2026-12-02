"""Measure two CARLA reference vehicles crossing the isolated Hongik junction."""

import argparse
from collections import Counter
import json
from itertools import groupby
from math import hypot
from pathlib import Path
from time import sleep

import carla
from agents.navigation.basic_agent import BasicAgent
from agents.navigation.global_route_planner import GlobalRoutePlanner

from _output import write_json


STEP = .05


def waypoint(network, anchor):
    wp = network.get_waypoint_xodr(anchor["road_id"], anchor["lane_id"], anchor["s_m"])
    if wp is None:
        raise ValueError(f"Fixture does not contain the requested waypoint {anchor}.")
    return wp


def read_vehicle(vehicle, network, control):
    pose = vehicle.get_transform()
    forward = pose.get_forward_vector()
    offset = vehicle.bounding_box.location.x + vehicle.bounding_box.extent.x
    front = pose.location + carla.Location(x=offset * forward.x, y=offset * forward.y, z=offset * forward.z)
    position = network.get_waypoint(pose.location, lane_type=carla.LaneType.Driving)
    front_position = network.get_waypoint(front, lane_type=carla.LaneType.Driving)
    signal = vehicle.get_traffic_light()
    return {"xyz_m": [pose.location.x, pose.location.y, pose.location.z],
            "road_lane_s": [position.road_id, position.lane_id, position.s],
            "front_road_lane_s": [front_position.road_id, front_position.lane_id, front_position.s],
            "speed_mps": vehicle.get_velocity().length(), "signal": signal.get_opendrive_id() if signal else None,
            "signal_state": str(vehicle.get_traffic_light_state()), "steering": control.steer,
            "throttle": control.throttle, "brake": control.brake}


def same_lane(position, anchor):
    return position[:2] == [anchor["road_id"], anchor["lane_id"]]


def configure_lights(world, lights, inventory, green_road):
    for identity, source in inventory.items():
        state = carla.TrafficLightState.Green if source["road_id"] == green_road else carla.TrafficLightState.Red
        lights[identity].set_state(state)
    frame = world.tick()
    observations = {}
    for identity, source in inventory.items():
        road, state = source["road_id"], str(lights[identity].get_state())
        if state != ("Green" if road == green_road else "Red"):
            raise RuntimeError(f"Unexpected signal state {state} for {identity} on road {road}.")
        observations.setdefault(str(road), {})[identity] = state
    return {"frame": frame, "green_road": green_road, "observed_signal_states_by_road": observations}


def trace_plan(planner, network, route):
    start, goal = (waypoint(network, route[name]) for name in ("start", "goal"))
    path = planner.trace_route(start.transform.location, goal.transform.location)
    observed = [[road, lane] for (road, lane), _ in groupby((wp.road_id, wp.lane_id) for wp, _ in path)]
    if observed != route["planner_road_lanes"]:
        raise ValueError(f"Native route for {route['role']} changed to {observed}.")
    return start.transform, path


def signal_inventory(world, network, source, inventory):
    samples = []
    previous = 0
    for ticks in (0, 1, 2, 5, 10, 25):
        for _ in range(ticks - previous):
            world.tick()
        previous = ticks
        actors = list(world.get_actors().filter("traffic.traffic_light*"))
        counts = Counter(light.get_opendrive_id() for light in actors)
        samples.append({"ticks_since_connection": ticks, "frame": world.get_snapshot().frame,
                        "actor_count": len(actors), "unique_id_count": len(counts),
                        "observed_id_counts": dict(sorted(counts.items()))})
    landmarks = {mark.id for mark in network.get_all_landmarks() if mark.id in inventory}
    good = set(counts) == set(inventory) and all(value == 1 for value in counts.values())
    lights = {light.get_opendrive_id(): light for light in actors} if good else {}
    associations = []
    junction_actors = world.get_traffic_lights_in_junction(int(source["junction_id"]))
    group_actor_ids = sorted(actor.id for actor in junction_actors)
    for identity, actor in sorted(lights.items()):
        row = inventory[identity]
        observed = sorted({(wp.road_id, wp.lane_id) for wp in actor.get_affected_lane_waypoints() if wp is not None})
        expected = sorted({(row["road_id"], number) for pair in row["lane_validity"]
                           for number in range(min(pair), max(pair) + 1) if number})
        stops = [wp for wp in actor.get_stop_waypoints() if wp is not None]
        associations.append({"actor_id": actor.id, "id": identity, "source_id": row.get("source_id", identity),
                             "expected_road_lanes": expected, "observed_road_lanes": observed,
                             "stop_waypoints": [[wp.road_id, wp.lane_id, wp.s] for wp in stops],
                             "matched": expected == observed})
    checked = good and landmarks == set(inventory) and all(row["matched"] for row in associations)
    checked = checked and group_actor_ids == sorted(actor.id for actor in actors)
    report = {"samples": samples, "expected_signal_ids": sorted(inventory), "native_landmark_ids": sorted(landmarks),
              "junction_actor_ids": group_actor_ids, "associations": associations, "passed": checked}
    return report, lights


def load_source(path, alias_map):
    source = json.loads(path.read_text())
    if alias_map is None:
        return source
    mapping = json.loads(alias_map.read_text())
    if mapping["source_sha256"] != source["fixture_sha256"]:
        raise ValueError("Use the runtime alias report for this fixture's source inventory.")
    source["source_fixture_sha256"] = source["fixture_sha256"]
    source["fixture_sha256"] = mapping["runtime_sha256"]
    aliases = mapping["source_id_to_runtime_id"]
    for row in source["source_signals"]:
        row["source_id"] = row["id"]
        row["id"] = aliases.get(row["source_id"], row["source_id"])
    return source


def run_vehicles(world, network, routes, lights, inventory, crossing_xy, report, output):
    planner = GlobalRoutePlanner(network, 2.)
    library = world.get_blueprint_library()
    vehicles, agents, sensors = {}, {}, []
    ego, crossing = routes["ego"], routes["crossing_actor"]
    approach_road = ego["start"]["road_id"]
    ego_lane = ego["start"]["lane_id"]
    stop_waypoints = [wp for identity, light in lights.items() if inventory[identity]["road_id"] == approach_road
                      for wp in light.get_stop_waypoints() if (wp.road_id, wp.lane_id) == (approach_road, ego_lane)]
    if not stop_waypoints or max(wp.s for wp in stop_waypoints) - min(wp.s for wp in stop_waypoints) > .25:
        raise ValueError("Native signals do not agree on an ego lane stop position.")
    stop_s = min(wp.s for wp in stop_waypoints)
    report.update({"ego_native_stop_s_m": stop_s, "crossing_origin_xy_m": crossing_xy,
                   "contact_events": [], "phases": [], "samples": []})
    contacts = report["contact_events"]
    try:
        for role, route in routes.items():
            start_transform, path = trace_plan(planner, network, route)
            start_transform.location.z += .35
            vehicle = world.spawn_actor(library.find("vehicle.tesla.model3"), start_transform)
            vehicles[role] = vehicle
            agents[role] = BasicAgent(vehicle, target_speed=14., map_inst=network)
            agents[role].set_global_plan(path)
        for _ in range(8):
            world.tick()
        for role, vehicle in vehicles.items():
            sensor = world.spawn_actor(library.find("sensor.other.collision"), carla.Transform(), attach_to=vehicle)
            sensors.append(sensor)
            sensor.listen(lambda event, role=role: contacts.append(
                {"role": role, "frame": event.frame, "other_id": event.other_actor.id,
                 "other_type": event.other_actor.type_id, "impulse_ns": event.normal_impulse.length()}))
        report["phases"].append(configure_lights(world, lights, inventory, crossing["start"]["road_id"]))
        start_time = world.get_snapshot().timestamp.elapsed_seconds
        tick_ego_green = first_red_stop = crossing_exit = ego_exit = red_violation = None
        ego_moved = False
        stationary_frames = 0
        minimum_center_separation = float("inf")
        for tick in range(560):
            control = {role: agent.run_step() for role, agent in agents.items()}
            for role, vehicle in vehicles.items():
                vehicle.apply_control(control[role])
            frame = world.tick()
            observations = {role: read_vehicle(vehicle, network, control[role]) for role, vehicle in vehicles.items()}
            primary, other = observations["ego"], observations["crossing_actor"]
            separation = hypot(primary["xyz_m"][0] - other["xyz_m"][0], primary["xyz_m"][1] - other["xyz_m"][1])
            minimum_center_separation = min(minimum_center_separation, separation)
            elapsed = world.get_snapshot().timestamp.elapsed_seconds - start_time
            row = {"frame": frame, "sim_time_s": elapsed,
                   "both_vehicle_center_distance_xy_m": separation, **observations}
            ego_moved = ego_moved or primary["speed_mps"] >= .5
            before_stop = same_lane(primary["front_road_lane_s"], ego["start"]) and primary["front_road_lane_s"][2] < stop_s
            waiting = ego_moved and before_stop and primary["speed_mps"] < .15
            stationary_frames = stationary_frames + 1 if waiting else 0
            if tick_ego_green is None and stationary_frames == 20:
                first_red_stop = row
            if tick_ego_green is None and not before_stop and red_violation is None:
                red_violation = row
            if (crossing_exit is None and same_lane(other["road_lane_s"], crossing["goal"])
                    and other["road_lane_s"][2] >= 2.):
                crossing_exit = row
            if tick % 5 == 0 or row is first_red_stop or row is crossing_exit:
                report["samples"].append(row)
            if tick_ego_green is None and crossing_exit is not None and first_red_stop is not None and red_violation is None:
                tick_ego_green = tick
                report["phases"].append(configure_lights(world, lights, inventory, approach_road))
                write_json(output, report)
            if tick_ego_green is not None and same_lane(primary["road_lane_s"], ego["goal"]) and primary["road_lane_s"][2] >= 2.:
                ego_exit = row
                break
            if any(event["other_type"].startswith("vehicle.") for event in contacts) or red_violation:
                break
        sleep(.15)
        report.update({"ego_one_second_red_stop": first_red_stop, "crossing_actor_exit": crossing_exit,
                       "ego_exit": ego_exit, "ego_red_stop_line_violation": red_violation,
                       "minimum_vehicle_center_distance_xy_m": minimum_center_separation, "last_sample": row})
        report["passed"] = (first_red_stop is not None and crossing_exit is not None and ego_exit is not None
                            and red_violation is None and not contacts)
        write_json(output, report)
    finally:
        for sensor in sensors:
            sensor.stop()
            sensor.destroy()
        for vehicle in vehicles.values():
            vehicle.destroy()
        world.tick()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--anchors", type=Path, required=True)
    parser.add_argument("--source-inventory", type=Path, required=True)
    parser.add_argument("--runtime-aliases", type=Path, help="Alias report if the source inventory is unmodified.")
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--inventory-only", action="store_true")
    args = parser.parse_args()
    anchors = json.loads(args.anchors.read_text())
    source = load_source(args.source_inventory, args.runtime_aliases)
    if anchors["fixture_sha256"] != source.get("source_fixture_sha256", source["fixture_sha256"]):
        raise ValueError("The approach anchors must come from the same fixture as the signal inventory.")
    inventory = {row["id"]: row for row in source["source_signals"]}
    args.cache.mkdir(parents=True, exist_ok=True)
    client = carla.Client("127.0.0.1", args.port)
    client.set_timeout(10.)
    if not client.set_files_base_folder(str(args.cache.resolve())):
        raise ValueError("CARLA rejected the workspace cache.")
    world = client.get_world()
    network = world.get_map()
    settings = world.get_settings()
    if (not network.name.endswith("/OpenDriveMap") or not settings.synchronous_mode
            or abs((settings.fixed_delta_seconds or 0.) - STEP) > .0001):
        raise ValueError("Generate the isolated synchronous Hongik junction fixture first.")
    inventory_report, lights = signal_inventory(world, network, source, inventory)
    routes = {row["role"]: row for row in anchors["anchor_routes"]}
    report = {"scope": "Two CARLA BasicAgent reference cars, native approach signals, isolated procedural junction.",
              "fixture_sha256": source["fixture_sha256"],
              "native_actor_count": inventory_report["samples"][-1]["actor_count"],
              "native_signal_inventory": inventory_report, "routes": routes}
    write_json(args.report, report)
    if not inventory_report["passed"]:
        raise ValueError("Native signal IDs, group membership, or source lane associations failed validation.")
    if args.inventory_only:
        return
    original = {identity: light.get_state() for identity, light in lights.items()}
    first_light = next(iter(lights.values()))
    frozen = first_light.is_frozen()
    first_light.freeze(True)
    try:
        run_vehicles(world, network, routes, lights, inventory, anchors["crossing_center_xy_carla_m"], report, args.report)
    finally:
        for identity, state in original.items():
            lights[identity].set_state(state)
        first_light.freeze(frozen)
        world.tick()
    if not report["passed"]:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
