"""Convert selected Seoul boundary-spanning OSM roads and check native CARLA waypoint continuity."""

import argparse
from collections import defaultdict
import json
from pathlib import Path
import runpy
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


def candidates(archive_path, district_shapes):
    pairs = {frozenset(pair): pair for pair in BORDER_CASES}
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
                    if not 75 <= geometry.length <= 850:
                        continue
                    # Exclude cases whose endpoints do not establish passage between the two interiors.
                    for points in (road["xy_m"], road["xy_m"][::-1]):
                        if not all(district_shapes[name].contains(Point(xy))
                                   for name, xy in zip(pair, (points[0], points[-1]))):
                            continue
                        margins = [district_shapes[name].intersection(geometry).length for name in pair]
                        if min(margins) >= 20:
                            score = (road["tags"]["highway"] in ("motorway", "trunk", "service"),
                                     abs(geometry.length - 170.0), road["id"])
                            selected[pair].append((score, road))
                            break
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


def route_crossing(network, road, shapes, names):
    polyline = LineString(road["xy_m"])
    approaches = {}
    for distance in (3., polyline.length - 3.):
        point = polyline.interpolate(distance)
        starts = [network.get_waypoint(carla.Location(x=point.x, y=-point.y, z=z),
                                       lane_type=carla.LaneType.Driving)
                  for z in (0.1, 4.5, 9.)]
        for start in (item for item in starts if item is not None):
            initial = position(start)
            origin = next((name for name in names if shapes[name].contains(initial)), None)
            if origin is None:
                continue
            target = next(name for name in names if name != origin)
            if origin in approaches:
                continue
            ticks = 0
            step = 2.0
            waypoint = start
            for ticks in range(int(polyline.length / step) + 8):
                if shapes[target].contains(position(waypoint)) and shapes[target].boundary.distance(position(waypoint)) > 3.0:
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
    return approaches


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--boundaries", type=Path, required=True)
    parser.add_argument("--road-graph", type=Path, required=True)
    parser.add_argument("--netconvert", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    shapes = districts(args.boundaries)
    choices = candidates(args.road_graph, shapes)
    args.output.mkdir(parents=True, exist_ok=False)
    output = {"scope": "Static CARLA waypoint traversal in isolated OpenDRIVE maps; no physical rollout.", "cases": []}
    for index, names in enumerate(BORDER_CASES, start=1):
        result = {"districts": names, "eligible_source_ways": len(choices.get(names, [])), "status": "pending"}
        output["cases"].append(result)
        for rank, road in enumerate(choices.get(names, [])[:6], start=1):
            fixture = args.output / f"border-{index:02}-{rank}"
            fixture.mkdir()
            xodr, converter = BUILD["road_network"](
                osm_source(road), PILOT["DRIVING"], fixture, args.netconvert, None
            )
            network = carla.Map("SeoulDistrictLink", xodr.read_text(encoding="utf-8"))
            world_origin = network.transform_to_geolocation(carla.Location())
            if abs(world_origin.longitude - ORIGIN_LON) > 1e-6 or abs(world_origin.latitude - ORIGIN_LAT) > 1e-6:
                raise ValueError(f"Unexpected coordinate origin for {xodr}.")
            directions = route_crossing(network, road, shapes, names)
            if directions:
                result.update(status="static_waypoint_crossing_verified", osm_way=road["id"], converter=converter,
                              directions=directions, fixture=str(xodr.relative_to(args.output)))
                print(f"{names}: OSM {road['id']}, {len(directions)} verified direction(s)", flush=True)
                break
        if result["status"] == "pending":
            result["status"] = "no_verified_fixture"
        write_json(args.output / "district-link-report.json", output)
    with ZipFile(args.output / "seoul-native-border-fixtures.zip", "w", compression=ZIP_DEFLATED) as archive:
        archive.write(args.output / "district-link-report.json", "district-link-report.json")
        for case in output["cases"]:
            if "fixture" in case:
                archive.write(args.output / case["fixture"], case["fixture"])


if __name__ == "__main__":
    main()
