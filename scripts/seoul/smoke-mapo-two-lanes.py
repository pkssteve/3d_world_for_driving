"""Verify both adjacent public through lanes, from shared red to independent lane exit."""

import argparse
from collections import Counter
import json
from math import isfinite
from pathlib import Path
from time import sleep

import carla
from agents.navigation.basic_agent import BasicAgent
from shapely.geometry import Point

from _mapo_route_occupancy import PlannedLaneOccupancy, ground_footprint
from _mapo_runtime import linked_lane_plan, read_vehicle, signal_inventory
from _output import write_json


STEP = .05


def phase(world, light, color, report, report_path):
    light.set_state(getattr(carla.TrafficLightState, color))
    readings = []
    for _ in range(5):
        frame = world.tick()
        observed = str(light.get_state())
        readings.append({"frame": frame, "state": observed})
        if observed == color:
            break
    report["state_changes"].append({"requested_state": color, "readings": readings, "verified": observed == color})
    if observed != color:
        write_json(report_path, report)
        raise ValueError(f"Native group did not settle to {color} after five synchronous frames.")


def drive(world, network, light, source, report, output, lookahead):
    library = world.get_blueprint_library()
    vehicles, agents, sensors, trackers = {}, {}, {}, {}
    contacts, red_crossings = [], []
    stops, holds, exits = {}, {}, {}
    stationary = Counter()
    has_moved = set()
    routes = {row["model_lane"]: row["reference_route"] for row in source["public_native_lane_check"]}
    red_line_positions = {wp.lane_id: wp for wp in light.get_stop_waypoints()
                          if wp is not None and wp.road_id == source["road_ids"][0]}
    if set(red_line_positions) != set(routes) or len(routes) != 2:
        raise ValueError("The shared source lamp must expose one stop waypoint per verified route lane.")
    report.update({"state_changes": [], "samples": [], "contact_events": contacts,
                   "reference_lookahead_floor_override_m": lookahead,
                   "red_line_violations": red_crossings, "red_holds": holds, "route_finishes": exits})
    phase(world, light, "Red", report, output)
    try:
        for lane, route in routes.items():
            transform, plan, _ = linked_lane_plan(network, route)
            transform.location.z += .35
            vehicle = world.spawn_actor(library.find("vehicle.tesla.model3"), transform)
            vehicles[lane] = vehicle
            options = {} if lookahead is None else {"base_min_distance": lookahead}
            agent = BasicAgent(vehicle, target_speed=12., map_inst=network, opt_dict=options)
            agent.set_global_plan(plan)
            agents[lane] = agent
            trackers[lane] = PlannedLaneOccupancy(network, route["planner_road_lanes"])
            stop = red_line_positions[lane].transform.location
            stops[lane] = trackers[lane].centerline.project(Point(stop.x, stop.y))
        for _ in range(10):
            world.tick()
        for lane, vehicle in vehicles.items():
            sensor = world.spawn_actor(library.find("sensor.other.collision"), carla.Transform(), attach_to=vehicle)
            sensors[lane] = sensor
            sensor.listen(lambda event, lane=lane: contacts.append({"lane": lane, "frame": event.frame,
                "other_id": event.other_actor.id, "type": event.other_actor.type_id, "impulse_ns": event.normal_impulse.length()}))
        initial_time = world.get_snapshot().timestamp.elapsed_seconds
        green = False
        clearance = float("inf")
        for tick in range(650):
            controls = {lane: agent.run_step() for lane, agent in agents.items()}
            for lane, control in controls.items():
                vehicles[lane].apply_control(control)
            frame = world.tick()
            time_s = world.get_snapshot().timestamp.elapsed_seconds - initial_time
            bodies = [ground_footprint(vehicle.get_transform(), vehicle.bounding_box) for vehicle in vehicles.values()]
            gap = bodies[0].distance(bodies[1])
            clearance = min(clearance, gap)
            sample = {"frame": frame, "sim_time_s": time_s, "body_clearance_m": gap, "vehicles": {}}
            for lane, vehicle in vehicles.items():
                route, tracker = routes[lane], trackers[lane]
                row = read_vehicle(vehicle, network, controls[lane])
                row.update(tracker.measure(vehicle.get_transform(), vehicle.bounding_box, row["road_lane_s"][:2]))
                distance = stops[lane] - tracker.centerline.project(Point(*row["front_xyz_m"][:2]))
                row["signed_bumper_distance_to_stop_line_m"] = distance
                sample["vehicles"][lane] = row
                if row["speed_mps"] > .5:
                    has_moved.add(lane)
                hazard = agents[lane]._last_traffic_light
                if not green and distance < 0.:
                    red_crossings.append({"lane": lane, "frame": frame, "vehicle": row})
                waiting = (not green and lane in has_moved and 0. < distance < 14. and row["speed_mps"] < .15
                           and hazard is not None and hazard.id == light.id)
                stationary[lane] = stationary[lane] + 1 if waiting else 0
                if stationary[lane] == 20:
                    holds[lane] = {"frame": frame, "sim_time_s": time_s, "vehicle": row}
                road, current_lane, s = row["road_lane_s"]
                goal = route["goal"]
                if green and lane not in exits and [road, current_lane] == [goal["road_id"], lane] and s >= goal["s_m"] - 2.:
                    exits[lane] = {"frame": frame, "sim_time_s": time_s, "vehicle": row}
            if tick % 5 == 0 or red_crossings:
                report["samples"].append(sample)
            if not green and len(holds) == len(routes) and not red_crossings:
                phase(world, light, "Green", report, output)
                green = True
            if red_crossings or len(exits) == len(routes):
                break
        sleep(.10)
        footprints = {lane: tracked.summary() for lane, tracked in trackers.items()}
        report.update({"lane_footprints": footprints, "minimum_oriented_body_clearance_m": clearance,
                       "passed": len(holds) == len(exits) == 2 and clearance >= .20 and not contacts and not red_crossings
                       and all(row["recorded_body_outside_ticks"] == 0 for row in footprints.values())})
        write_json(output, report)
    finally:
        for sensor in sensors.values():
            sensor.stop()
            sensor.destroy()
        for vehicle in vehicles.values():
            vehicle.destroy()
        world.tick()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--source-inventory", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--reference-lookahead-floor-m", type=float)
    args = parser.parse_args()
    if args.reference_lookahead_floor_m is not None and (not isfinite(args.reference_lookahead_floor_m)
            or args.reference_lookahead_floor_m <= 0.):
        parser.error("Choose a positive reference planner lookahead distance.")
    source = json.loads(args.source_inventory.read_text())
    source_by_id = {row["id"]: row for row in source["source_signals"]}
    client = carla.Client("127.0.0.1", args.port)
    client.set_timeout(10.)
    if not client.set_files_base_folder(str(args.cache.resolve())):
        raise ValueError("CARLA rejected the workspace cache.")
    world = client.get_world()
    network, settings = world.get_map(), world.get_settings()
    if (not network.name.endswith("/OpenDriveMap") or not settings.synchronous_mode
            or abs((settings.fixed_delta_seconds or 0.) - STEP) > .0001):
        raise ValueError("Generate the intended isolated synchronous junction fixture first.")
    inventory, lights = signal_inventory(world, network, source, source_by_id)
    report = {"scope": "Native BasicAgent pair on the survey-linked two-lane derivative.",
              "source": source, "native_signal_inventory": inventory, "passed": False}
    write_json(args.report, report)
    if not inventory["passed"] or len(lights) != 1:
        raise ValueError("The exact shared native signal and its lane associations are required.")
    light, = lights.values()
    prior, frozen = light.get_state(), light.is_frozen()
    light.freeze(True)
    try:
        world.tick()
        drive(world, network, light, source, report, args.report, args.reference_lookahead_floor_m)
    finally:
        light.set_state(prior)
        light.freeze(frozen)
        world.tick()
    if not report["passed"]:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
