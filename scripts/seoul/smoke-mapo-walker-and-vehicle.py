"""Measure a native walker and a reference vehicle using one mapped Hongik crosswalk."""

import argparse
from hashlib import sha256
import json
from math import hypot
import os
from pathlib import Path
from runpy import run_path
from time import sleep

import carla
from agents.navigation.basic_agent import BasicAgent
from agents.navigation.global_route_planner import GlobalRoutePlanner
from shapely import polygons, union_all
from shapely.geometry import MultiPoint, Point

from _output import write_json
from _tile_mesh import read_glb


JUNCTION = run_path(str(Path(__file__).with_name("smoke-mapo-junction.py")))
NAVIGATION = run_path(str(Path(__file__).with_name("smoke-mapo-pedestrian.py")))
CONFLICT_RADIUS_M = 2.
PEDESTRIAN_CLEARANCE_M = 5.


def footprint(actor, transform):
    vertices = actor.bounding_box.get_world_vertices(transform)
    return MultiPoint([(p.x, p.y) for p in vertices]).convex_hull


def observed_path(actor, conflict, painted):
    transform = actor.get_transform()
    pos = transform.location
    shape = footprint(actor, transform)
    return {"xyz_m": [pos.x, pos.y, pos.z], "conflict_distance_m": hypot(pos.x-conflict.x, pos.y-conflict.y),
            "conflict_footprint_distance_m": shape.distance(conflict),
            "painted_crosswalk_overlap_m2": shape.intersection(painted).area}, shape


def phase(world, vehicle, walker, controller, network, agent, lights, inventory, expected, stop_s, paint, report,
          path, hold_at_curb):
    approach = expected["vehicle_approach"]
    goal = expected["vehicle_goal"]
    conflict = Point(expected["conflict_xy"])
    destination = expected["walker_goal"]
    report["phases"] = [JUNCTION["configure_lights"](world, lights, inventory, None)]
    initial_time = world.get_snapshot().timestamp.elapsed_seconds
    stopped_frames = 0
    started_moving = False
    samples = report["samples"] = []
    red_stop = green = walker_done = vehicle_exit = None
    held_position = None
    max_curb_drift = 0.
    previous_walker_conflict = previous_vehicle_conflict = False
    occupancy = {"walker": [], "vehicle": []}
    invalid_overlap_frames = 0
    minimum_clearance = float("inf")
    marked_frames = {"walker": 0, "vehicle": 0}
    red_violation = None
    full_vehicle_zone_exit = False
    occupancy_distance_key = "conflict_footprint_distance_m" if hold_at_curb else "conflict_distance_m"

    for tick in range(1050):
        control = agent.run_step()
        vehicle.apply_control(control)
        frame = world.tick()
        elapsed = world.get_snapshot().timestamp.elapsed_seconds-initial_time
        primary, car_box = observed_path(vehicle, conflict, paint)
        foot, foot_box = observed_path(walker, conflict, paint)
        clearance = car_box.distance(foot_box)
        minimum_clearance = min(minimum_clearance, clearance)
        dynamic = JUNCTION["read_vehicle"](vehicle, network, control)
        road, lane, station = dynamic["front_road_lane_s"]
        foot["goal_error_m"] = hypot(foot["xyz_m"][0]-destination[0], foot["xyz_m"][1]-destination[1])
        row = {"frame": frame, "sim_time_s": elapsed, "footprint_clearance_m": clearance,
               "vehicle": {**primary, **dynamic}, "walker": foot}
        started_moving |= dynamic["speed_mps"] >= .5
        before_stop = [road, lane] == approach and station < stop_s
        waiting = started_moving and before_stop and dynamic["speed_mps"] < .15
        stopped_frames = stopped_frames + 1 if waiting else 0
        if green is None and not before_stop:
            red_violation = row
        if red_stop is None and stopped_frames >= 20:
            red_stop = row
        if walker_done is None and foot["goal_error_m"] < 1. and foot["conflict_distance_m"] > PEDESTRIAN_CLEARANCE_M:
            walker_done = row
            if hold_at_curb:
                controller.stop()
                held_position = foot["xyz_m"]
                report["curb_hold"] = {"frame": frame, "sim_time_s": elapsed, "xyz_m": held_position}
        if held_position is not None:
            max_curb_drift = max(max_curb_drift, hypot(foot["xyz_m"][0] - held_position[0],
                                                       foot["xyz_m"][1] - held_position[1]))
        walker_conflict = foot[occupancy_distance_key] < CONFLICT_RADIUS_M
        vehicle_conflict = primary[occupancy_distance_key] < CONFLICT_RADIUS_M
        if walker_conflict != previous_walker_conflict:
            occupancy["walker"].append({"inside": walker_conflict, "frame": frame, "sim_time_s": elapsed})
        if vehicle_conflict != previous_vehicle_conflict:
            occupancy["vehicle"].append({"inside": vehicle_conflict, "frame": frame, "sim_time_s": elapsed})
            full_vehicle_zone_exit = not vehicle_conflict
        previous_walker_conflict, previous_vehicle_conflict = walker_conflict, vehicle_conflict
        invalid_overlap_frames += walker_conflict and vehicle_conflict
        marked_frames["walker"] += foot["painted_crosswalk_overlap_m2"] > .01
        marked_frames["vehicle"] += primary["painted_crosswalk_overlap_m2"] > .01

        if tick % 5 == 0 or row is red_stop or row is walker_done or red_violation is not None:
            samples.append(row)
        if red_violation or clearance <= .03:
            break
        if green is None and red_stop is not None and walker_done is not None and not walker_conflict:
            green = JUNCTION["configure_lights"](world, lights, inventory, approach[0])
            report["phases"].append(green)
            write_json(path, report)
        if (vehicle_exit is None and green is not None and dynamic["road_lane_s"][:2] == goal
                and dynamic["road_lane_s"][2] >= 2.):
            vehicle_exit = row
        if vehicle_exit is not None and (not hold_at_curb or full_vehicle_zone_exit):
            break

    sleep(.15)
    report.update({"red_stop": red_stop, "red_stop_violation": red_violation, "walker_clear": walker_done,
                   "reference_vehicle_exit": vehicle_exit, "last_sample": row,
                   "minimum_actor_footprint_clearance_m": minimum_clearance, "conflict_occupancy": occupancy,
                   "simultaneous_conflict_frames": invalid_overlap_frames, "marked_crosswalk_frames": marked_frames,
                   "full_vehicle_zone_exit": full_vehicle_zone_exit,
                   "maximum_pedestrian_xy_drift_after_curb_hold_m": max_curb_drift if hold_at_curb else None})
    report["passed"] = (red_stop is not None and walker_done is not None and vehicle_exit is not None
                        and not red_violation and all(value > 0 for value in marked_frames.values())
                        and all(entries for entries in occupancy.values()) and invalid_overlap_frames == 0
                        and minimum_clearance > .03 and not report["contact_events"])
    if hold_at_curb:
        report["passed"] = report["passed"] and full_vehicle_zone_exit and held_position is not None and max_curb_drift < .10
    write_json(path, report)


