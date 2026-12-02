"""Find crossing pairs of native CARLA lane paths in a single-junction fixture."""

import argparse
from hashlib import sha256
from math import acos, ceil, degrees
from pathlib import Path
import xml.etree.ElementTree as ET

import carla
import numpy as np
from shapely.geometry import LineString

from _output import write_json


def junction_paths(network, roads, junction):
    for connection in junction.findall("connection"):
        incoming = int(connection.get("incomingRoad"))
        connecting = int(connection.get("connectingRoad"))
        road = roads[connecting]
        successor = road.find("link/successor")
        if successor is None or successor.get("elementType") != "road":
            continue
        exit_road = int(successor.get("elementId"))
        length = float(road.get("length"))
        for link in connection.findall("laneLink"):
            before, within = int(link.get("from")), int(link.get("to"))
            lane = road.find(f"lanes/laneSection/right/lane[@id='{within}']")
            outbound = lane.find("link/successor") if lane is not None else None
            if outbound is None:
                continue
            after = int(outbound.get("id"))
            positions = []
            for station in np.linspace(.0005, length - .0005, max(2, ceil(length / .4) + 1)):
                wp = network.get_waypoint_xodr(connecting, within, float(station))
                if wp:
                    loc = wp.transform.location
                    positions.append((loc.x, loc.y, loc.z))
            if len(positions) >= 2:
                yield {"incoming_road": incoming, "approach_lane": before, "connector_road": connecting,
                       "connector_lane": within, "exit_road": exit_road, "exit_lane": after}, LineString(positions)


def points(geometry):
    if geometry.geom_type == "Point" and not geometry.is_empty:
        yield geometry
    elif geometry.geom_type in ("MultiPoint", "GeometryCollection"):
        for member in geometry.geoms:
            yield from points(member)


def direction_at(line, distance):
    start = line.interpolate(distance - 1.).coords[0][:2]
    finish = line.interpolate(distance + 1.).coords[0][:2]
    vector = np.subtract(finish, start)
    return vector / np.linalg.norm(vector)


def audit(path, ego_road, ego_lane):
    data = path.read_bytes()
    root = ET.fromstring(data)
    junction, = root.findall("junction")
    roads = {int(road.get("id")): road for road in root.findall("road")}
    network = carla.Map("MapoJunction", data.decode("utf-8"))
    routes = list(junction_paths(network, roads, junction))
    results = []
    for ego, ego_path in routes:
        if (ego["incoming_road"], ego["approach_lane"]) != (ego_road, ego_lane):
            continue
        for other, other_path in routes:
            if other["incoming_road"] == ego_road or other["exit_road"] == ego["exit_road"]:
                continue
            for point in points(ego_path.intersection(other_path)):
                a, b = ego_path.project(point), other_path.project(point)
                clearance = min(a, ego_path.length - a, b, other_path.length - b)
                vertical_gap = abs(ego_path.interpolate(a).z - other_path.interpolate(b).z)
                if clearance < 1.5 or vertical_gap > .25:
                    continue
                cosine = np.dot(direction_at(ego_path, a), direction_at(other_path, b))
                angle = degrees(acos(float(np.clip(cosine, -1, 1))))
                if 35. < angle < 145.:
                    results.append({"ego": ego, "crossing_actor": other, "xy_carla_m": [point.x, point.y],
                                    "minimum_distance_to_connector_edge_m": clearance, "vertical_gap_m": vertical_gap,
                                    "centerline_crossing_angle_deg": angle, "ego_connector_distance_m": a,
                                    "other_connector_distance_m": b})
    results.sort(key=lambda result: (abs(result["centerline_crossing_angle_deg"] - 90.),
                                     -result["minimum_distance_to_connector_edge_m"]))
    return {"fixture_sha256": sha256(data).hexdigest(), "junction_id": junction.get("id"),
            "lanes_sampled": len(routes), "candidate_conflicts": results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--opendrive", type=Path, required=True)
    parser.add_argument("--ego-road", type=int, required=True)
    parser.add_argument("--ego-lane", type=int, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    audit_report = audit(args.opendrive, args.ego_road, args.ego_lane)
    write_json(args.report, audit_report)
    print(f"Found {len(audit_report['candidate_conflicts'])} crossing lane-path pairs.")


if __name__ == "__main__":
    main()
