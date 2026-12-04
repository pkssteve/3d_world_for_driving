"""Drive boundary-crossing Seoul road fixtures with CARLA's reference agent."""

import argparse
import hashlib
import json
from pathlib import Path
import runpy
from time import time
import xml.etree.ElementTree as ET

import carla
from agents.navigation.local_planner import RoadOption
from shapely.affinity import translate
from shapely.geometry import Point

from _output import write_json


HERE = Path(__file__).resolve().parent
STATIC = runpy.run_path(str(HERE / "verify-seoul-district-links.py"))
DRIVE = runpy.run_path(str(HERE / "smoke-mapo-corridor.py"))["drive"]


def local_fixture(source, direction):
    """Place a short fixture near the simulator origin while retaining Seoul coordinates in reports."""
    east, north = direction["start_xy_m"]
    root = ET.fromstring(source)
    for element in root.findall("./road/planView/geometry"):
        element.set("x", f"{float(element.get('x')) - east:.9f}")
        element.set("y", f"{float(element.get('y')) - north:.9f}")
    header = root.find("header")
    for name, offset in (("east", east), ("west", east), ("north", north), ("south", north)):
        if name in header.attrib:
            header.set(name, f"{float(header.get(name)) - offset:.9f}")
    reference = header.find("geoReference")
    if reference is not None and reference.text:
        projection = dict(item.split("=", 1) if "=" in item else (item, None) for item in reference.text.split())
        for axis, offset in (("+x_0", east), ("+y_0", north)):
            projection[axis] = f"{float(projection.get(axis, 0.)) - offset:.9f}"
        reference.text = " ".join(key if value is None else f"{key}={value}" for key, value in projection.items())
    return ET.tostring(root, encoding="utf-8"), (east, north)


def shared_samples(measured, east, north):
    for samples, key in ((measured["samples"], "xyz_m"), (measured["collision_events"], "sensor_xyz_m")):
        for sample in samples:
            x, y, z = sample[key]
            sample[key] = [x + east, y - north, z]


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
    parser.add_argument("--local-fixture-origin", action="store_true",
                        help="Run translated fixtures and publish samples in the common Seoul coordinates.")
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
        east = north = 0.
        trial = {"districts": case["districts"], "osm_way": case["osm_way"],
                 "opendrive_sha256": hashlib.sha256(source).hexdigest(), "directions": {}}
        results["cases"].append(trial)
        if args.local_fixture_origin:
            source, (east, north) = local_fixture(source, next(iter(case["directions"].values())))
            trial.update(fixture_origin_xy_m=[east, north], runtime_opendrive_sha256=hashlib.sha256(source).hexdigest())
        try:
            world = client.generate_opendrive_world(source.decode("utf-8"), parameters, reset_settings=False)
            settings = world.get_settings()
            settings.no_rendering_mode = True
            settings.synchronous_mode = True
            settings.fixed_delta_seconds = .05
            settings.spectator_as_ego = True
            world.apply_settings(settings)
            network = world.get_map()
            for origin, direction in case["directions"].items():
                if time() + 90 > args.end_epoch:
                    break
                target = direction["target"]
                try:
                    start_x, start_y = direction["start_xy_m"]
                    finish_x, finish_y = direction["finish_xy_m"]
                    plan = waypoint_plan(network, (start_x - east, start_y - north), (finish_x - east, finish_y - north))
                    view = plan[0][0].transform
                    view.location.z += 10.
                    world.get_spectator().set_transform(view)
                    world.tick()
                    region = translate(shapes[origin].union(shapes[target]).buffer(.25), xoff=-east, yoff=-north)
                    measured = DRIVE(world, network, plan, region, all_green=False, target_speed_kmh=17.)
                    shared_samples(measured, east, north)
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
