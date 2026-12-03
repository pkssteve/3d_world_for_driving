"""Load the isolated Yanghwa road world, or probe its native walker navigation from a fresh process."""

import argparse
from contextlib import contextmanager
from hashlib import sha256
import json
from math import hypot, isclose, isfinite
import os
from pathlib import Path

import carla

from _output import write_json


NAVIGATION_FILE = "Carla/Maps/Nav/OpenDriveMap.bin"


def xyz(position):
    return [position.x, position.y, position.z]


def horizontal_distance(first, second):
    return hypot(first[0] - second[0], first[1] - second[1])


def generate_world(client, opendrive, *, vertex_distance=2., extra_width=.6, smooth_junctions=False, mesh_visibility=False):
    world = client.get_world()
    settings = world.get_settings()
    settings.synchronous_mode = True
    settings.no_rendering_mode = not mesh_visibility
    settings.fixed_delta_seconds = .05
    world.apply_settings(settings)
    parameters = carla.OpendriveGenerationParameters(vertex_distance=vertex_distance, max_road_length=70.,
                                                      wall_height=0., additional_width=extra_width,
                                                      smooth_junctions=smooth_junctions, enable_mesh_visibility=mesh_visibility)
    client.generate_opendrive_world(opendrive.decode("utf-8"), parameters, reset_settings=False)


@contextmanager
def navigation_cache(cache, payload):
    path = cache / "0.9.15" / NAVIGATION_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = os.memfd_create("mapo-navigation-cache")
    try:
        path.symlink_to(f"/proc/self/fd/{handle}")
        try:
            path.write_bytes(payload)
            yield path, handle
        finally:
            path.unlink()
    finally:
        os.close(handle)


def walk(world, route, max_ticks):
    start, destination = route["start_carla_m"], route["finish_carla_m"]
    library = world.get_blueprint_library()
    blueprint = min(library.filter("walker.pedestrian.*"), key=lambda entry: entry.id)
    pose = carla.Transform(carla.Location(start[0], start[1], start[2] + .2))
    walker = world.spawn_actor(blueprint, pose)
    controller = None
    started = False
    try:
        controller = world.spawn_actor(library.find("controller.ai.walker"), carla.Transform(), attach_to=walker)
        world.tick()
        controller.start()
        started = True
        controller.set_max_speed(1.35)
        controller.go_to_location(carla.Location(*destination))
        samples = []
        for tick in range(max_ticks):
            frame = world.tick()
            if tick % 10 and tick + 1 != max_ticks:
                continue
            location = xyz(walker.get_location())
            error = horizontal_distance(location, destination)
            samples.append({"frame": frame, "simulated_s": .05 * (tick + 1),
                            "xyz_m": location, "distance_to_goal_m": error})
            if error < 1.:
                break
        distance = sum(horizontal_distance(a["xyz_m"], b["xyz_m"])
                       for a, b in zip(samples[:-1], samples[1:], strict=True))
        final = samples[-1]
        return {"start_carla_m": start, "finish_carla_m": destination, "planned_crosswalk_gap_m": route["gap_m"],
                "planned_crosswalk_polygons": route["crosswalk_polygons"], "samples": samples,
                "elapsed_simulation_s": final["simulated_s"], "walked_horizontal_distance_m": distance,
                "goal_error_m": final["distance_to_goal_m"], "passed": distance > 5. and final["distance_to_goal_m"] < 1.}
    finally:
        if controller is not None:
            if started:
                controller.stop()
            controller.destroy()
        walker.destroy()


