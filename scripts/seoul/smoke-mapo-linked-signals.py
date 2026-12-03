"""Verify separate native signal groups and drive a lane through their stop lines."""

import argparse
from itertools import groupby
import json
from math import isfinite
from pathlib import Path
from time import sleep

import carla
from agents.navigation.basic_agent import BasicAgent
from agents.navigation.global_route_planner import GlobalRoutePlanner

from _mapo_route_occupancy import PlannedLaneOccupancy
from _mapo_runtime import linked_lane_plan, read_vehicle, same_lane, signal_inventory, trace_plan, waypoint
from _output import write_json

STEP = .05


def set_red_except(world, lights, inventory, junctions, open_roads):
    expected = {}
    for junction in junctions:
        for identity in junction["signal_ids"]:
            go = inventory[identity]["road_id"] == open_roads.get(junction["junction_id"])
            state = carla.TrafficLightState.Green if go else carla.TrafficLightState.Red
            lights[identity].set_state(state)
            expected[identity] = str(state)
    observed = []
    for _ in range(5):
        frame = world.tick()
        actual = {identity: str(lights[identity].get_state()) for identity in expected}
        observed.append({"frame": frame, "mismatches": {key: state for key, state in actual.items() if state != expected[key]}})
        if actual == expected:
            return {"frame": frame, "open_roads_by_junction": open_roads, "observed_state_by_id": actual,
                    "native_state_settling_frames": observed}
    raise ValueError(f"Native signal group states differ from the requested phase after five ticks: {observed}")


def line_for(lights, stop):
    key = (stop["road_id"], stop["lane_id"])
    stop_positions = [wp.s for light in lights for wp in light.get_stop_waypoints()
                      if wp is not None and (wp.road_id, wp.lane_id) == key]
    if not stop_positions or max(stop_positions) - min(stop_positions) > .25:
        raise ValueError(f"Unable to confirm a consistent native stop line for {key}.")
    return min(stop_positions)


def sample_surface(world, network, anchors):
    rows = []
    for road, lane, start, finish in anchors:
        for s_step in range(round((finish - start) * 4) + 1):
            s = start + s_step * .25
            wp = network.get_waypoint_xodr(road, lane, s)
            if wp is None:
                raise ValueError(f"Expected a source surface waypoint for {(road, lane, s)}.")
            center = wp.transform.location
            right = wp.transform.get_right_vector()
            for lateral in (-1., 0., 1.):
                x, y = center.x + lateral * right.x, center.y + lateral * right.y
                ray = world.cast_ray(carla.Location(x=x, y=y, z=center.z + 3.),
                                     carla.Location(x=x, y=y, z=center.z - 1.))
                rows.append({"road_lane_s": [road, lane, s], "lateral_m": lateral,
                             "expected_z_m": center.z, "xy_m": [x, y],
                             "hit_heights_and_labels": [[hit.location.z, str(hit.label)] for hit in ray]})
    return rows