def run(client, args, navigation_payload, report):
    world = client.get_world()
    network = world.get_map()
    settings = world.get_settings()
    if (not network.name.endswith("/OpenDriveMap") or not settings.no_rendering_mode or not settings.synchronous_mode
            or abs((settings.fixed_delta_seconds or 0.) - JUNCTION["STEP"]) > .0001):
        raise ValueError("Generate the isolated synchronous Hongik fixture in a separate process first.")
    opendrive_file = NAVIGATION["NAVIGATION_FILE"]
    if opendrive_file not in client.get_required_files("Nav", False):
        raise ValueError("The isolated world must serve the Hongik pedestrian navigation sidecar.")
    source = JUNCTION["load_source"](args.source_inventory, args.runtime_aliases)
    inventory = {row["id"]: row for row in source["source_signals"]}
    if sha256(args.opendrive.read_bytes()).hexdigest() != source["fixture_sha256"]:
        raise ValueError("Load the same runtime OpenDRIVE as the planned source inventory.")
    anchors = json.loads(args.anchors.read_text())
    if anchors["fixture_sha256"] != source.get("source_fixture_sha256", source["fixture_sha256"]):
        raise ValueError("The reference vehicle anchors must match the source inventory.")

    with NAVIGATION["navigation_cache"](args.cache, navigation_payload) as (cached, handle):
        os.ftruncate(handle, 0)
        client.request_file(opendrive_file)
        if cached.read_bytes() != navigation_payload:
            raise ValueError("The loaded navigation sidecar differs from the baked reference file.")
        report["nav_sha256"] = sha256(navigation_payload).hexdigest()
        world.set_pedestrians_seed(19340)
        world.set_pedestrians_cross_factor(1.)
        signal_report, lights = JUNCTION["signal_inventory"](world, network, source, inventory)
        report["native_signal_inventory"] = signal_report
        write_json(args.report, report)
        if not signal_report["passed"]:
            raise ValueError("The Hongik signal inventory differs from the expected runtime IDs and lanes.")
        occupied = world.get_actors()
        if any(occupied.filter(pattern) for pattern in ("vehicle.*", "walker.*", "controller.ai.walker")):
            raise ValueError("Begin the joint trial after the prior actors have been removed.")
        smoke(world, network, args, lights, inventory, anchors, report)


