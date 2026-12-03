"""Cross-check the district's directed lane links and official Seoul C-ITS intersections."""

import argparse
from collections import Counter, defaultdict
import csv
from dataclasses import dataclass
from hashlib import sha256
from heapq import heappop, heappush
from itertools import count
import json
from math import dist, isfinite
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


def linked_candidate_routes(roads, driving, candidates, max_distance, allowed_movements=None):
    """Find the shortest source-lane itinerary between each pair of candidate controls."""
    outgoing = defaultdict(list)
    for junction, paths in driving.items():
        for path in paths:
            connector_length, departure_length = (roads[path[index]].length for index in (2, 4))
            outgoing[path[:2]].append((junction, connector_length + departure_length, path))

    def controlled(junction, path):
        return junction in candidates and (allowed_movements is None or path in allowed_movements[junction])

    def describe(origin, chain, length):
        junctions = [junction for junction, _ in chain]
        first = chain[0][1]
        steps = [first[:2]]
        for _, path in chain:
            steps.extend((path[2:4], path[4:]))
        return {"origin_junction_id": origin, "destination_junction_id": junctions[-1],
                "connected_junction_ids": junctions, "candidate_cits_ids": [candidates[junction]
                    for junction, path in chain if controlled(junction, path)],
                "distance_m_after_origin_approach_through_full_terminal_road": length,
                "road_lane_path": [[int(road), lane] for road, lane in steps]}

    routes = []
    for origin in sorted(candidates):
        queue, shortest, targets = [], {}, {}
        order = count()

        def enqueue(distance, target, chain):
            if distance <= max_distance and distance < shortest.get(target, float("inf")):
                shortest[target] = distance
                heappush(queue, (distance, next(order), target, chain))

        for path in driving[origin]:
            if not controlled(origin, path):
                continue
            distance = roads[path[2]].length + roads[path[4]].length
            enqueue(distance, path[4:], ((origin, path),))
        while queue:
            distance, _, node, chain = heappop(queue)
            if distance != shortest[node]:
                continue
            for junction, weight, path in outgoing.get(node, ()):
                step = distance + weight
                if step > max_distance:
                    continue
                extension = chain + ((junction, path),)
                if (junction != origin and controlled(junction, path)
                        and (junction not in targets or step < targets[junction][0])):
                    targets[junction] = (step, extension)
                enqueue(step, path[4:], extension)
        routes.extend(describe(origin, chain, distance) for distance, chain in targets.values())
    return sorted(routes, key=lambda route: (route["origin_junction_id"], route["destination_junction_id"]))


def supplement_routes(roads, driving, source_digest, supplement, inventory, approaches, max_distance):
    if (supplement["district_source_sha256"] != source_digest
            or supplement["overlay_fixture_sha256"] != inventory["fixture_sha256"]
            or approaches["fixture_sha256"] != inventory["source_sha256"]):
        raise ValueError("Use the exact district, supplemental signal inventory, and source straight-through audit.")
    public = {row["nearest_eligible_junction_id"]: row["intersection_id"] for row in inventory["public_intersections"]}
    lamps = {row["id"]: row for row in inventory["source_signals"]}
    associated = {}
    for group in inventory["junctions"]:
        identity = group["junction_id"]
        lanes = defaultdict(set)
        for lamp in (lamps[key] for key in group["signal_ids"]):
            for first, last in lamp["lane_validity"]:
                for lane in range(min(first, last), max(first, last) + 1):
                    if lane:
                        lanes[(str(lamp["road_id"]), lane)].add(lamp["published_signal_group"])
        associated[identity] = lanes
    if associated.keys() != public.keys() or len(public) != len(set(public.values())):
        raise ValueError("Supplemental junctions must have a unique public location and explicit allowed lanes.")
    allowed = defaultdict(set)
    for row in approaches["approaches"]:
        identity, group = row["junction_id"], row["qualified_group_code"]
        if identity in public and row["public_id"] == public[identity] and group is not None:
            movement = tuple(value for road, lane in row["path"] for value in (str(road), lane))
            if group in associated[identity].get(movement[:2], ()):
                allowed[identity].add(movement)
    for identity, lanes in associated.items():
        if set(lanes) != {path[:2] for path in allowed[identity]} or not allowed[identity] <= set(driving[identity]):
            raise ValueError(f"Junction {identity} has supplemental signal lanes without an original matched straight connection.")
    routes = linked_candidate_routes(roads, driving, public, max_distance, allowed)
    return {"scope": "Offline shortest directed routes whose counted signal crossings use the exact source-matched straight movement.",
            "new_public_signal_sites": len(public), "signal_lane_associations": sum(map(len, associated.values())),
            "source_matched_straight_movements": sum(map(len, allowed.values())),
            "overlay_fixture_sha256": inventory["fixture_sha256"], "route_limit_m": max_distance,
            "connected_directed_candidate_pairs": len(routes),
            "connected_routes_through_at_least_three_candidate_controls": sum(
                len(set(row["candidate_cits_ids"])) >= 3 for row in routes), "lane_connected_routes": routes}


def junction_center(roads, connections):
    connectors = {connector for _, connector, entry, _ in connections if entry == "start"}
    if not connectors:
        return None
    starts = [roads[connector].xy_at_start for connector in sorted(connectors)]
    return tuple(sum(axis) / len(axis) for axis in zip(*starts))


