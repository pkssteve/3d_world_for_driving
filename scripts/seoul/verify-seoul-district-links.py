"""Convert selected Seoul boundary-spanning OSM roads and check native CARLA waypoint continuity."""

import argparse
from collections import defaultdict
import json
from pathlib import Path
import runpy
from subprocess import CalledProcessError
from time import time
import xml.etree.ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile

import carla
from pyproj import Transformer
from shapely.geometry import LineString, Point, shape
from shapely.ops import transform

from _district_geo import ORIGIN_LAT, ORIGIN_LON, PROJECTION
from _output import write_json


HERE = Path(__file__).resolve().parent
BUILD = runpy.run_path(str(HERE / "build-mapo.py"))
PILOT = runpy.run_path(str(HERE / "build-pilot.py"))
BORDER_CASES = (
    ("마포구", "서대문구"), ("서대문구", "은평구"), ("성동구", "동대문구"),
    ("서초구", "강남구"), ("송파구", "강동구"), ("구로구", "금천구"),
)


def districts(path):
    forward = Transformer.from_crs(4326, PROJECTION, always_xy=True)
    data = json.loads(path.read_text(encoding="utf-8"))
    return {item["properties"]["name"]: transform(forward.transform, shape(item["geometry"]))
            for item in data["features"]}


def candidates(archive_path, district_shapes, border_cases, max_way_length, direct_boundaries):
    minimum_length = 25. if direct_boundaries else 75.
    minimum_inside = 2. if direct_boundaries else 20.
    pairs = {frozenset(pair): pair for pair in border_cases}
    selected = defaultdict(list)
    with ZipFile(archive_path) as archive:
        name, = archive.namelist()
        with archive.open(name) as stream:
            for line in stream:
                road = json.loads(line)
                served = set(road["districts"])
                if len(served) < 2 or road["tags"].get("tunnel") not in (None, "no"):
                    continue
                for case, pair in pairs.items():
                    if not case <= served:
                        continue
                    geometry = LineString(road["xy_m"])
                    if not minimum_length <= geometry.length <= max_way_length:
                        continue
                    if direct_boundaries:
                        valid_crossing = geometry.intersects(direct_boundaries[case])
                    else:
                        endpoints = road["xy_m"][0], road["xy_m"][-1]
                        valid_crossing = any(
                            all(district_shapes[name].contains(Point(xy)) for name, xy in zip(pair, points))
                            for points in (endpoints, endpoints[::-1])
                        )
                    if not valid_crossing:
                        continue
                    margins = [district_shapes[name].intersection(geometry).length for name in pair]
                    if min(margins) >= minimum_inside:
                        score = (road["tags"]["highway"] in ("motorway", "trunk", "service"),
                                 abs(geometry.length - 170.0), road["id"])
                        selected[pair].append((score, road))
    return {case: [road for _, road in sorted(values, key=lambda value: value[0])]
            for case, values in selected.items()}


def osm_source(road):
    reverse = Transformer.from_crs(PROJECTION, 4326, always_xy=True)
    root = ET.Element("osm", version="0.6", generator="Seoul boundary road validation")
    unique = dict(zip(road["nodes"], road["xy_m"], strict=True))
    for identifier, (x, y) in sorted(unique.items()):
        lon, lat = reverse.transform(x, y)
        ET.SubElement(root, "node", id=str(identifier), lon=f"{lon:.9f}", lat=f"{lat:.9f}")
    way = ET.SubElement(root, "way", id=str(road["id"]))
    for identifier in road["nodes"]:
        ET.SubElement(way, "nd", ref=str(identifier))
    for key, value in road["tags"].items():
        ET.SubElement(way, "tag", k=key, v=value)
    return root


def position(waypoint):
    location = waypoint.transform.location
    return Point(location.x, -location.y)