def probe(client, args, opendrive):
    report = {"scope": "Native walker-controller test in the isolated Yanghwa OpenDRIVE scene.",
              "opendrive_sha256": sha256(opendrive).hexdigest(),
              "walking_time_limit_s": .05 * args.max_walk_ticks}
    payload = args.nav.read_bytes()
    with navigation_cache(args.cache, payload) as (cached, handle):
        world = client.get_world()
        settings = world.get_settings()
        if not (settings.synchronous_mode and settings.no_rendering_mode
                and isclose(settings.fixed_delta_seconds or 0, .05, rel_tol=1e-5)):
            raise ValueError("Generate the isolated map in a separate process before probing it.")
        report["map"] = world.get_map().name
        report["required_nav_files"] = client.get_required_files("Nav", False)
        write_json(args.report, report)
        if not report["map"].endswith("/OpenDriveMap") or NAVIGATION_FILE not in report["required_nav_files"]:
            raise ValueError("The isolated OpenDriveMap must serve its navigation sidecar.")

        os.ftruncate(handle, 0)
        client.request_file(NAVIGATION_FILE)
        if cached.read_bytes() != payload:
            raise ValueError("The server navigation sidecar differs from the baked reference.")
        report["nav_sha256"] = sha256(payload).hexdigest()
        world.set_pedestrians_seed(19340)
        world.set_pedestrians_cross_factor(1.)
        world.tick()
        locations = [world.get_random_location_from_navigation() for _ in range(5)]
        report["native_nav_samples_m"] = [xyz(position) for position in locations if position is not None]
        bounds = json.loads(args.nav_bounds.read_text())
        lower, upper = bounds["lower_bound_m"], bounds["upper_bound_m"]
        covered = sum(lower[0] - 1 <= x <= upper[0] + 1 and lower[2] - 1 <= y <= upper[2] + 1
                      for x, y, _ in report["native_nav_samples_m"])
        report["native_samples_within_baked_bounds"] = covered
        write_json(args.report, report)
        if covered != 5:
            raise ValueError("Start a fresh CARLA client after map generation to sample the corridor navigation.")
        report.update(walk(world, json.loads(args.detour_report.read_text())["crosswalk_route"], args.max_walk_ticks))
        write_json(args.report, report)
        if not report["passed"]:
            raise SystemExit(2)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--opendrive", type=Path, required=True)
    parser.add_argument("--generate-only", action="store_true")
    parser.add_argument("--vertex-distance-m", type=float, default=2.)
    parser.add_argument("--junction-extra-width-m", type=float, default=.6)
    parser.add_argument("--smooth-junctions", action="store_true")
    parser.add_argument("--visible-mesh", action="store_true", help="Render the generated procedural road for sensor tests.")
    parser.add_argument("--nav", type=Path)
    parser.add_argument("--nav-bounds", type=Path)
    parser.add_argument("--detour-report", type=Path)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--max-walk-ticks", type=int, default=601,
                        help="Maximum 0.05-second walker ticks (default 601; success still requires <1 m residual).")
    args = parser.parse_args()
    if args.max_walk_ticks <= 0:
        parser.error("Choose a positive walking time limit in simulation ticks.")
    if (not isfinite(args.vertex_distance_m) or args.vertex_distance_m <= 0.
            or not isfinite(args.junction_extra_width_m) or args.junction_extra_width_m < 0.):
        parser.error("Choose a positive vertex distance and a nonnegative junction width extension.")
    if not args.generate_only and None in (args.nav, args.nav_bounds, args.detour_report, args.report):
        parser.error("Probing requires --nav, --nav-bounds, --detour-report, and --report.")
    if args.visible_mesh and not args.generate_only:
        parser.error("The visible mesh option applies only when generating an isolated map.")
    args.cache.mkdir(parents=True, exist_ok=True)
    client = carla.Client("127.0.0.1", args.port)
    client.set_timeout(45.)
    if not client.set_files_base_folder(str(args.cache.resolve())):
        raise ValueError(f"CARLA rejected the cache directory {args.cache}.")
    source = args.opendrive.read_bytes()
    if args.generate_only:
        generate_world(client, source, vertex_distance=args.vertex_distance_m,
                       extra_width=args.junction_extra_width_m, smooth_junctions=args.smooth_junctions,
                       mesh_visibility=args.visible_mesh)
    else:
        probe(client, args, source)


if __name__ == "__main__":
    main()
