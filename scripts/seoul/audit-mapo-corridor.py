"""Check CARLA maneuvers and poses along each direction of a Mapo-gu corridor."""

import argparse
from collections import Counter
import json
from pathlib import Path

import carla
import numpy as np
from agents.navigation.global_route_planner import GlobalRoutePlanner
from pyproj import Transformer
from shapely import intersects_xy

from _district_geo import local_boundary
from _output import write_json


def route_for(network, anchors, projection, spacing):
    project = Transformer.from_crs(4326, projection, always_xy=True)
    origin, destination = [carla.Location(x=x, y=-y, z=0.)
                           for x, y in (project.transform(*pair) for pair in anchors)]
    route = GlobalRoutePlanner(network, spacing).trace_route(origin, destination)
    if len(route) < 2 or any(option is None for _, option in route):
        raise ValueError("CARLA did not classify every waypoint in the corridor.")
    return route, origin, destination


def densify(coordinates, spacing):
    samples = [coordinates[:1]]
    for start, end in zip(coordinates[:-1], coordinates[1:], strict=True):
        count = int(np.ceil(np.linalg.norm(end - start) / spacing))
        if count:
            fraction = (np.arange(1, count + 1) / count)[:, None]
            samples.append(start + fraction * (end - start))
    return np.concatenate(samples)


def summarize(route, origin, destination, region, spacing):
    locations = [waypoint.transform.location for waypoint, _ in route]
    coordinates = np.asarray([(p.x, p.y, p.z) for p in locations])
    steps = np.linalg.norm(np.diff(coordinates, axis=0), axis=1)
    probes = densify(coordinates, spacing)
    inside = intersects_xy(region.buffer(.01), probes[:, 0], -probes[:, 1])
    return {"length_m": float(steps.sum()), "carla_waypoints": len(route),
            "largest_carla_waypoint_gap_m": float(steps.max()),
            "resampled_track_points": len(probes),
            "largest_resampled_gap_m": float(np.linalg.norm(np.diff(probes, axis=0), axis=1).max()),
            "resampled_track_points_outside_window": int((~inside).sum()),
            "first_waypoint_offset_m": locations[0].distance(origin),
            "last_waypoint_offset_m": locations[-1].distance(destination),
            "instructions": dict(Counter(option.name for _, option in route)),
            "resampled_track_xyz_m": probes.tolist()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scene", type=Path, required=True)
    parser.add_argument("--boundary", type=Path, required=True)
    parser.add_argument("--window", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--spacing-m", type=float, default=2.5)
    parser.add_argument("--max-anchor-offset-m", type=float, default=30.)
    args = parser.parse_args()
    if not .5 <= args.spacing_m <= 10 or args.max_anchor_offset_m <= 0:
        parser.error("Use a sampling step of 0.5 to 10 meters and a positive anchor offset.")

    manifest = json.loads((args.scene / "manifest.json").read_text())
    config = json.loads(args.window.read_text())["properties"]
    region = local_boundary(args.boundary, args.window)
    network = carla.Map(manifest["map"], (args.scene / manifest["opendrive"]).read_text())
    start, finish = config["anchor_lon_lat"]
    results = []
    for anchors in ((start, finish), (finish, start)):
        route, origin, destination = route_for(network, anchors, manifest["projection"], args.spacing_m)
        statistics = summarize(route, origin, destination, region, args.spacing_m)
        statistics["passed"] = (statistics["resampled_track_points_outside_window"] == 0
                                and statistics["length_m"] >= origin.distance(destination)*.95
                                and statistics["first_waypoint_offset_m"] <= args.max_anchor_offset_m
                                and statistics["last_waypoint_offset_m"] <= args.max_anchor_offset_m)
        results.append(statistics)
        print({name: value for name, value in statistics.items() if name != "resampled_track_xyz_m"})
    passed = all(row["passed"] for row in results)
    write_json(args.report, {"corridor": config["name"], "sampling_spacing_m": args.spacing_m,
                             "passed": passed, "routes": results})
    if not passed:
        raise ValueError("A planned corridor direction failed the geometry or anchor check.")


if __name__ == "__main__":
    main()
