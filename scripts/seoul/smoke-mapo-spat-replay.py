"""Replay verified Seoul C-ITS signal traces in an isolated CARLA corridor."""

import argparse
from collections import Counter, defaultdict
from itertools import combinations
import json
from math import isfinite
from pathlib import Path
from time import sleep

import carla
from agents.navigation.basic_agent import BasicAgent
from shapely.geometry import Point

from _mapo_route_occupancy import PlannedLaneOccupancy
from _mapo_runtime import linked_lane_plan, read_vehicle, same_lane, signal_inventory
from _output import write_json


STEP = .05
STATES = {color: getattr(carla.TrafficLightState, color) for color in ("Red", "Yellow", "Green")}
SECTORS = {label: index for index, label in enumerate(("NT", "NE", "ET", "SE", "ST", "SW", "WT", "NW"))}


class SignalReadbackError(ValueError):
    pass


class SignalReplay:
    def __init__(self, schedule, inventory, lights, groups, network, centerline, readback_barrier):
        self.lights = lights
        self.approaches = []
        self.events = defaultdict(dict)
        self.expected = {identity: "Red" for identity in lights}
        self.observed_changes = []
        self.readback_checks = 0
        self.readback_failure = None
        self.readback_barrier = readback_barrier
        assigned = set()
        for index, approach in enumerate(schedule["approaches"]):
            junction = approach["junction_id"]
            road, lane = approach["road_id"], approach["lane_id"]
            signal_ids = [identity for identity in groups[junction] if inventory[identity]["road_id"] == road
                          and any(min(start, end) <= lane <= max(start, end)
                                  for start, end in inventory[identity]["lane_validity"])]
            stops = [wp for identity in signal_ids for wp in lights[identity].get_stop_waypoints()
                     if wp is not None and (wp.road_id, wp.lane_id) == (road, lane)]
            if not stops or max(wp.s for wp in stops) - min(wp.s for wp in stops) > .25:
                raise ValueError(f"Missing consistent stop line for native approach {road}/{lane}.")
            if assigned.intersection(signal_ids):
                raise ValueError("A native signal actor cannot replay two public movements.")
            assigned.update(signal_ids)
            stop = min(stops, key=lambda wp: wp.s)
            location = stop.transform.location
            source_waypoint = network.get_waypoint_xodr(road, lane, stop.s)
            if source_waypoint is None:
                raise ValueError("Computed stop line is absent from the native source lane.")
            new_approach = {**approach, "native_signal_ids": sorted(signal_ids), "native_stop_s_m": stop.s,
                            "route_stop_m": centerline.project(Point(location.x, location.y)) if centerline else None}
            self.approaches.append(new_approach)
            for change in approach["changes"]:
                tick = change["at_tick"]
                if index in self.events[tick] or tick < 0 or tick > schedule["end_tick"]:
                    raise ValueError("A replay approach has repeated or out-of-range phase events.")
                self.events[tick][index] = change
        if set(self.events[0]) != set(range(len(self.approaches))):
            raise ValueError("A verified initial phase is required for each approach.")
        for identity, light in lights.items():
            light.set_state(STATES[self.expected[identity]])

    def apply(self, tick):
        changes = self.events.get(tick, {})
        for index, event in changes.items():
            state = event["state"]
            approach = self.approaches[index]
            for identity in approach["native_signal_ids"]:
                self.lights[identity].set_state(STATES[state])
                self.expected[identity] = state
            approach["current_state"] = state
        if changes:
            # CARLA's Python set_state RPC is asynchronous. Complete a blocking episode
            # request before advancing physics, then still verify the exact frame below.
            self.readback_barrier()
        return changes

    def verify(self, tick, frame, changes, *, every_tick=False):
        if not every_tick and not changes and tick % 20:
            return None
        actual = {identity: str(light.get_state()) for identity, light in self.lights.items()}
        self.readback_checks += len(actual)
        if actual != self.expected:
            self.readback_failure = {"replay_tick": tick, "frame": frame,
                                     "mismatches": {identity: {"expected": expected, "observed": actual[identity],
                                                                "actor_state": str(self.lights[identity].actor_state),
                                                                "frozen": self.lights[identity].is_frozen()}
                                                    for identity, expected in self.expected.items()
                                                    if actual[identity] != expected}}
            raise SignalReadbackError(f"Signal actor readback disagreed with the replay: {self.readback_failure}.")
        for index, event in changes.items():
            approach = self.approaches[index]
            self.observed_changes.append({**event, "junction_id": approach["junction_id"], "frame": frame,
                "observed_by_id": {identity: actual[identity] for identity in approach["native_signal_ids"]}})
        return actual


