"""Compare official signal-group ingress lane anchors with native driving lanes."""

import argparse
from collections import defaultdict
from hashlib import sha256
import json
from math import atan2, degrees, hypot
from pathlib import Path
import xml.etree.ElementTree as ET

import carla
from pyproj import Transformer
from shapely.geometry import Point

from _district_geo import PROJECTION
from _mapo_cits import approach_centerline, read_rows
from _output import write_json


def approach_lanes(network, road, approach, public, lane_maps, connections, first_nodes, transform, inverse):
    identity = approach["public_id"]
    road_id, lane = approach["road_id"], approach["lane_id"]
    length = float(road.get("length"))
    sections = road.findall("lanes/laneSection")
    if len(sections) != 1 or lane >= 0:
        raise ValueError("Choose a source negative-ID approach with one lane section.")
    native = approach_centerline(network, road_id, lane, length)
    widths = {}
    for row in sections[0].findall("right/lane"):
        lane_id = int(row.get("id"))
        if row.get("type") == "driving":
            waypoint = network.get_waypoint_xodr(road_id, lane_id, length - .05)
            widths[lane_id] = waypoint.lane_width
    center = transform.transform(float(public["MAP_CTPT_INT_LOT"]), float(public["MAP_CTPT_INT_LAT"]))
    group = approach["qualified_group_code"]
    groups = {row["LANE_ID"] for row in connections if row["SIGNLGROUP_CD"] == group}
    assessed = []
    for candidate in sorted(groups, key=float):
        source_lane = lane_maps.get(candidate)
        node = first_nodes.get(candidate)
        if source_lane is None or node is None or source_lane["PERM_DRC_CD"] != "0" or source_lane["LANE_TYPE_CD"] != "0":
            continue
        _, x, y = node
        oriented = atan2(-y, -x)
        observation = Point(center[0] + x, center[1] + y)
        along = native.project(observation)
        point = native.interpolate(along)
        before = native.interpolate(max(along - .5, 0.))
        after = native.interpolate(min(along + .5, native.length))
        dx, dy = after.x - before.x, after.y - before.y
        norm = hypot(dx, dy)
        lateral = ((observation.x - point.x) * dy - (observation.y - point.y) * dx) / norm
        radial_error = abs((degrees(oriented - atan2(dy, dx)) + 180.) % 360. - 180.)
        distance = native.distance(observation)
        optional = 1. <= along <= native.length - 1.
        accepted = optional and distance <= 18. and radial_error <= 35.
        assessed.append({"lane_id": candidate, "catalog_permitted_maneuvers": source_lane["LANE_PERM_MUVR_CN"],
                         "position_lon_lat": list(inverse.transform(observation.x, observation.y)),
                         "signed_lateral_offset_m": lateral, "distance_to_native_approach_m": distance,
                         "radial_direction_difference_deg": radial_error, "within_approach_bounds": accepted})
    # Distinguish truly separate lateral anchors from coincident or nearly duplicate entries.
    positions = sorted(item["signed_lateral_offset_m"] for item in assessed if item["within_approach_bounds"])
    spacing = [b - a for a, b in zip(positions, positions[1:])]
    distinguishable = bool(positions) and all(value >= 1.4 for value in spacing)
    return {"public_id": identity, "public_name": approach["public_name"], "official_group": group,
            "road_id": road_id, "native_approach_lane": lane, "native_driving_lane_widths_m": widths,
            "catalog_ingress_lanes_with_signal_group": len(groups), "matched_catalog_lane_count": len(positions),
            "all_matched_anchors_spaced_at_least_1_4_m": distinguishable,
            "adjacent_matched_anchor_spacing_m": spacing, "catalog_anchors": assessed}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture", type=Path, required=True)
    parser.add_argument("--approach-audit", type=Path, required=True)
    parser.add_argument("--crossroads", type=Path, required=True)
    parser.add_argument("--lane-map", type=Path, required=True)
    parser.add_argument("--signal-connections", type=Path, required=True)
    parser.add_argument("--nodes", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    match = json.loads(args.approach_audit.read_text())
    original = args.fixture.read_bytes()
    checksum = sha256(original).hexdigest()
    if checksum != match["fixture_sha256"]:
        raise ValueError("Use the original fixture associated with the geometric approach audit.")
    qualified = [row for row in match["approaches"] if row["qualified_group_code"] is not None]
    ids = {row["public_id"] for row in qualified}
    catalog = {row["ITST_ID"]: row for row in read_rows(args.crossroads, ids)}
    lanes, connections, nodes = defaultdict(dict), defaultdict(list), defaultdict(dict)
    for row in read_rows(args.lane_map, ids):
        lanes[row["ITST_ID"]][row["LANE_ID"]] = row
    for row in read_rows(args.signal_connections, ids):
        connections[row["ITST_ID"]].append(row)
    for row in read_rows(args.nodes, ids):
        grouping = nodes[row["ITST_ID"]]
        key = row["LANE_ID"]
        node = (float(row["NODE_ORDR"]), float(row["OFST_XAXS_CRDNT"]) / 100., float(row["OFST_YAXS_CRDNT"]) / 100.)
        if key not in grouping or node[0] < grouping[key][0]:
            grouping[key] = node
    roads = {int(road.get("id")): road for road in ET.fromstring(original).findall("road")}
    network = carla.Map("MapoCitsIngress", original.decode())
    transform = Transformer.from_crs(4326, PROJECTION, always_xy=True)
    inverse = Transformer.from_crs(PROJECTION, 4326, always_xy=True)
    result = []
    for row in qualified:
        identity = row["public_id"]
        a = approach_lanes(network, roads[row["road_id"]], row, catalog[identity], lanes[identity], connections[identity],
                           nodes[identity], transform, inverse)
        result.append(a)
    write_json(args.report, {"scope": "Public motor-vehicle ingress lane anchors versus original modeled approach lanes.",
        "fixture_sha256": checksum, "source": "Seoul T-DATA C-ITS MAP tables, BY", "approaches": result,
        "total_catalog_group_lane_ids": sum(row["catalog_ingress_lanes_with_signal_group"] for row in result),
        "total_spatially_matched_catalog_anchors": sum(row["matched_catalog_lane_count"] for row in result),
        "total_modeled_ingress_driving_lanes": sum(len(row["native_driving_lane_widths_m"]) for row in result)})


if __name__ == "__main__":
    main()
