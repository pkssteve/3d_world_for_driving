"""Locate public straight-through signal groups against selected OpenDRIVE approach lanes."""

import argparse
from collections import defaultdict
import csv
from hashlib import sha256
import json
from math import atan2, degrees, hypot
from pathlib import Path

import carla
from pyproj import Transformer
from shapely.geometry import LineString, Point

from _district_geo import PROJECTION
from _mapo_runtime import road_lengths
from _output import write_json


OCTANTS = ("ET", "NE", "NT", "NW", "WT", "SW", "ST", "SE")


def read_rows(path, wanted):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            if row["ITST_ID"] in wanted:
                yield row


def point_on_axis(network, road, lane, s):
    location = network.get_waypoint_xodr(road, lane, s).transform.location
    return (location.x, -location.y)


def candidates(city_crossroad, city_maneuvers, city_nodes, approach, projection):
    center = projection.transform(float(city_crossroad["MAP_CTPT_INT_LOT"]), float(city_crossroad["MAP_CTPT_INT_LAT"]))
    result = []
    for row in city_maneuvers:
        lane = row["LANE_ID"]
        movement = row["SIGNL_PERM_MUVR_NM"]
        if movement not in ("maneuverStraightAllowed", "maneuverStraightAllowedd"):
            continue
        coordinates = sorted(city_nodes.get(lane, ()))
        if len(coordinates) < 2:
            continue
        _, x, y = coordinates[0]
        candidate = Point(center[0] + x, center[1] + y)
        along = approach.project(candidate)
        if along < 1. or along > approach.length - 1.:
            continue
        toward_center = degrees(atan2(-y, -x))
        first_leg = next((degrees(atan2(qy - y, qx - x)) for _, qx, qy in coordinates[1:]
                          if hypot(qx - x, qy - y) > 2.), None)
        a, b = approach.interpolate(along - .5), approach.interpolate(along + .5)
        intended_direction = degrees(atan2(b.y - a.y, b.x - a.x))
        difference = abs((toward_center - intended_direction + 180.) % 360. - 180.)
        sector = OCTANTS[round(degrees(atan2(y, x)) / 45.) % len(OCTANTS)]
        result.append({"catalog_ingress_lane": lane, "catalog_departure_lane": row["LANE_CNNC_ID"],
                       "catalog_signal_group_code": row["SIGNLGROUP_CD"], "approach_sector_from_offsets": sector,
                       "city_anchor_xy_offset_m": [x, y], "city_anchor_to_expected_lane_m": approach.distance(candidate),
                       "city_radial_versus_open_drive_heading_deg": difference,
                       "city_first_leg_heading_deg": first_leg, "opendrive_heading_deg": intended_direction})
    return sorted(result, key=lambda row: (row["city_anchor_to_expected_lane_m"],
                                            row["city_radial_versus_open_drive_heading_deg"]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture", type=Path, required=True)
    parser.add_argument("--route", type=Path, required=True)
    parser.add_argument("--crossroads", type=Path, required=True)
    parser.add_argument("--signal-connections", type=Path, required=True)
    parser.add_argument("--nodes", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    route = json.loads(args.route.read_text())
    source = args.fixture.read_bytes()
    checksum = sha256(source).hexdigest()
    if route["fixture_sha256"] != checksum:
        raise ValueError("City approach joins require the recorded source fixture.")
    network = carla.Map("MapoCits", source.decode())
    lengths = road_lengths(network)
    wanted = {stop["public_id"] for stop in route["stops"]}
    centers = {row["ITST_ID"]: row for row in read_rows(args.crossroads, wanted)}
    movements = defaultdict(list)
    nodes = defaultdict(lambda: defaultdict(list))
    for row in read_rows(args.signal_connections, wanted):
        movements[row["ITST_ID"]].append(row)
    for row in read_rows(args.nodes, wanted):
        nodes[row["ITST_ID"]][row["LANE_ID"]].append((float(row["NODE_ORDR"]),
                          float(row["OFST_XAXS_CRDNT"]) / 100., float(row["OFST_YAXS_CRDNT"]) / 100.))
    projection = Transformer.from_crs(4326, PROJECTION, always_xy=True)
    results = []
    for stop in route["stops"]:
        road, lane, identity = stop["road_id"], stop["lane_id"], stop["public_id"]
        if lane >= 0:
            raise ValueError("This approach audit requires a lane traveling in increasing s.")
        length_m = lengths[road]
        native = LineString([point_on_axis(network, road, lane, length_m * index / 100. * .9999) for index in range(101)])
        ranked = candidates(centers[identity], movements[identity], nodes[identity], native, projection)
        close = [row for row in ranked if row["city_anchor_to_expected_lane_m"] <= 6.
                 and row["city_radial_versus_open_drive_heading_deg"] <= 25.]
        groups = {row["catalog_signal_group_code"] for row in close}
        sectors = {row["approach_sector_from_offsets"] for row in close}
        selected_group = next(iter(groups)) if len(groups) == 1 else None
        sector = next(iter(sectors)) if selected_group is not None and len(sectors) == 1 else None
        results.append({**stop, "public_name": centers[identity]["ITST_NM"], "qualified_group_code": selected_group,
                        "qualified_ingress_sector": sector, "spat_straight_status_field": f"{sector}_STSG_STAT_NM" if sector else None,
                        "close_public_movements": close, "all_spatial_candidates": ranked})
    write_json(args.report, {"fixture_sha256": checksum, "reference": "Seoul T-DATA C-ITS MAP, BY",
              "approaches": results, "max_lane_center_offset_m": 6., "max_heading_difference_deg": 25.})


if __name__ == "__main__":
    main()