def smoke(world, network, args, lights, inventory, anchors, report):
    plan = json.loads(args.crosswalk_route.read_text())
    ego, = [row for row in anchors["anchor_routes"] if row["role"] == "ego"]
    path = plan["crosswalk_route"]
    conflict = plan["geometric_vehicle_pedestrian_witness"]["native_vehicle_lane_checks"]["ego"]["closest_position_carla_xy_m"]
    vertices, faces = read_glb(args.mapped_tile)["Crosswalk"]
    paint = union_all(polygons(vertices[faces][:, :, [0, 2]]))
    start, vehicle_plan = JUNCTION["trace_plan"](GlobalRoutePlanner(network, 2.), network, ego)
    start.location.z += .35
    expected = {"vehicle_approach": [ego["start"]["road_id"], ego["start"]["lane_id"]],
                "vehicle_goal": [ego["goal"]["road_id"], ego["goal"]["lane_id"]], "conflict_xy": conflict,
                "walker_goal": path["finish_carla_m"], "walker_start": path["start_carla_m"]}
    stop_rows = [entry for signal in report["native_signal_inventory"]["associations"]
                 for entry in signal["stop_waypoints"] if entry[:2] == expected["vehicle_approach"]]
    if not stop_rows or max(row[2] for row in stop_rows) - min(row[2] for row in stop_rows) > .25:
        raise ValueError("The ego approach lacks one consistent native stop point.")
    stop_s = min(row[2] for row in stop_rows)
    report.update({"expected": expected, "vehicle_stop_s_m": stop_s, "contact_events": []})
    contacts = report["contact_events"]
    library = world.get_blueprint_library()
    simulator_id = {identity: actor.get_state() for identity, actor in lights.items()}
    light = next(iter(lights.values()))
    frozen_before = light.is_frozen()
    assets, sensors = [], []
    controller = None
    started = False
    try:
        light.freeze(True)
        vehicle = world.spawn_actor(library.find("vehicle.tesla.model3"), start)
        assets.append(vehicle)
        pedestrian = sorted(library.filter("walker.pedestrian.*"), key=lambda item: item.id)[0]
        if pedestrian.has_attribute("is_invincible"):
            pedestrian.set_attribute("is_invincible", "false")
        x, y, z = path["start_carla_m"]
        walker = world.spawn_actor(pedestrian, carla.Transform(carla.Location(x, y, z + .2)))
        assets.append(walker)
        for role, actor in (("vehicle", vehicle), ("walker", walker)):
            sensor = world.spawn_actor(library.find("sensor.other.collision"), carla.Transform(), attach_to=actor)
            sensors.append(sensor)
            sensor.listen(lambda event, role=role: contacts.append(
                {"role": role, "other_actor": event.other_actor.type_id, "frame": event.frame,
                 "other_id": event.other_actor.id, "normal_impulse_ns": event.normal_impulse.length()}))
        controller = world.spawn_actor(library.find("controller.ai.walker"), carla.Transform(), attach_to=walker)
        for _ in range(8):
            world.tick()
        controller.start()
        started = True
        controller.set_max_speed(1.35)
        controller.go_to_location(carla.Location(*path["finish_carla_m"]))
        agent = BasicAgent(vehicle, target_speed=14., map_inst=network)
        agent.set_global_plan(vehicle_plan)
        phase(world, vehicle, walker, controller, network, agent, lights, inventory, expected, stop_s, paint, report,
              args.report, args.hold_at_curb)
    finally:
        if controller is not None:
            if started and "curb_hold" not in report:
                controller.stop()
            controller.destroy()
        for sensor in sensors:
            sensor.stop()
            sensor.destroy()
        for asset in assets:
            asset.destroy()
        for identity, light_state in simulator_id.items():
            lights[identity].set_state(light_state)
        light.freeze(frozen_before)
        world.tick()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, required=True)
    for name in ("cache", "opendrive", "nav", "crosswalk-route", "mapped-tile", "anchors", "source-inventory", "report"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--runtime-aliases", type=Path)
    parser.add_argument("--hold-at-curb", action="store_true",
                        help="Stop the walker after measured curb arrival and require complete reference vehicle zone exit.")
    args = parser.parse_args()
    args.cache.mkdir(parents=True, exist_ok=True)
    client = carla.Client("127.0.0.1", args.port)
    client.set_timeout(20.)
    if not client.set_files_base_folder(str(args.cache.resolve())):
        raise ValueError("CARLA rejected the workspace cache.")
    report = {"scope": "Native walker and CARLA BasicAgent vehicle with an explicit pedestrian-first phase gate.",
              "map_sha256": sha256(args.opendrive.read_bytes()).hexdigest(),
              "mapped_tile_sha256": sha256(args.mapped_tile.read_bytes()).hexdigest(),
              "conflict_radius_m": CONFLICT_RADIUS_M, "required_pedestrian_clearance_m": PEDESTRIAN_CLEARANCE_M,
              "hold_at_curb": args.hold_at_curb, "native_ai_walker_collisions_enabled": False,
              "conflict_membership": "actor footprint" if args.hold_at_curb else "actor center"}
    run(client, args, args.nav.read_bytes(), report)
    if not report["passed"]:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