def states_only(world, network, lights, inventory, groups, source, schedule, output):
    replay = SignalReplay(schedule, inventory, lights, groups, network, None, world.get_settings)
    cross_pairs = []
    for first, second in combinations(replay.approaches, 2):
        a, b = (SECTORS[row["source_field"].split("_", 1)[0]] for row in (first, second))
        if first["junction_id"] == second["junction_id"] and abs(a - b) in (2, 6):
            cross_pairs.append((first, second))
    color_ticks = defaultdict(Counter)
    conflict_events = []
    for tick in range(schedule["end_tick"] + 1):
        changes = replay.apply(tick)
        frame = world.tick()
        try:
            actual = replay.verify(tick, frame, changes, every_tick=True)
        except SignalReadbackError:
            write_json(output, {"scope": "Historical signal state readback", "passed": False,
                                "native_signal_inventory": source, "native_phase_changes": replay.observed_changes,
                                "native_actor_state_readback_checks": replay.readback_checks,
                                "phase_readback_failure": replay.readback_failure})
            raise
        for identity, color in actual.items():
            color_ticks[identity][color] += 1
        for first, second in cross_pairs:
            if all(actual[identity] == "Green" for row in (first, second) for identity in row["native_signal_ids"]):
                conflict_events.append({"tick": tick, "frame": frame, "roads": [first["road_id"], second["road_id"]]})
    active = {identity for row in replay.approaches for identity in row["native_signal_ids"]}
    complete = len(replay.observed_changes) == sum(len(row["changes"]) for row in schedule["approaches"])
    passed = (complete and not conflict_events and all(color_ticks[key][color] > 0 for key in active for color in STATES))
    write_json(output, {"scope": "Native historic state readback for selected through signals.",
        "source_schedule": schedule, "native_signal_inventory": source, "approaches": replay.approaches,
        "native_phase_changes": replay.observed_changes, "native_actor_state_readback_checks": replay.readback_checks,
        "checked_perpendicular_approach_pairs": [[a["road_id"], b["road_id"]] for a, b in cross_pairs],
        "native_state_ticks_per_actor": {key: dict(value) for key, value in color_ticks.items()},
        "simultaneous_protected_green_events_on_perpendicular_approaches": conflict_events, "passed": passed})
    return passed


def driven_approaches(replayed, stops):
    """Select only the vehicle's stop lines from the full replay schedule."""
    def lane_identity(row):
        return (row["junction_id"], row["road_id"], row["lane_id"])

    by_lane = {lane_identity(row): row for row in replayed}
    requested = [lane_identity(stop) for stop in stops]
    if (not requested or len(by_lane) != len(replayed) or len(set(requested)) != len(requested)
            or any(identity not in by_lane for identity in requested)):
        raise ValueError("Every driven approach must match a distinct replayed junction road and lane.")
    return [by_lane[identity] for identity in requested]


def check_line(approaches, footprint, progress, next_approach, reached, row, waiting):
    if next_approach == len(approaches):
        return next_approach
    approach = approaches[next_approach]
    front_progress = footprint.centerline.project(Point(*row["front_xyz_m"][:2]))
    distance = approach["route_stop_m"] - front_progress
    state = approach["current_state"]
    identity = approach["junction_id"]
    if distance <= 0.:
        reached.append({"junction_id": identity, "phase_at_crossing": state,
                        "reference_stopped_one_second_on_red": "observed_red_hold" in approach, **row})
        return next_approach + 1
    detected = row["reference_detected_red_signal_id"] in approach["native_signal_ids"]
    if state == "Red" and detected and distance < 14. and row["speed_mps"] < .15 and progress > 2.:
        waiting[identity] += 1
        if waiting[identity] == 20 and "observed_red_hold" not in approach:
            approach["observed_red_hold"] = {"bumper_distance_m": distance, **row}
    else:
        waiting[identity] = 0
    return next_approach