def public_coverage(roads, junctions, driving, in_mapo, public_xy, city, control_links, zone):
    centers = {}
    for junction, paths in driving.items():
        if len({item[0] for item in paths}) < 2:
            continue
        center = junction_center(roads, junctions[junction][1])
        if center and zone.covers(Point(*center)):
            centers[junction] = center
    controlled = [junction_center(roads, rows[1]) for rows in junctions.values() if rows[0]]
    controlled = [center for center in controlled if center is not None]
    results = []
    for identity in sorted(in_mapo):
        xy = public_xy[identity]
        closest = sorted((dist(xy, center), key) for key, center in centers.items())[:2]
        first, second = closest
        gap, junction = first
        count = sum(control_links[identity].values())
        modeled_distance = min((dist(xy, center) for center in controlled), default=float("inf"))
        geometry_match = (gap <= 6. and second[0] - gap >= 20. and modeled_distance > 30. and count >= 4
                          and not junctions[junction][0])
        results.append({"intersection_id": identity, "name": city[identity]["name"],
            "catalog_signal_connections": count, "nearest_eligible_junction_id": junction,
            "nearest_eligible_junction_center_distance_m": gap, "second_nearest_distance_m": second[0],
            "nearest_controller_distance_m": modeled_distance if controlled else None,
            "nearest_junction_has_source_controller": bool(junctions[junction][0]),
            "unbound_geometry_candidate": geometry_match})
    overlaps = Counter(row["nearest_eligible_junction_id"] for row in results if row["unbound_geometry_candidate"])
    for row in results:
        row["unique_unbound_geometry_candidate"] = (row["unbound_geometry_candidate"]
                                                      and overlaps[row["nearest_eligible_junction_id"]] == 1)
    return results


def audit(opendrive, boundary, city_paths, max_distance, min_margin, route_limit_m, audit_public_coverage,
          supplemental_data=None):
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
                if row is not None:
                    driving[identity].append(row)
        if not linked_controllers:
            continue
        signals = {key for controller in linked_controllers for key in controllers[controller]}
        controls.update(linked_controllers)
        center = junction_center(roads, connections)
        if center is None:
            raise ValueError(f"Controlled junction {identity} has no start-contact connector geometry.")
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
    result = {"scope": "Offline OpenDRIVE link and C-ITS center proximity audit. Municipal program identity requires additional evidence.",
            "source_sha256": {str(path.name): digest(path) for path in [opendrive, boundary, *city_paths]},
            "district_roads": len(roads), "district_junctions": len(junctions), "source_controllers": len(controllers),
            "linked_controllers": len(controls), "controlled_junction_count": len(controlled),
            "directed_lane_link_result_counts": dict(outcomes), "catalog_located_crossroads": len(city),
            "catalog_crossroads_inside_mapo": len(in_mapo), "one_to_one_spatial_candidates": len(candidates),
            "candidate_max_distance_m": max_distance, "candidate_min_second_nearest_margin_m": min_margin,
            "directed_serial_junction_pairs": len(pairs), "directed_serial_lane_combinations": len(serial_lanes),
            "junctions": sorted(controlled, key=lambda row: int(row["junction_id"])),
            "serial_lanes": serial_lanes}
    if route_limit_m is not None:
        routes = linked_candidate_routes(roads, driving, candidates, route_limit_m)
        result.update(route_limit_m=route_limit_m, connected_directed_candidate_pairs=len(routes),
                      connected_routes_through_at_least_three_candidate_controls=sum(
                          len(set(row["candidate_cits_ids"])) >= 3 for row in routes), lane_connected_routes=routes)
    if supplemental_data is not None:
        result["supplemental_signal_routes"] = supplement_routes(
            roads, driving, result["source_sha256"][opendrive.name], *supplemental_data, route_limit_m)
    if audit_public_coverage:
        uncovered = public_coverage(roads, junctions, driving, in_mapo, public_xy, city, connection_counts, area)
        result.update(public_coverage=uncovered, unique_unbound_geometry_candidates=sum(
                      row["unique_unbound_geometry_candidate"] for row in uncovered))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--opendrive", type=Path, required=True)
    parser.add_argument("--boundary", type=Path, required=True)
    parser.add_argument("--crossroads", type=Path, required=True)
    parser.add_argument("--lanes", type=Path, required=True)
    parser.add_argument("--signal-connections", type=Path, required=True)
    parser.add_argument("--max-distance-m", type=float, default=12.)
    parser.add_argument("--min-margin-m", type=float, default=20.)
    parser.add_argument("--route-limit-m", type=float, help="Audit lane routes between candidate controls up to this length.")
    parser.add_argument("--audit-public-coverage", action="store_true", help="Check the source's unbound public intersections.")
    parser.add_argument("--supplement-audit", type=Path, help="The reversible full-district signal supplement audit.")
    parser.add_argument("--supplement-inventory", type=Path, help="The source-matched native signal inventory of the supplement.")
    parser.add_argument("--supplement-approaches", type=Path, help="The approved original straight connections of the supplement.")
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    if args.route_limit_m is not None and (not isfinite(args.route_limit_m) or args.route_limit_m <= 0.):
        parser.error("Choose a positive route length limit.")
    supplemental = (args.supplement_audit, args.supplement_inventory, args.supplement_approaches)
    if any(supplemental) and (not all(supplemental) or args.route_limit_m is None):
        parser.error("Supplemental route checks require all three source files and a route length limit.")
    guidance = tuple(json.loads(path.read_text()) for path in supplemental) if args.supplement_audit else None
    result = audit(args.opendrive, args.boundary, [args.crossroads, args.lanes, args.signal_connections],
                   args.max_distance_m, args.min_margin_m, args.route_limit_m, args.audit_public_coverage, guidance)
    write_json(args.report, result)
    print(f"{result['one_to_one_spatial_candidates']} one-to-one candidates, "
          f"{result['directed_serial_junction_pairs']} directed serial junction pairs.")


if __name__ == "__main__":
    main()