def drive(world, network, lights, inventory, source, route, report, path, args):
    planner = GlobalRoutePlanner(network, 2.)
    if route.get("explicit_checked_lane_itinerary"):
        origin, goal = (waypoint(network, route[name]).transform.location for name in ("start", "goal"))
        default = planner.trace_route(origin, goal)
        report["default_planner_road_lane_labels"] = [list(lane) for lane, _ in
            groupby((wp.road_id, wp.lane_id) for wp, _ in default)]
        transform, plan, checks = linked_lane_plan(network, route)
        report["selected_native_forward_transitions"] = checks
    else:
        transform, plan = trace_plan(planner, network, route)
    stops = route["stops"]
    if not stops or len({stop["junction_id"] for stop in stops}) != len(stops):
        raise ValueError("Provide at least one stop line, with at most one per junction.")
    junctions = source.get("junctions")
    if junctions is None:
        junctions = [{"junction_id": source["junction_id"], "signal_ids": list(inventory)}]
    groups = {group["junction_id"]: group["signal_ids"] for group in junctions}
    phases = [set_red_except(world, lights, inventory, junctions, {})]
    for stop in stops:
        group = groups[stop["junction_id"]]
        stop["signal_ids_on_approach"] = sorted(key for key in group if inventory[key]["road_id"] == stop["road_id"])
        stop["native_stop_s_m"] = line_for([lights[key] for key in group], stop)
        wp = network.get_waypoint_xodr(stop["road_id"], stop["lane_id"], stop["native_stop_s_m"] - .5)
        if wp is None or stop["lane_id"] > 0:
            raise ValueError("The serial probe requires forward travel in a negative-ID approach lane.")
    transform.location.z += .35
    occupancy = PlannedLaneOccupancy(network, route["planner_road_lanes"]) if args.verify_planned_occupancy else None
    vehicle = world.spawn_actor(world.get_blueprint_library().find("vehicle.tesla.model3"), transform)
    contacts = []
    sensor = None
    report.update({"phases": phases, "stops": stops, "contact_events": contacts, "samples": [],
                   "red_stop_line_violations": [], "passed": False, "target_speed_kph": args.target_speed_kph,
                   "reference_lookahead_floor_override_m": args.reference_lookahead_floor_m,
                   "reference_vehicle_bounding_box": {"local_center_m": [vehicle.bounding_box.location.x,
                       vehicle.bounding_box.location.y, vehicle.bounding_box.location.z], "half_extents_m": [
                       vehicle.bounding_box.extent.x, vehicle.bounding_box.extent.y, vehicle.bounding_box.extent.z]}})
    try:
        for _ in range(10):
            world.tick()
        sensor = world.spawn_actor(world.get_blueprint_library().find("sensor.other.collision"),
                                   carla.Transform(), attach_to=vehicle)
        sensor.listen(lambda event: contacts.append({"frame": event.frame, "other_type": event.other_actor.type_id,
            "normal_impulse_ns": event.normal_impulse.length(), "normal_impulse_xyz_ns": [event.normal_impulse.x,
                   event.normal_impulse.y, event.normal_impulse.z]}))
        options = {} if args.reference_lookahead_floor_m is None else {"base_min_distance": args.reference_lookahead_floor_m}
        agent = BasicAgent(vehicle, target_speed=args.target_speed_kph, map_inst=network, opt_dict=options)
        agent.set_global_plan(plan)
        t0 = world.get_snapshot().timestamp.elapsed_seconds
        current = 0
        stationary_steps = 0
        has_moved = False
        visited = []
        final = None
        for tick in range(args.max_ticks):
            control = agent.run_step()
            vehicle.apply_control(control)
            frame = world.tick()
            observed = read_vehicle(vehicle, network, control)
            elapsed = world.get_snapshot().timestamp.elapsed_seconds - t0
            hazard = agent._last_traffic_light
            row = {"frame": frame, "sim_time_s": elapsed,
                   "reference_detected_red_signal_id": hazard.get_opendrive_id() if hazard else None, **observed}
            center_lane, front_lane = row["road_lane_s"], row["front_road_lane_s"]
            if occupancy is not None:
                row["planned_lane_occupancy"] = occupancy.measure(vehicle.get_transform(), vehicle.bounding_box,
                                                                 center_lane[:2])
            if not visited or center_lane[:2] != visited[-1]:
                visited.append(center_lane[:2])
            if tick % 5 == 0:
                report["samples"].append(row)
            has_moved = has_moved or row["speed_mps"] >= .5
            if current < len(stops):
                stop = stops[current]
                route_index = route["planner_road_lanes"].index([stop["road_id"], stop["lane_id"]])
                beyond = front_lane[:2] in route["planner_road_lanes"][route_index + 1:]
                at_approach = same_lane(front_lane, stop)
                distance = stop["native_stop_s_m"] - front_lane[2] if at_approach else None
                if beyond or (distance is not None and distance <= 0.):
                    report["red_stop_line_violations"].append({"junction_id": stop["junction_id"], **row})
                    break
                waiting = (distance is not None and 0. < distance < 14. and has_moved and row["speed_mps"] < .15
                           and row["reference_detected_red_signal_id"] in stop["signal_ids_on_approach"])
                stationary_steps = stationary_steps + 1 if waiting else 0
                if stationary_steps == 20:
                    stop["red_hold"] = {"bumper_distance_m": distance, **row}
                    phase = set_red_except(world, lights, inventory, junctions,
                                           {stop["junction_id"]: stop["road_id"]})
                    stop["green_frame"] = phase["frame"]
                    phases.append(phase)
                    current += 1
                    stationary_steps = 0
                    write_json(path, report)
            if (current == len(stops) and same_lane(center_lane, route["goal"])
                    and center_lane[2] >= route["goal"]["s_m"] - 2.):
                final = row
                break
        sleep(.12)
        report.update({"route_exit": final, "latest_sample": row, "visited_center_road_lanes": visited})
        # Verify the route exit after stopping at every requested signal group.
        complete = (final is not None and current == len(stops) and not contacts
                    and not report["red_stop_line_violations"])
        report["native_nearest_sequence_passed"] = complete and visited == route["planner_road_lanes"]
        report["passed"] = report["native_nearest_sequence_passed"]
        if occupancy is not None:
            observed_occupancy = occupancy.summary()
            report["planned_lane_occupancy"] = observed_occupancy
            report["passed"] = (complete and observed_occupancy["recorded_body_outside_ticks"] == 0
                                and observed_occupancy["largest_backwards_step_m"] < .1)
        write_json(path, report)
    finally:
        if sensor is not None:
            sensor.stop()
            sensor.destroy()
        vehicle.destroy()
        world.tick()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--source-inventory", type=Path, required=True)
    parser.add_argument("--route", type=Path, required=True)
    parser.add_argument("--surface-only", action="store_true")
    parser.add_argument("--verify-planned-occupancy", action="store_true")
    parser.add_argument("--max-ticks", type=int, default=960)
    parser.add_argument("--target-speed-kph", type=float, default=14.)
    parser.add_argument("--reference-lookahead-floor-m", type=float,
                        help="Optional CARLA reference planner waypoint-purge distance floor.")
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    if args.max_ticks <= 0 or not isfinite(args.target_speed_kph) or args.target_speed_kph <= 0.:
        parser.error("Choose a positive simulation step limit and diagnostic reference speed.")
    lookahead = args.reference_lookahead_floor_m
    if lookahead is not None and (not isfinite(lookahead) or lookahead <= 0.):
        parser.error("Choose a positive reference planner lookahead distance.")
    source = json.loads(args.source_inventory.read_text())
    route = json.loads(args.route.read_text())
    if route["fixture_sha256"] != source["fixture_sha256"]:
        raise ValueError("The route anchors require this fixture's exact source inventory.")
    inventory = {row["id"]: row for row in source["source_signals"]}
    client = carla.Client("127.0.0.1", args.port)
    client.set_timeout(10.)
    if not client.set_files_base_folder(str(args.cache.resolve())):
        raise ValueError("CARLA rejected the workspace cache.")
    world = client.get_world()
    network, settings = world.get_map(), world.get_settings()
    if (not network.name.endswith("/OpenDriveMap") or not settings.synchronous_mode
            or abs((settings.fixed_delta_seconds or 0.) - STEP) > .0001):
        raise ValueError("Generate the intended isolated synchronous corridor first.")
    observed, lights = signal_inventory(world, network, source, inventory)
    report = {"fixture_sha256": source["fixture_sha256"], "source_route": route,
              "scope": "One CARLA BasicAgent reference vehicle in an isolated procedural corridor; controlled phases.",
              "native_signal_inventory": observed, "max_simulation_time_s": args.max_ticks * STEP}
    write_json(args.report, report)
    if not observed["passed"]:
        raise ValueError("One or more source IDs, lane associations or junction groups did not match CARLA.")
    if "surface_probe_anchors" in route:
        report["collision_surface_rays"] = sample_surface(world, network, route["surface_probe_anchors"])
        write_json(args.report, report)
    if args.surface_only:
        return
    original = {identity: light.get_state() for identity, light in lights.items()}
    first_light = next(iter(lights.values()))
    frozen = first_light.is_frozen()
    first_light.freeze(True)
    try:
        drive(world, network, lights, inventory, source, route, report, args.report, args)
    finally:
        for identity, state in original.items():
            lights[identity].set_state(state)
        first_light.freeze(frozen)
        world.tick()
    if not report["passed"]:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
