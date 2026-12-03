"""Build a short two-through-lane OpenDRIVE derivative from matched Seoul lane anchors."""

import argparse
from copy import deepcopy
from hashlib import sha256
import json
from math import cos, hypot, sin
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
import xml.etree.ElementTree as ET

import carla
from pyproj import Transformer
from shapely.geometry import Point

from _district_geo import PROJECTION
from _mapo_cits import approach_centerline, read_rows
from _mapo_runtime import linked_lane_plan
from _output import write_json


def signed_position(line, point):
    along = line.project(point)
    location = line.interpolate(along)
    before, after = line.interpolate(max(0., along - .5)), line.interpolate(min(line.length, along + .5))
    dx, dy = after.x - before.x, after.y - before.y
    return along, ((point.x - location.x) * dy - (point.y - location.y) * dx) / hypot(dx, dy)


def crop_line(road, begin, end):
    view = road.find("planView")
    geometry = next((row for row in view.findall("geometry") if row.find("line") is not None
                     and float(row.get("s")) <= begin and end <= float(row.get("s")) + float(row.get("length")) + 1.e-6), None)
    grades = road.findall("elevationProfile/elevation")
    if geometry is None or len(grades) != 1 or any(float(grades[0].get(key, "0")) != 0. for key in "bcd"):
        raise ValueError("This experiment only clips a straight window with a constant native height.")
    shift = begin - float(geometry.get("s"))
    heading = float(geometry.get("hdg"))
    start_x = float(geometry.get("x")) + shift * cos(heading)
    start_y = float(geometry.get("y")) + shift * sin(heading)
    geometry.attrib.update(x=f"{start_x:.10f}", y=f"{start_y:.10f}", s="0", length=f"{end - begin:.10f}")
    for row in list(view):
        if row is not geometry:
            view.remove(row)
    road.set("length", f"{end - begin:.10f}")


def coefficients(start, finish, span):
    difference = finish - start
    return {"a": str(start), "b": "0", "c": str(3 * difference / span ** 2), "d": str(-2 * difference / span ** 3)}


def widen(road, inner_offsets, outer_widths):
    lanes = road.find("lanes")
    sections = lanes.findall("laneSection")
    if len(sections) != 1 or lanes.find("laneOffset") is not None:
        raise ValueError("The derivative needs exactly one original lane section with no lateral shift.")
    right = sections[0].find("right")
    one, = right.findall("lane")
    if one.get("id") != "-1" or one.get("type") != "driving":
        raise ValueError("The derivative requires one existing native driving lane on each road.")
    span = float(road.get("length"))
    lane_offset = ET.Element("laneOffset", s="0", **coefficients(*inner_offsets, span))
    lanes.insert(0, lane_offset)
    new = deepcopy(one)
    new.set("id", "-2")
    for mark in new.findall("roadMark"):
        new.remove(mark)
    for link in new.findall("link/*"):
        link.set("id", "-2")
    width, = new.findall("width")
    width.attrib.update(coefficients(*outer_widths, span))
    right.append(new)
    return right


def lane_pairs(coverage, street, city_id, connection_rows, lane_rows, node_rows, center):
    source = next(row for row in coverage["approaches"] if row["public_id"] == city_id and row["road_id"] == street)
    group = source["official_group"]
    lanes = {row["LANE_ID"]: row for row in lane_rows}
    considered = {item["lane_id"]: item for item in source["catalog_anchors"] if item["within_approach_bounds"]}
    candidates = {}
    for link in connection_rows:
        origin, destination = link["LANE_ID"], link["LANE_CNNC_ID"]
        if (link["SIGNLGROUP_CD"] == group and link["SIGNL_PERM_MUVR_NM"] == "maneuverStraightAllowed"
                and origin in considered and lanes[destination]["PERM_DRC_CD"] == "1"):
            if origin in candidates and candidates[origin] != destination:
                raise ValueError("The selected source requires unambiguous straight lane pairs.")
            candidates[origin] = destination
    closest = sorted(candidates, key=lambda key: abs(considered[key]["signed_lateral_offset_m"]))[:2]
    if len(closest) != 2:
        raise ValueError("Two public straight lanes are required for the prototype.")
    closest.sort(key=lambda key: considered[key]["signed_lateral_offset_m"])
    wanted = set(closest) | {candidates[key] for key in closest}
    nodes = {}
    for row in node_rows:
        lane = row["LANE_ID"]
        if lane not in wanted:
            continue
        node = [float(row[name]) for name in ("NODE_ORDR", "OFST_XAXS_CRDNT", "OFST_YAXS_CRDNT")]
        if lane not in nodes or node[0] < nodes[lane][0]:
            nodes[lane] = node
    def point(lane):
        _, x, y = nodes[lane]
        return Point(center[0] + x / 100., center[1] + y / 100.)
    return group, [(left, candidates[left], point(left), point(candidates[left])) for left in closest]


