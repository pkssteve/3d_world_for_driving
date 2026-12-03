"""Screen source-connected CARLA poses against both lane ribbons and road meshes."""

import argparse
from functools import lru_cache
import gzip
from hashlib import sha256
from itertools import product
from math import comb
from pathlib import Path
from runpy import run_path

import carla
import numpy as np
from shapely import STRtree, area, difference, distance, polygons, union_all
from shapely.geometry import box

from _mapo_route_occupancy import LANE_BUFFER_M, PlannedLaneOccupancy
from _mapo_runtime import road_lengths
from _output import write_json
from _tile_mesh import read_glb


@lru_cache
def bernstein(samples, degree):
    t = np.linspace(0., 1., samples)
    return np.column_stack([comb(degree, i) * t**i * (1. - t)**(degree - i) for i in range(degree + 1)])


def curve(controls, samples):
    degree = len(controls) - 1
    first = bernstein(samples, degree - 1) @ np.diff(controls, axis=0) * degree
    second = bernstein(samples, degree - 2) @ np.diff(controls, n=2, axis=0) * degree * (degree - 1)
    speed = np.linalg.norm(first, axis=1)
    if np.min(speed) < 1.e-6:
        return None, None, 0.
    curvature = np.abs(first[:, 0] * second[:, 1] - first[:, 1] * second[:, 0]) / speed**3
    return bernstein(samples, degree) @ controls, first / speed[:, None], 1. / max(1.e-12, np.max(curvature))


def body_footprints(points, headings, corners):
    lateral = np.column_stack((-headings[:, 1], headings[:, 0]))
    return polygons(points[:, None, :] + headings[:, None, :] * corners[:, :1] + lateral[:, None, :] * corners[:, 1:])


def mesh_support(paths, yaw_plane_bounds):
    surfaces = []
    for path in paths:
        vertices, faces = read_glb(path)["Road"]
        projected = polygons(vertices[faces][:, :, [0, 2]])
        nearby = STRtree(projected).query(yaw_plane_bounds, predicate="intersects")
        surfaces.extend(projected[nearby])
    if not surfaces:
        raise ValueError("The supplied Road tiles have no triangles near the source lanes.")
    return union_all(surfaces, grid_size=.001)


def endpoint(network, lane, station):
    waypoint = network.get_waypoint_xodr(*lane, station)
    if waypoint is None:
        raise ValueError(f"No source waypoint at road/lane {lane}, station {station}m.")
    point, heading = waypoint.transform.location, waypoint.transform.get_forward_vector()
    xy_heading = np.array([heading.x, heading.y])
    return np.array([point.x, point.y]), xy_heading / np.linalg.norm(xy_heading)


def screen_cubic(network, lanes, starts, ends, min_radius, zone, corners):
    best = None
    counts = {"examined": 0, "radius_qualified": 0, "inside_both": 0}
    fractions = np.linspace(.15, .74, 26)
    for start_s, end_s in product(starts, ends):
        start, forward = endpoint(network, lanes[0], start_s)
        end, onward = endpoint(network, lanes[-1], end_s)
        span = np.linalg.norm(end - start)
        for first, last in product(fractions, repeat=2):
            controls = np.array([start, start + span * first * forward, end - span * last * onward, end])
            counts["examined"] += 1
            points, headings, radius = curve(controls, 151)
            if radius < min_radius:
                continue
            counts["radius_qualified"] += 1
            footprint = body_footprints(points, headings, corners)
            outside = float(np.max(area(difference(footprint, zone))))
            counts["inside_both"] += int(outside <= 1.e-5)
            if best is None or outside < best[0]:
                best = outside, start_s, end_s, controls, forward, onward
    if best is None:
        raise ValueError("No cubic passed the sampled turning-radius gate.")
    return counts, best


def refine_quintic(controls, forward, onward, min_radius, zone, corners):
    for degree in (4, 5):
        interior = [i / degree * controls[i - 1] + (1. - i / degree) * controls[i] for i in range(1, degree)]
        controls = np.vstack((controls[0], interior, controls[-1]))
    start, end = controls[0], controls[-1]
    d0, d1 = np.linalg.norm(controls[1] - start), np.linalg.norm(controls[-2] - end)
    projection0 = forward[::-1] * [-1., 1.]
    projection1 = onward[::-1] * [-1., 1.]
    seed = np.array([0., 0., d0, d1, 0., 0., 0., 0.])
    lower = np.array([-.35, -.35, d0 * .45, d1 * .58, -1., -1., -1., -1.])
    upper = np.array([.35, .35, d0 * 1.65, d1 * 1.3, 1., 1., 1., 1.])
    screened = []

    def score(parameters):
        t0, t1, b0, b1, dx0, dy0, dx1, dy1 = parameters
        first, last = start + projection0 * t0, end + projection1 * t1
        points = np.array([first, first + forward * b0, controls[2] + [dx0, dy0],
                           controls[3] + [dx1, dy1], last - onward * b1, last])
        _, _, radius = curve(points, 801)
        radius_deficit = float(max(0., min_radius - radius))
        if radius_deficit > .5:
            screened.append((float("inf"), radius_deficit, points))
            return 10. + radius_deficit
        xy, headings, _ = curve(points, 73)
        outside = area(difference(body_footprints(xy, headings, corners), zone))
        worst = float(np.max(outside))
        screened.append((worst, radius_deficit, points))
        return worst + .15 * float(np.mean(outside)) + 2. * radius_deficit

    for attempt, offsets in enumerate(([0., 0.], [.12, -.10], [-.12, .10])):
        generator = np.random.default_rng(20261203 + attempt)
        current = seed.copy()
        current[:2] = offsets
        step = (upper - lower) / 8.
        before = len(screened)
        current_score = score(current)
        while len(screened) - before < 480 and np.max(step) > .0003:
            prior_score = current_score
            for key in generator.permutation(len(current)):
                for sign in (1., -1.):
                    trial = current.copy()
                    trial[key] = np.clip(trial[key] + sign * step[key], lower[key], upper[key])
                    if trial[key] == current[key] or len(screened) - before >= 480:
                        continue
                    result = score(trial)
                    if result < current_score:
                        current, current_score = trial, result
            if prior_score - current_score < 2.e-6:
                step /= 2.
    qualified = [record for record in screened if record[1] == 0.]
    return len(screened), len(qualified), sorted(qualified, key=lambda record: record[0])[:20]