def approach_distances(polyline, shapes, names, short_crossing):
    if not short_crossing:
        return 3., polyline.length - 3.
    distances = range(1, int(polyline.length))
    approaches = []
    for name in names:
        local = [distance for distance in distances if shapes[name].contains(polyline.interpolate(distance))]
        if local:
            approaches.extend((local[0], local[len(local) // 2], local[-1]))
    return list(dict.fromkeys(approaches))


def route_crossing(network, road, shapes, names, direct_boundary=None, requested_origins=None):
    polyline = LineString(road["xy_m"])
    short_crossing = direct_boundary is not None
    approaches = {}
    targets = set(names) if requested_origins is None else set(requested_origins)
    for distance in approach_distances(polyline, shapes, names, short_crossing):
        point = polyline.interpolate(distance)
        starts = [network.get_waypoint(carla.Location(x=point.x, y=-point.y, z=z),
                                       lane_type=carla.LaneType.Driving)
                  for z in (0.1, 4.5, 9.)]
        starts = [item for item in starts if item is not None]
        if requested_origins is not None:
            starts.extend(
                adjacent for item in tuple(starts) for adjacent in (item.get_left_lane(), item.get_right_lane())
                if adjacent is not None and adjacent.lane_type == carla.LaneType.Driving
            )
        for start in starts:
            initial = position(start)
            origin = next((name for name in names if shapes[name].contains(initial)), None)
            if origin not in targets or origin in approaches:
                continue
            target = next(name for name in names if name != origin)
            step = .5 if short_crossing else 2.
            safe_depth = .25 if short_crossing else 3.
            route_xy = [(initial.x, initial.y)]
            waypoint = start
            for ticks in range(int(polyline.length / step) + 8):
                current = position(waypoint)
                if ticks:
                    route_xy.append((current.x, current.y))
                if short_crossing and not any(shapes[name].covers(current) for name in names):
                    break
                if shapes[target].contains(current) and shapes[target].boundary.distance(current) > safe_depth:
                    if short_crossing and not LineString(route_xy).intersects(direct_boundary):
                        break
                    approaches[origin] = {
                        "target": target, "traversed_waypoint_distance_m": ticks * step,
                        "start_xy_m": [initial.x, initial.y],
                        "finish_xy_m": [position(waypoint).x, position(waypoint).y],
                    }
                    break
                successors = waypoint.next(step)
                if len(successors) != 1:
                    break
                waypoint = successors[0]
        if targets <= approaches.keys():
            break
    return approaches


def verified_directions(cases):
    links = defaultdict(set)
    for row in cases:
        if row["status"] == "static_waypoint_crossing_verified":
            links[frozenset(row["districts"])].update(row["directions"])
    return links


def reachable(origin, links):
    frontier = {origin}
    reached = set()
    while frontier:
        node = frontier.pop()
        if node in reached:
            continue
        reached.add(node)
        frontier.update(links[node] - reached)
    return reached


def connected_components(shapes, links, *, directed=False):
    outward = {name: set() for name in shapes}
    inward = {name: set() for name in shapes}
    for pair, origins in links.items():
        for origin in pair if not directed else origins:
            target, = pair - {origin}
            outward[origin].add(target)
            inward[target].add(origin)
    remaining = set(shapes)
    groups = []
    while remaining:
        origin = min(remaining)
        group = reachable(origin, outward)
        if directed:
            group &= reachable(origin, inward)
        remaining -= group
        groups.append(sorted(group))
    return sorted(groups, key=lambda group: (-len(group), group))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--boundaries", type=Path, required=True)
    parser.add_argument("--road-graph", type=Path, required=True)
    parser.add_argument("--netconvert", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--coverage", type=Path, help="Check all pairs crossing a shared OSM way.")
    parser.add_argument("--previous-report", type=Path, action="append", default=[],
                        help="Retain verified pairs and test the remainder. May be supplied more than once.")
    parser.add_argument("--short-direct-crossings", action="store_true",
                        help="Check shorter approaches where source ways intersect a shared district boundary.")
    parser.add_argument("--missing-directions", action="store_true",
                        help="Test origins still missing on completed direct crossings.")
    parser.add_argument("--end-epoch", type=int)
    args = parser.parse_args()

    shapes = districts(args.boundaries)
    previous = []
    for report_path in args.previous_report:
        previous.extend(
            row for row in json.loads(report_path.read_text())["cases"]
            if row["status"] == "static_waypoint_crossing_verified"
        )
    already_verified = verified_directions(previous)
    if args.missing_directions and not (args.short_direct_crossings and args.previous_report):
        parser.error("--missing-directions requires --short-direct-crossings and a previous report.")
    if args.coverage:
        coverage = json.loads(args.coverage.read_text())
        pairs = [tuple(row["districts"]) for row in coverage["same_osm_way_touching_multiple_districts"]]
    else:
        pairs = BORDER_CASES
    if any(not set(pair) <= shapes.keys() for pair in pairs):
        parser.error("A district in the coverage report is missing from the boundaries.")
    direct_boundaries = {}
    if args.short_direct_crossings:
        if not args.coverage:
            parser.error("--short-direct-crossings requires --coverage.")
        for a, b in pairs:
            shared = shapes[a].boundary.intersection(shapes[b].boundary)
            if shared.length > 0:
                direct_boundaries[frozenset((a, b))] = shared
    if args.missing_directions:
        pending = {pair: set(pair) - already_verified[frozenset(pair)] for pair in pairs
                   if frozenset(pair) in direct_boundaries and frozenset(pair) in already_verified
                   and len(already_verified[frozenset(pair)]) == 1}
    else:
        pending = {pair: None for pair in pairs if frozenset(pair) not in already_verified
                   and (not args.short_direct_crossings or frozenset(pair) in direct_boundaries)}
    new_pairs = list(pending)
    choices = candidates(args.road_graph, shapes, new_pairs, 2200. if args.coverage else 850., direct_boundaries)
    args.output.mkdir(parents=True, exist_ok=False)
    output = {"scope": "Static CARLA waypoint traversal in isolated OpenDRIVE maps.", "cases": []}
    if args.coverage or args.previous_report:
        output["earlier_verified_cases"] = previous
        output["shared_osm_way_pairs"] = len(pairs)
        output["additional_pairs"] = len(new_pairs)
    if args.short_direct_crossings:
        output["direct_boundary_pairs"] = len(direct_boundaries)
        output["shared_ways_without_a_direct_district_boundary"] = [
            pair for pair in pairs if frozenset(pair) not in direct_boundaries
        ]
    for index, names in enumerate(new_pairs, start=1):
        if args.end_epoch and time() + 5 >= args.end_epoch:
            break
        result = {"districts": names, "eligible_source_ways": len(choices.get(names, [])), "status": "pending"}
        if pending[names] is not None:
            result["requested_origins"] = sorted(pending[names])
        output["cases"].append(result)
        for rank, road in enumerate(choices.get(names, [])[:6], start=1):
            if args.end_epoch and time() + 5 >= args.end_epoch:
                result["status"] = "deadline_reached"
                break
            fixture = args.output / f"border-{index:02}-{rank}"
            fixture.mkdir()
            try:
                xodr, converter = BUILD["road_network"](
                    osm_source(road), PILOT["DRIVING"], fixture, args.netconvert, None
                )
            except CalledProcessError as exc:
                result.setdefault("conversion_errors", []).append({"osm_way": road["id"], "exit_code": exc.returncode})
                continue
            network = carla.Map("SeoulDistrictLink", xodr.read_text(encoding="utf-8"))
            world_origin = network.transform_to_geolocation(carla.Location())
            if abs(world_origin.longitude - ORIGIN_LON) > 1e-6 or abs(world_origin.latitude - ORIGIN_LAT) > 1e-6:
                raise ValueError(f"Unexpected coordinate origin for {xodr}.")
            directions = route_crossing(
                network, road, shapes, names, direct_boundaries.get(frozenset(names)), pending[names]
            )
            if directions:
                result.update(status="static_waypoint_crossing_verified", osm_way=road["id"], converter=converter,
                              directions=directions, fixture=str(xodr.relative_to(args.output)))
                print(f"{names}: OSM {road['id']}, {len(directions)} verified direction(s)", flush=True)
                break
        if result["status"] == "pending":
            result["status"] = "no_verified_fixture"
        write_json(args.output / "district-link-report.json", output)
    if args.coverage or args.previous_report:
        links = verified_directions([*previous, *output["cases"]])
        output["static_adjacency_components"] = connected_components(shapes, links)
        output["directed_adjacency_components"] = connected_components(shapes, links, directed=True)
        output["verified_pairs"] = len(links)
        output["verified_directions"] = sum(map(len, links.values()))
    write_json(args.output / "district-link-report.json", output)
    with ZipFile(args.output / "seoul-native-border-fixtures.zip", "w", compression=ZIP_DEFLATED) as archive:
        archive.write(args.output / "district-link-report.json", "district-link-report.json")
        for case in output["cases"]:
            if "fixture" in case:
                archive.write(args.output / case["fixture"], case["fixture"])


if __name__ == "__main__":
    main()
