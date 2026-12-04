"""Drive boundary-crossing Seoul road fixtures with CARLA's reference agent."""

import argparse
import hashlib
import json
from pathlib import Path
import runpy
from time import time

import carla
from agents.navigation.local_planner import RoadOption
from shapely.geometry import Point

from _output import write_json


HERE = Path(__file__).resolve().parent
STATIC = runpy.run_path(str(HERE / "verify-seoul-district-links.py"))
DRIVE = runpy.run_path(str(HERE / "smoke-mapo-corridor.py"))["drive"]


def waypoint_plan(network, origin, finish):
    start = carla.Location(x=origin[0], y=-origin[1], z=0.)
    goal = Point(finish)
    first = network.get_waypoint(start, lane_type=carla.LaneType.Driving)
    if first is None or STATIC["position"](first).distance(Point(origin)) > 1.:
        raise ValueError("The native map does not preserve the validated start lane.")
    lane = first
    route = [(lane, RoadOption.LANEFOLLOW)]
    reaches_goal = False
    for _ in range(500):
        choices = lane.next(2.)
        if len(choices) != 1:
            break
        lane = choices[0]
        route.append((lane, RoadOption.LANEFOLLOW))
        if STATIC["position"](lane).distance(goal) <= 1.1:
            reaches_goal = True
            # Give the reference controller room to cross before braking for its final waypoint.
            for _ in range(4):
                onward = lane.next(2.)
                if len(onward) != 1:
                    break
                lane = onward[0]
                route.append((lane, RoadOption.LANEFOLLOW))
            break
    if not reaches_goal:
        raise ValueError("No uninterrupted continuation from the validated start lane.")
    return route


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--static-report", type=Path, required=True)
    parser.add_argument("--boundaries", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--end-epoch", type=int, required=True)
    args = parser.parse_args()
    if time() + 180 > args.end_epoch:
        return
    args.cache.mkdir(parents=True, exist_ok=True)
    args.output.mkdir(parents=True, exist_ok=False)
    cases = json.loads(args.static_report.read_text())["cases"]
    shapes = STATIC["districts"](args.boundaries)
    client = carla.Client("127.0.0.1", args.port)
    client.set_timeout(95.)
    if not client.set_files_base_folder(str(args.cache.resolve())):
        raise RuntimeError("CARLA rejected the isolated runtime cache.")
    settings = client.get_world().get_settings()
    settings.no_rendering_mode = True
    client.get_world().apply_settings(settings)
    parameters = carla.OpendriveGenerationParameters(vertex_distance=2., max_road_length=70., wall_height=0.,
                                                      smooth_junctions=False, enable_mesh_visibility=False)
    results = {"scope": "CARLA BasicAgent and isolated OpenDRIVE road physics; no active traffic or learned policy.",
               "cases": []}
    for case in cases:
        if time() + 180 > args.end_epoch:
            break
        if case["status"] != "static_waypoint_crossing_verified":
            continue
        path = args.static_report.parent / case["fixture"]
        source = path.read_bytes()
        trial = {"districts": case["districts"], "osm_way": case["osm_way"],
                 "opendrive_sha256": hashlib.sha256(source).hexdigest(), "directions": {}}
        results["cases"].append(trial)
        try:
            world = client.generate_opendrive_world(source.decode("utf-8"), parameters, reset_settings=False)
            settings = world.get_settings()
            settings.no_rendering_mode = True
            settings.synchronous_mode = True
            settings.fixed_delta_seconds = .05
            world.apply_settings(settings)
            network = world.get_map()
            for origin, direction in case["directions"].items():
                if time() + 90 > args.end_epoch:
                    break
                target = direction["target"]
                try:
                    plan = waypoint_plan(network, direction["start_xy_m"], direction["finish_xy_m"])
                    region = shapes[origin].union(shapes[target]).buffer(.25)
                    measured = DRIVE(world, network, plan, region, all_green=False, target_speed_kmh=17.)
                    entered = any(shapes[target].contains(Point(row["xyz_m"][0], -row["xyz_m"][1]))
                                  for row in measured["samples"])
                    measured.update(target=target, entered_target_district=entered,
                                    passed=measured["passed"] and entered)
                    trial["directions"][origin] = measured
                    print(f"{origin} → {target}: {measured['distance_driven_m']:.2f} m, "
                          f"passed={measured['passed']}", flush=True)
                except (ValueError, RuntimeError) as error:
                    trial["directions"][origin] = {"target": target, "passed": False, "error": str(error)}
                write_json(args.output / "runtime-report.json", results)
        except RuntimeError as error:
            trial["error"] = str(error)
            write_json(args.output / "runtime-report.json", results)


if __name__ == "__main__":
    main()