def evaluate(controls, ribbon, road, zone, corners, min_radius):
    xy, headings, radius = curve(controls, 801)
    body = body_footprints(xy, headings, corners)
    outside = float(np.max(area(difference(body, zone))))
    boundary_margin = float(np.min(distance(body, zone.buffer(0).boundary))) if outside <= 1.e-5 else None
    return {"samples": len(xy), "min_sampled_radius_m": float(radius), "max_outside_both_m2": outside,
            "max_sample_step_m": float(np.max(np.linalg.norm(np.diff(xy, axis=0), axis=1))),
            "minimum_clearance_to_both_boundaries_m": boundary_margin,
            "max_outside_lane_m2": float(np.max(area(difference(body, ribbon)))),
            "max_outside_road_m2": float(np.max(area(difference(body, road)))),
            "control_points_carla_xy_m": controls.tolist(),
            "passes_both_surfaces_and_radius": bool(radius >= min_radius and outside <= 1.e-5)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--xodr", required=True, type=Path)
    parser.add_argument("--road-tile", required=True, type=Path, action="append")
    parser.add_argument("--lane", required=True, type=int, nargs=2, action="append", metavar=("ROAD", "LANE"))
    parser.add_argument("--entrance-s", required=True, type=float, nargs="+")
    parser.add_argument("--departure-s", required=True, type=float, nargs="+")
    parser.add_argument("--min-radius", type=float, default=5.)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    if len(args.lane) < 3 or args.min_radius <= 0.:
        parser.error("Give at least three ordered source lanes and a positive trial radius.")
    data = args.xodr.read_bytes()
    if args.xodr.suffix == ".gz":
        data = gzip.decompress(data)
    network = carla.Map("MapoConnectorCurveClearance", data.decode())
    lengths = road_lengths(network)
    for first, last in zip(args.lane, args.lane[1:]):
        end = lengths[first[0]] - .001 if first[1] < 0 else .001
        waypoint = network.get_waypoint_xodr(*first, end)
        if waypoint is None or not any((wp.road_id, wp.lane_id) == tuple(last) for wp in waypoint.next(.08)):
            raise ValueError(f"No exact native source transition from {first} to {last}.")
    ribbon = PlannedLaneOccupancy(network, args.lane).surface
    road = mesh_support(args.road_tile, box(*ribbon.bounds).buffer(2.))
    zone = ribbon.intersection(road, grid_size=.001)
    if zone.area <= 0.:
        raise ValueError("Source lanes and supplied Road surfaces do not overlap.")
    dimensions = run_path(str(Path(__file__).with_name("audit-mapo-connector-footprints.py")))
    cx, cy, _ = dimensions["BODY_CENTER"]
    length, width, _ = dimensions["BODY_HALF_EXTENTS"]
    corners = np.array([(cx - length, cy - width), (cx + length, cy - width),
                        (cx + length, cy + width), (cx - length, cy + width)])
    counts, (coarse, start, end, controls, forward, onward) = screen_cubic(
        network, args.lane, args.entrance_s, args.departure_s, args.min_radius, zone, corners
    )
    cubic = evaluate(controls, ribbon, road, zone, corners, args.min_radius)
    tried, qualified, finalists = refine_quintic(controls, forward, onward, args.min_radius, zone, corners)
    refined = [evaluate(record[2], ribbon, road, zone, corners, args.min_radius) for record in finalists]
    best = min(refined, key=lambda row: (row["max_outside_both_m2"],
                                       -(row["minimum_clearance_to_both_boundaries_m"] or 0.)), default=None)
    write_json(args.output, {"scope": "Static curve and body clearance. Radius is a trial parameter.",
                             "source_xodr_sha256": sha256(data).hexdigest(),
                             "road_tile_sha256": {p.name: sha256(p.read_bytes()).hexdigest() for p in args.road_tile},
                             "ordered_native_source_lanes": args.lane, "lane_boundary_buffer_m": LANE_BUFFER_M,
                             "min_required_radius_m": args.min_radius,
                             "cubic_coarse": {**counts, "best_max_outside_both_m2": coarse,
                                              "entrance_s_m": start, "departure_s_m": end},
                             "cubic_dense": cubic, "quintic_evaluated": tried, "quintic_radius_qualified": qualified,
                             "quintic_dense": best})


if __name__ == "__main__":
    main()