def build(args):
    payload = args.fixture.read_bytes()
    inventory, coverage = (json.loads(path.read_text()) for path in (args.inventory, args.lane_coverage))
    if inventory["fixture_sha256"] != sha256(payload).hexdigest() or inventory["source_sha256"] != coverage["fixture_sha256"]:
        raise ValueError("Align the exact proposal and its original approach-anchor audit.")
    original = ET.fromstring(payload)
    network = carla.Map("BaseCitsLaneLink", payload.decode())
    incident, connector, departure = args.roads
    base = {int(road.get("id")): road for road in original.findall("road")}
    kept = {key: deepcopy(base[key]) for key in args.roads}
    approach, connect, exit_road = (kept[key] for key in args.roads)
    ids = {args.public_id}
    catalog, = list(read_rows(args.crossroads, ids))
    projection = Transformer.from_crs(4326, PROJECTION, always_xy=True)
    center = projection.transform(float(catalog["MAP_CTPT_INT_LOT"]), float(catalog["MAP_CTPT_INT_LAT"]))
    group_code, pairs = lane_pairs(coverage, incident, args.public_id, read_rows(args.signal_connections, ids),
                                  read_rows(args.lane_map, ids), read_rows(args.nodes, ids), center)
    lengths = {key: float(base[key].get("length")) for key in args.roads}
    paths = {key: approach_centerline(network, key, -1, lengths[key]) for key in (incident, departure)}
    source_xy = [signed_position(paths[incident], row[2]) for row in pairs]
    dest_xy = [signed_position(paths[departure], row[3]) for row in pairs]
    right_sizes = [2. * (positions[1][1] - positions[0][1]) - 3.2 for positions in (source_xy, dest_xy)]
    if not all(2.4 <= width <= 4.6 for width in right_sizes):
        raise ValueError("The public anchors do not support two similarly oriented adjacent lanes.")
    interval_start = lengths[incident] - args.approach_m
    if (interval_start < 0 or any(not interval_start < position[0] < lengths[incident] for position in source_xy)
            or any(not 0. < position[0] < args.departure_m for position in dest_xy)):
        raise ValueError("Each original catalogue point must lie in the selected geometric window.")
    crop_line(approach, interval_start, lengths[incident])
    crop_line(exit_road, 0., args.departure_m)
    directions = ((-source_xy[0][1],) * 2, (-source_xy[0][1], -dest_xy[0][1]), (-dest_xy[0][1],) * 2)
    native_right = ((right_sizes[0],) * 2, tuple(right_sizes), (right_sizes[1],) * 2)
    for road, offsets, widths in zip((approach, connect, exit_road), directions, native_right, strict=True):
        widen(road, offsets, widths)
        links = road.find("link")
        for link in list(links):
            if link.get("elementType") == "road" and int(link.get("elementId")) not in kept:
                links.remove(link)
    junction_id = connect.get("junction")
    junction = deepcopy(original.find(f"junction[@id='{junction_id}']"))
    connection, = [row for row in junction.findall("connection") if row.get("incomingRoad") == str(incident)
                   and row.get("connectingRoad") == str(connector)]
    lane_links = connection.findall("laneLink")
    if len(lane_links) != 1 or lane_links[0].attrib != {"from": "-1", "to": "-1"}:
        raise ValueError("The original straight connector must contain one verified inherited lane link.")
    for child in junction.findall("connection"):
        if child is not connection:
            junction.remove(child)
    ET.SubElement(connection, "laneLink", {"from": "-2", "to": "-2"})
    ctrl_ref, = junction.findall("controller")
    controller = deepcopy(original.find(f"controller[@id='{ctrl_ref.get('id')}']"))
    lamp, = approach.findall("signals/signal")
    lamp_id = lamp.get("id")
    lamp.set("s", approach.get("length"))
    lamp.set("t", str(directions[0][0] - 1.6))
    validity, = lamp.findall("validity")
    validity.attrib.update(fromLane="-2", toLane="-1")
    for control in controller.findall("control"):
        if control.get("signalId") != lamp_id:
            controller.remove(control)
    root = ET.Element("OpenDRIVE")
    root.extend([original.find("header"), approach, connect, exit_road, controller, junction])
    expanded = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    simulation = carla.Map("TwoCitsLanes", expanded.decode())
    lengths_after = {incident: args.approach_m, departure: args.departure_m}
    check_results = []
    for index, (before, after, before_point, after_point) in enumerate(pairs, start=1):
        lane = -index
        route = {"start": {"road_id": incident, "lane_id": lane, "s_m": args.approach_m - 20.},
                 "goal": {"road_id": departure, "lane_id": lane, "s_m": 18.},
                 "planner_road_lanes": [[key, lane] for key in args.roads]}
        _, _, links = linked_lane_plan(simulation, route)
        after_paths = {key: approach_centerline(simulation, key, lane, lengths_after[key]) for key in (incident, departure)}
        check_results.append({"public_from_lane": before, "public_to_lane": after, "model_lane": lane, "reference_route": route,
               "native_forward_links": links, "catalog_anchor_error_before_m": [paths[incident].distance(before_point), paths[departure].distance(after_point)],
               "catalog_anchor_error_after_m": [after_paths[incident].distance(before_point), after_paths[departure].distance(after_point)]})
    if max(value for result in check_results for value in result["catalog_anchor_error_after_m"]) > .2:
        raise ValueError("The derived axes exceed the original catalogue-anchor fit tolerance.")
    report = {"scope": "Short two-through-lane procedural test using two measured public centerline anchors at each end.",
              "attribution": "Seoul T-DATA C-ITS MAP, BY; original geometry from OpenStreetMap contributors, ODbL.",
              "source_sha256": inventory["fixture_sha256"], "fixture_sha256": sha256(expanded).hexdigest(),
              "junction_id": junction_id, "public_intersection_id": args.public_id, "signal_group_code": group_code,
              "road_ids": args.roads, "source_signals": [{"id": lamp_id, "road_id": incident, "lane_validity": [[-2, -1]],
                                                          "s_m": args.approach_m}],
              "retained_original_lane_width_m": 3.2, "second_lane_width_at_anchors_m": right_sizes,
              "public_native_lane_check": check_results}
    return expanded, report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture", type=Path, required=True)
    parser.add_argument("--inventory", type=Path, required=True)
    parser.add_argument("--lane-coverage", type=Path, required=True)
    parser.add_argument("--crossroads", type=Path, required=True)
    parser.add_argument("--lane-map", type=Path, required=True)
    parser.add_argument("--signal-connections", type=Path, required=True)
    parser.add_argument("--nodes", type=Path, required=True)
    parser.add_argument("--public-id", required=True)
    parser.add_argument("--roads", type=int, nargs=3, required=True, metavar=("APPROACH", "CONNECTOR", "DEPARTURE"))
    parser.add_argument("--approach-m", type=float, default=48.)
    parser.add_argument("--departure-m", type=float, default=50.)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists() or args.report.exists():
        raise FileExistsError("Choose a new derivative fixture and report path.")
    if args.approach_m <= 24. or args.departure_m <= 22.:
        parser.error("The retained road windows need room for the reference anchors.")
    payload, report = build(args)
    with NamedTemporaryFile("wb", dir=args.output.parent) as output:
        output.write(payload)
        output.flush()
        os.link(output.name, args.output)
    write_json(args.report, report)
    print("Built two source-matched through lanes and verified both native forward links.")


if __name__ == "__main__":
    main()
