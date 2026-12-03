"""Cross-check the district's directed lane links and official Seoul C-ITS intersections."""

import argparse
from collections import Counter, defaultdict
import csv
from dataclasses import dataclass
from hashlib import sha256
from math import dist
from pathlib import Path

from pyproj import Transformer
from shapely import Point

from _district_geo import PROJECTION, local_boundary
from _opendrive_io import opendrive_elements
from _output import write_json


@dataclass
class Road:
    junction: str
    xy_at_start: tuple[float, float]
    length: float
    links: dict
    lanes: dict


def digest(path):
    checksum = sha256()
    with path.open("rb") as stream:
        while block := stream.read(1024 * 1024):
            checksum.update(block)
    return checksum.hexdigest()


def rows(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        yield from csv.DictReader(stream)


def read_network(path):
    roads, junctions, controllers, signal_roads = {}, {}, {}, {}
    for element in opendrive_elements(path):
        identity = element.get("id")
        if element.tag == "road":
            sections = element.findall("lanes/laneSection")
            if len(sections) != 1:
                raise ValueError("This district audit needs one lane section per road.")
            geometry = element.find("planView/geometry")
            if geometry is None:
                raise ValueError("The road has no plan-view geometry.")
            lanes = {int(lane.get("id")): (lane.get("type"), {link.tag: int(link.get("id"))
                     for link in lane.findall("link/*")}) for lane in sections[0].findall("*/lane")}
            roads[identity] = Road(element.get("junction"), (float(geometry.get("x")), float(geometry.get("y"))),
                float(element.get("length")), {row.tag: (row.get("elementType"), row.get("elementId"),
                       row.get("contactPoint")) for row in element.findall("link/*")}, lanes)
            for signal in element.findall("signals/signal"):
                signal_id = signal.get("id")
                if signal_id in signal_roads:
                    raise ValueError(f"The OpenDRIVE signal ID {signal_id} is duplicated.")
                signal_roads[signal_id] = identity
        elif element.tag == "junction":
            connections = [(row.get("incomingRoad"), row.get("connectingRoad"), row.get("contactPoint"),
                [(int(lane.get("from")), int(lane.get("to"))) for lane in row.findall("laneLink")])
                for row in element.findall("connection")]
            junctions[identity] = ([row.get("id") for row in element.findall("controller")], connections)
        elif element.tag == "controller":
            controllers[identity] = [row.get("signalId") for row in element.findall("control")]
    return roads, junctions, controllers, signal_roads


def lane_link(roads, junction, incoming, connector, entry, from_lane, internal_lane):
    connection = roads.get(connector)
    approach = roads.get(incoming)
    if connection is None or approach is None or connection.junction != junction:
        return "unresolved_roads", None
    # A negative-ID lane travels forward along increasing OpenDRIVE s.
    if not from_lane or not internal_lane or entry != ("start" if internal_lane < 0 else "end"):
        return "inconsistent_lane_direction", None
    incoming_side = "successor" if from_lane < 0 else "predecessor"
    backwards, forward = ("predecessor", "successor") if internal_lane < 0 else ("successor", "predecessor")
    expected_contact = "end" if from_lane < 0 else "start"
    if (approach.links.get(incoming_side, ())[:2] != ("junction", junction)
            or connection.links.get(backwards) != ("road", incoming, expected_contact)):
        return "inconsistent_approach", None
    if from_lane not in approach.lanes or internal_lane not in connection.lanes:
        return "unresolved_lane_ids", None
    source_type = approach.lanes[from_lane][0]
    connector_type, lane_references = connection.lanes[internal_lane]
    exit_link = connection.links.get(forward, (None, None, None))
    kind, outgoing, contact = exit_link
    departure = roads.get(outgoing)
    departure_lane = lane_references.get(forward)
    if kind != "road" or departure is None or departure_lane not in departure.lanes:
        return "unresolved_departure", None
    if (not departure_lane or contact != ("start" if departure_lane < 0 else "end")
            or lane_references.get(backwards) != from_lane):
        return "inconsistent_departure", None
    if {source_type, connector_type, departure.lanes[departure_lane][0]} != {"driving"}:
        return "linked_other_lane_types", None
    return "linked_driving_lanes", (incoming, from_lane, connector, internal_lane, outgoing, departure_lane)


def city_counts(paths):
    crossroad, lanes, signal_connections = paths
    city = {}
    for row in rows(crossroad):
        identity = row["ITST_ID"]
        latitude, longitude = row["MAP_CTPT_INT_LAT"], row["MAP_CTPT_INT_LOT"]
        if latitude and longitude:
            city[identity] = {"name": row["ITST_NM"], "lon_lat": [float(longitude), float(latitude)],
                              "registration_time": row["REG_DT"]}
    lane_counts, connection_counts = Counter(), defaultdict(Counter)
    for row in rows(lanes):
        lane_counts[row["ITST_ID"]] += 1
    for row in rows(signal_connections):
        connection_counts[row["ITST_ID"]][row["SIGNL_PERM_MUVR_NM"]] += 1
    return city, lane_counts, connection_counts


def audit(opendrive, boundary, city_paths, max_distance, min_margin):
    roads, junctions, controllers, signal_roads = read_network(opendrive)
    city, lane_counts, connection_counts = city_counts(city_paths)
    projection = Transformer.from_crs(4326, PROJECTION, always_xy=True)
    area = local_boundary(boundary)
    public_xy = {identity: projection.transform(*row["lon_lat"]) for identity, row in city.items()}
    in_mapo = {identity for identity, xy in public_xy.items() if area.covers(Point(*xy))}
    outcomes, driving, controlled = Counter(), defaultdict(list), []
    controls = set()
    for identity, (linked_controllers, connections) in junctions.items():
        for incoming, connector, entry, links in connections:
            for from_lane, internal_lane in links:
                outcome, row = lane_link(roads, identity, incoming, connector, entry, from_lane, internal_lane)
                outcomes[outcome] += 1
                if row is not None and linked_controllers:
                    driving[identity].append(row)
        if not linked_controllers:
            continue
        signals = {key for controller in linked_controllers for key in controllers[controller]}
        controls.update(linked_controllers)
        through_roads = {connector for _, connector, entry, _ in connections if entry == "start"}
        if not through_roads:
            raise ValueError(f"Controlled junction {identity} has no start-contact connector geometry.")
        starts = [roads[connector].xy_at_start for connector in sorted(through_roads)]
        center = [sum(axis) / len(axis) for axis in zip(*starts)]
        distances = sorted((dist(center, coordinates), itst_id) for itst_id, coordinates in public_xy.items())[:2]
        nearest = [{"intersection_id": key, "distance_m": round(distance, 3), **city[key],
                    "catalog_lane_rows": lane_counts[key],
                    "catalog_signal_connections_by_movement": dict(connection_counts[key])} for distance, key in distances]
        match = (distances[0][0] <= max_distance and distances[1][0] - distances[0][0] >= min_margin
                 and distances[0][1] in in_mapo and area.covers(Point(*center)))
        controlled.append({"junction_id": identity, "controller_ids": linked_controllers, "center_xy_m": center,
                           "signal_definition_count": len(signals), "resolved_signal_definitions": len(signals & signal_roads.keys()),
                           "directed_driving_maneuvers": len(driving[identity]), "nearest_public_crossroads": nearest,
                           "unique_nearby_candidate": match})

    candidate_counts = Counter(row["nearest_public_crossroads"][0]["intersection_id"] for row in controlled
                               if row["unique_nearby_candidate"])
    candidates = {}
    for row in controlled:
        candidate_id = row["nearest_public_crossroads"][0]["intersection_id"]
        row["one_to_one_spatial_candidate"] = row["unique_nearby_candidate"] and candidate_counts[candidate_id] == 1
        if row["one_to_one_spatial_candidate"]:
            candidates[row["junction_id"]] = candidate_id
    entries = defaultdict(list)
    for identity in candidates:
        for row in driving[identity]:
            entries[row[:2]].append((identity, row))
    serial_lanes = []
    for first in candidates:
        for row in driving[first]:
            key = row[-2:]
            for second, following_maneuver in entries.get(key, ()):
                if first != second:
                    serial_lanes.append({"junction_ids": [first, second],
                        "nearby_cits_ids": [candidates[first], candidates[second]], "shared_road_length_m": roads[key[0]].length,
                        "road_lane_path": [[int(road), lane] for road, lane in (
                            row[:2], row[2:4], key, following_maneuver[2:4], following_maneuver[4:])]})
    pairs = {tuple(row["junction_ids"]) for row in serial_lanes}
    return {"scope": "Offline OpenDRIVE link and C-ITS center proximity audit. Municipal program identity requires additional evidence.",
            "source_sha256": {str(path.name): digest(path) for path in [opendrive, boundary, *city_paths]},
            "district_roads": len(roads), "district_junctions": len(junctions), "source_controllers": len(controllers),
            "linked_controllers": len(controls), "controlled_junction_count": len(controlled),
            "directed_lane_link_result_counts": dict(outcomes), "catalog_located_crossroads": len(city),
            "catalog_crossroads_inside_mapo": len(in_mapo), "one_to_one_spatial_candidates": len(candidates),
            "candidate_max_distance_m": max_distance, "candidate_min_second_nearest_margin_m": min_margin,
            "directed_serial_junction_pairs": len(pairs), "directed_serial_lane_combinations": len(serial_lanes),
            "junctions": sorted(controlled, key=lambda row: int(row["junction_id"])),
            "serial_lanes": serial_lanes}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--opendrive", type=Path, required=True)
    parser.add_argument("--boundary", type=Path, required=True)
    parser.add_argument("--crossroads", type=Path, required=True)
    parser.add_argument("--lanes", type=Path, required=True)
    parser.add_argument("--signal-connections", type=Path, required=True)
    parser.add_argument("--max-distance-m", type=float, default=12.)
    parser.add_argument("--min-margin-m", type=float, default=20.)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    result = audit(args.opendrive, args.boundary, [args.crossroads, args.lanes, args.signal_connections],
                   args.max_distance_m, args.min_margin_m)
    write_json(args.report, result)
    print(f"{result['one_to_one_spatial_candidates']} one-to-one candidates, "
          f"{result['directed_serial_junction_pairs']} directed serial junction pairs.")


if __name__ == "__main__":
    main()
