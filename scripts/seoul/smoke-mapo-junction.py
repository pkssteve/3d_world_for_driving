"""Measure two CARLA reference vehicles crossing an isolated signal junction."""

import argparse
import json
from math import hypot
from pathlib import Path
from time import sleep

import carla
from agents.navigation.basic_agent import BasicAgent
from agents.navigation.global_route_planner import GlobalRoutePlanner

from _mapo_route_occupancy import PlannedLaneOccupancy
from _mapo_runtime import linked_lane_plan, read_vehicle, same_lane, signal_inventory, trace_plan
from _output import write_json


STEP = .05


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


def toggle_inventory(world, lights):
    if not lights:
        raise ValueError("The state probe needs the exact registered signal actors.")
    original = {identity: light.get_state() for identity, light in lights.items()}
    representative = next(iter(lights.values()))
    frozen = representative.is_frozen()
    representative.freeze(True)
    output = []
    try:
        world.tick()
        for color in ("Red", "Green", "Yellow"):
            state = getattr(carla.TrafficLightState, color)
            for light in lights.values():
                light.set_state(state)
            samples = []
            for _ in range(5):
                frame = world.tick()
                mismatches = {identity: str(light.get_state()) for identity, light in lights.items()
                              if light.get_state() != state}
                samples.append({"frame": frame, "state_mismatches": mismatches})
                if not mismatches:
                    break
            output.append({"requested_state": color, "samples": samples,
                           "correct_final_readback_count": len(lights) - len(mismatches), "passed": not mismatches})
    finally:
        for identity, state in original.items():
            lights[identity].set_state(state)
        representative.freeze(frozen)
        world.tick()
    return output


def run_vehicles(world, network, routes, lights, inventory, crossing_xy, report, output):
    planner = GlobalRoutePlanner(network, 2.)
    library = world.get_blueprint_library()
    vehicles, agents, sensors = {}, {}, []
    footprints = {}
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
            if route.get("explicit_checked_lane_itinerary"):
                start_transform, path, transitions = linked_lane_plan(network, route)
                report.setdefault("verified_native_lane_transitions", {})[role] = transitions
            else:
                start_transform, path = trace_plan(planner, network, route)
            if route.get("verify_planned_occupancy"):
                footprints[role] = PlannedLaneOccupancy(network, route["planner_road_lanes"])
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
            for role, occupancy in footprints.items():
                vehicle = vehicles[role]
                observations[role]["planned_lane_occupancy"] = occupancy.measure(
                    vehicle.get_transform(), vehicle.bounding_box, observations[role]["road_lane_s"][:2])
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
        if footprints:
            report["planned_lane_occupancy"] = {role: measure.summary() for role, measure in footprints.items()}
            report["passed"] = report["passed"] and all(row["recorded_body_outside_ticks"] == 0
                                                       for row in report["planned_lane_occupancy"].values())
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
    parser.add_argument("--toggle-inventory", action="store_true", help="Verify isolated actor state changes with no traffic.")
    args = parser.parse_args()
    if args.toggle_inventory and not args.inventory_only:
        parser.error("Signal-only state changes require the inventory-only mode.")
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
        raise ValueError("Generate the intended isolated synchronous junction fixture first.")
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
        if args.toggle_inventory:
            report["isolated_signal_state_checks"] = toggle_inventory(world, lights)
            report["passed"] = all(row["passed"] for row in report["isolated_signal_state_checks"])
            write_json(args.report, report)
            if not report["passed"]:
                raise SystemExit(2)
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