def drive(world, network, lights, inventory, groups, source, schedule, route, args):
    transform, plan, transitions = linked_lane_plan(network, route)
    footprint = PlannedLaneOccupancy(network, route["planner_road_lanes"])
    replay = SignalReplay(schedule, inventory, lights, groups, network, footprint.centerline, world.get_settings)
    route_approaches = driven_approaches(replay.approaches, route["stops"])
    transform.location.z += .35
    vehicle = world.spawn_actor(world.get_blueprint_library().find("vehicle.tesla.model3"), transform)
    sensor = None
    contacts = []
    maximum_speed_mps = 0.
    report = {"scope": "Historical public straight-phase replay with one native BasicAgent reference vehicle.",
              "source_schedule": schedule, "native_signal_inventory": source, "native_lane_transitions": transitions,
              "native_phase_changes": replay.observed_changes, "approaches": replay.approaches, "samples": [],
              "driven_approach_signal_ids": [approach["native_signal_ids"] for approach in route_approaches],
              "contact_events": contacts, "line_crossings": [], "passed": False}
    try:
        changes = replay.apply(0)
        for _ in range(10):
            frame = world.tick()
        replay.verify(0, frame, changes)
        sensor = world.spawn_actor(world.get_blueprint_library().find("sensor.other.collision"),
                                   carla.Transform(), attach_to=vehicle)
        sensor.listen(lambda event: contacts.append({"frame": event.frame, "other_type": event.other_actor.type_id,
                                                    "impulse_ns": event.normal_impulse.length()}))
        options = {} if args.reference_lookahead_floor_m is None else {"base_min_distance": args.reference_lookahead_floor_m}
        if args.reference_red_lookahead_m is not None:
            options["base_tlight_threshold"] = args.reference_red_lookahead_m
        agent = BasicAgent(vehicle, target_speed=args.target_speed_kph, map_inst=network, opt_dict=options)
        agent.set_global_plan(plan)
        crossed = 0
        waiting = Counter()
        goal = None
        for tick in range(1, schedule["end_tick"] + 1):
            changes = replay.apply(tick)
            if goal is None:
                control = agent.run_step()
                vehicle.apply_control(control)
            frame = world.tick()
            replay.verify(tick, frame, changes)
            if goal is not None:
                continue
            row = {"frame": frame, "replay_tick": tick, "replay_time_s": tick * STEP,
                   **read_vehicle(vehicle, network, control)}
            maximum_speed_mps = max(maximum_speed_mps, row["speed_mps"])
            hazard = agent._last_traffic_light
            row["reference_detected_red_signal_id"] = hazard.get_opendrive_id() if hazard else None
            progress = footprint.measure(vehicle.get_transform(), vehicle.bounding_box, row["road_lane_s"][:2])
            row["planned_lane_occupancy"] = progress
            if tick % 5 == 0:
                report["samples"].append(row)
            reached = check_line(route_approaches, footprint, progress["progress_m"] - footprint.initial_progress,
                                 crossed, report["line_crossings"], row, waiting)
            if reached != crossed:
                crossed = reached
                report["latest_crossing_tick"] = tick
                write_json(args.output, report)
            if (crossed == len(route_approaches) and same_lane(row["road_lane_s"], route["goal"])
                    and row["road_lane_s"][2] >= route["goal"]["s_m"] - 2.):
                goal = row
                sensor.stop()
                sensor.destroy()
                sensor = None
                vehicle.destroy()
                vehicle = None
        sleep(.12)
        occupancy = footprint.summary()
        red_crossings = [event for event in report["line_crossings"] if event["phase_at_crossing"] == "Red"]
        yellow_crossings = [event for event in report["line_crossings"] if event["phase_at_crossing"] == "Yellow"]
        observed_stops = sum("observed_red_hold" in approach for approach in route_approaches)
        required_stops = len(route_approaches) if args.min_red_holds is None else args.min_red_holds
        report.update({"route_exit": goal, "planned_lane_occupancy": occupancy, "completed_replay_tick": tick,
                       "route_distance_m": (goal["planned_lane_occupancy"]["progress_m"] - footprint.initial_progress
                                            if goal is not None else None),
                       "native_actor_state_readback_checks": replay.readback_checks, "red_crossings": red_crossings,
                       "yellow_crossings": yellow_crossings, "require_green_crossings": args.require_green_crossings,
                       "target_speed_kph": args.target_speed_kph, "required_red_holds": required_stops,
                       "maximum_speed_kph": maximum_speed_mps * 3.6,
                       "maximum_allowed_speed_kph": args.maximum_speed_kph,
                       "reference_lookahead_floor_override_m": args.reference_lookahead_floor_m,
                       "reference_red_lookahead_override_m": args.reference_red_lookahead_m,
                       "observed_red_holds": observed_stops})
        report["passed"] = (goal is not None and not contacts and not red_crossings
                            and (not args.require_green_crossings or not yellow_crossings)
                            and (args.maximum_speed_kph is None or maximum_speed_mps * 3.6 <= args.maximum_speed_kph)
                            and occupancy["recorded_body_outside_ticks"] == 0
                            and observed_stops >= required_stops
                            and len(replay.observed_changes) == sum(len(row["changes"]) for row in schedule["approaches"]))
        write_json(args.output, report)
        return report["passed"]
    except SignalReadbackError:
        report["phase_readback_failure"] = replay.readback_failure
        report["native_actor_state_readback_checks"] = replay.readback_checks
        report["maximum_speed_kph"] = maximum_speed_mps * 3.6
        report["planned_lane_occupancy"] = footprint.summary()
        write_json(args.output, report)
        raise
    finally:
        if sensor is not None:
            sensor.stop()
            sensor.destroy()
        if vehicle is not None:
            vehicle.destroy()
        world.tick()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--source-inventory", type=Path, required=True)
    parser.add_argument("--schedule", type=Path, required=True)
    parser.add_argument("--route", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--state-only", action="store_true", help="Validate observed native signal phases without a vehicle.")
    parser.add_argument("--target-speed-kph", type=float, default=14.)
    parser.add_argument("--reference-lookahead-floor-m", type=float, help="The existing reference planner waypoint removal distance floor.")
    parser.add_argument("--reference-red-lookahead-m", type=float, help="Base red-light detection distance for the reference agent.")
    parser.add_argument("--maximum-speed-kph", type=float, help="Maximum measured speed during a successful reference drive.")
    parser.add_argument("--require-green-crossings", action="store_true", help="Require all front-bumper crossings to occur on green.")
    parser.add_argument("--min-red-holds", type=int, help="Minimum physically observed red holds before crossing.")
    args = parser.parse_args()
    source, schedule, route = (json.loads(path.read_text()) for path in (args.source_inventory, args.schedule, args.route))
    if (not isfinite(args.target_speed_kph) or args.target_speed_kph <= 0.
            or args.min_red_holds is not None and not 0 <= args.min_red_holds <= len(route.get("stops", ()))):
        parser.error("Choose a positive reference speed and a red-hold count within the schedule.")
    if args.reference_lookahead_floor_m is not None and (not isfinite(args.reference_lookahead_floor_m)
            or args.reference_lookahead_floor_m <= 0.):
        parser.error("Choose a positive reference planner waypoint distance floor.")
    if args.reference_red_lookahead_m is not None and (not isfinite(args.reference_red_lookahead_m)
            or args.reference_red_lookahead_m <= 0.):
        parser.error("Choose a positive reference red-light detection distance.")
    if args.maximum_speed_kph is not None and (not isfinite(args.maximum_speed_kph)
            or args.maximum_speed_kph < args.target_speed_kph):
        parser.error("The maximum measured speed must be at least the reference target speed.")
    if (schedule["fixture_sha256"] != source["fixture_sha256"] or route["fixture_sha256"] != source["fixture_sha256"]
            or schedule["fixed_tick_ms"] != round(STEP * 1000) or schedule["end_tick"] <= 0):
        raise ValueError("The historical schedule, lane route and native fixture must match.")
    client = carla.Client("127.0.0.1", args.port)
    client.set_timeout(10.)
    if not client.set_files_base_folder(str(args.cache.resolve())):
        raise ValueError("CARLA rejected the workspace cache.")
    world = client.get_world()
    network, settings = world.get_map(), world.get_settings()
    if (not network.name.endswith("/OpenDriveMap") or not settings.synchronous_mode
            or abs((settings.fixed_delta_seconds or 0.) - STEP) > .0001):
        raise ValueError("Generate the intended isolated synchronous corridor first.")
    inventory = {row["id"]: row for row in source["source_signals"]}
    observed, lights = signal_inventory(world, network, source, inventory)
    write_json(args.output, {"native_signal_inventory": observed, "passed": False})
    if not observed["passed"]:
        raise ValueError("Native fixture signal IDs, lane associations or groups did not match.")
    group_rows = source.get("junctions")
    if group_rows is None:
        group_rows = [{"junction_id": source["junction_id"], "signal_ids": list(inventory)}]
    groups = {row["junction_id"]: row["signal_ids"] for row in group_rows}
    original = {identity: light.get_state() for identity, light in lights.items()}
    first_light = next(iter(lights.values()))
    frozen = first_light.is_frozen()
    first_light.freeze(True)
    try:
        if args.state_only:
            passed = states_only(world, network, lights, inventory, groups, observed, schedule, args.output)
        else:
            passed = drive(world, network, lights, inventory, groups, observed, schedule, route, args)
    finally:
        for identity, state in original.items():
            lights[identity].set_state(state)
        first_light.freeze(frozen)
        world.tick()
    if not passed:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
