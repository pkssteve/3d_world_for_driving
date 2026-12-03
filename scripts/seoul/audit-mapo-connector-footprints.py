"""Measure centered reference-vehicle footprints near the catalog's route connectors."""

import argparse
from collections import defaultdict
from functools import lru_cache
import gzip
from hashlib import sha256
import json
from math import ceil
from pathlib import Path
import xml.etree.ElementTree as ET

import carla
from shapely.geometry import Polygon
from shapely.ops import unary_union

from _mapo_route_occupancy import INTERVAL_M, LANE_BUFFER_M, ground_footprint
from _output import write_json


CONTEXT_M = 4.
POSE_STEP_M = .25
POSE_MARGIN_M = 1.
OUTSIDE_AREA_M2 = 1.e-5
MIN_RIBBON_STRIP_M = .0078125
# The same reference Model 3 box measured in CARLA during the Mangwon trials.
BODY_CENTER = (.029265079647302628, 2.1717845811508596e-05, .7358605265617371)
BODY_HALF_EXTENTS = (2.3958897590637207, 1.081725001335144, .7438300251960754)


def context_for_side(pieces, lengths, before):
    remaining = CONTEXT_M
    spans = []
    for piece in reversed(pieces) if before else pieces:
        length = lengths[piece[0]]
        distance = min(remaining, length)
        lo, hi = (length - distance, length) if before else (0., distance)
        spans.append((piece, lo, hi))
        remaining -= distance
        if remaining <= 1.e-7:
            break
    if before:
        spans.reverse()
    return tuple(spans), remaining


def collect_contexts(routes, lengths, junction_roads):
    covered = defaultdict(set)
    for index, row in enumerate(routes):
        path = [tuple(piece) for piece in row["road_lane_path"]]
        for i in range(1, len(path) - 1):
            if path[i][0] in junction_roads:
                approach, missing_approach = context_for_side(path[:i], lengths, before=True)
                departure, missing_departure = context_for_side(path[i + 1:], lengths, before=False)
                covered[approach, path[i], departure, missing_approach, missing_departure].add(index)
    return covered


def sampled_pose(network, key, distance, length):
    road, lane = key
    position = distance if lane < 0 else length - distance
    station = min(max(1.e-4, position), length - 1.e-4)
    waypoint = network.get_waypoint_xodr(road, lane, station)
    if waypoint is None:
        raise ValueError(f"No native waypoint at {road}/{lane}, station {station:.4f}m.")
    return waypoint.transform, waypoint.lane_width, station


def audit(data, routes, recover_strips=False):
    network = carla.Map("MapoConnectorFootprintAudit", data.decode("utf-8"))
    roads = {int(row.get("id")): row for row in ET.fromstring(data).findall("road")}
    lengths = {key: float(row.get("length")) for key, row in roads.items()}
    junction_roads = {key for key, row in roads.items() if row.get("junction") not in ("-1", None)}
    contexts = collect_contexts(routes, lengths, junction_roads)
    vehicle = carla.BoundingBox(carla.Location(*BODY_CENTER), carla.Vector3D(*BODY_HALF_EXTENTS))

    @lru_cache(maxsize=96)
    def pose(piece, distance):
        return sampled_pose(network, piece, distance, lengths[piece[0]])

    def cross_section(piece, position):
        transform, width, _ = pose(piece, position)
        center, lateral = transform.location, transform.get_right_vector()
        return ((center.x - lateral.x * width / 2, center.y - lateral.y * width / 2),
                (center.x + lateral.x * width / 2, center.y + lateral.y * width / 2))

    @lru_cache(maxsize=80)
    def lane_outline(piece, low, high):
        count = max(1, ceil((high - low) / INTERVAL_M))
        sections = [cross_section(piece, low + (high - low) * step / count) for step in range(count + 1)]
        left, right = zip(*sections)
        return Polygon(left + right[::-1])

    @lru_cache(maxsize=32)
    def recover_surface(piece, low, high):
        count = max(1, ceil((high - low) / INTERVAL_M))
        stations = [low + (high - low) * step / count for step in range(count + 1)]
        pending = list(zip(stations, stations[1:]))
        accepted, unresolved = [], []
        while pending:
            start, end = pending.pop()
            left0, right0 = cross_section(piece, start)
            left1, right1 = cross_section(piece, end)
            cell = Polygon((left0, left1, right1, right0))
            if cell.is_valid and cell.area > 1.e-9:
                accepted.append(cell)
            elif end - start > MIN_RIBBON_STRIP_M:
                middle = (start + end) / 2.
                pending.extend(((start, middle), (middle, end)))
            else:
                unresolved.append((start, end))
        return unary_union(accepted), len(accepted), sorted(unresolved)

    results = []
    for key, route_indices in contexts.items():
        approach, middle, departure, missing_approach, missing_departure = key
        connector = middle, 0., lengths[middle[0]]
        record = {"approach": approach, "connector": middle, "departure": departure,
                  "route_indices": sorted(route_indices)}
        if max(missing_approach, missing_departure) > 1.e-6:
            results.append({**record, "unmeasured_cause":"route_boundary", "missing_context_m":[missing_approach, missing_departure]})
            continue
        windows = [*approach, connector, *departure]
        outlines = [lane_outline(*window) for window in windows]
        invalid = [index for index, ribbon in enumerate(outlines) if not ribbon.is_valid or ribbon.is_empty]
        if invalid and recover_strips:
            strip_audit = []
            for index in invalid:
                window = windows[index]
                support, accepted, unresolved = recover_surface(*window)
                outlines[index] = support
                strip_audit.append({"window": window, "valid_cells": accepted, "unresolved_stations_m": unresolved})
            record["strip_recovery"] = strip_audit
            invalid = [index for index, row in zip(invalid, strip_audit)
                       if row["unresolved_stations_m"] or outlines[index].is_empty]
        if invalid:
            results.append({**record, "unmeasured_cause":"invalid_or_self_intersecting_ribbon",
                            "ribbons":[windows[index] for index in invalid]})
            continue
        lane_surface = unary_union(outlines).buffer(LANE_BUFFER_M)
        probes = []
        for label, window in (("approach", approach[-1]), ("connector", connector), ("departure", departure[0])):
            piece, low, high = window
            if label == "approach":
                low = max(low, high - POSE_MARGIN_M)
            elif label == "departure":
                high = min(high, low + POSE_MARGIN_M)
            count = max(1, ceil((high - low) / POSE_STEP_M))
            for step in range(count + 1):
                transform, lane_width, station = pose(piece, low + (high - low) * step / count)
                outside = ground_footprint(transform, vehicle).difference(lane_surface).area
                probes.append((outside, label, piece, station, lane_width))
        worst = max(probes, key=lambda item: item[0])
        results.append({**record, "tests":len(probes), "outside_poses":sum(row[0] > OUTSIDE_AREA_M2 for row in probes),
                        "max_outside_area_m2":worst[0], "worst_segment":worst[1], "worst_lane":worst[2],
                        "worst_s_m":worst[3], "worst_lane_width_m":worst[4]})
    measured = [row for row in results if "tests" in row]
    outside = [row for row in measured if row["outside_poses"]]
    unmeasured_routes = {idx for row in results if "tests" not in row for idx in row["route_indices"]}
    outside_routes = {idx for row in outside for idx in row["route_indices"]}
    routes_with_context = {idx for row in results for idx in row["route_indices"]}
    return {"fixture_sha256":sha256(data).hexdigest(), "scope":"Centered static poses at native connectors and adjoining end sections.",
            "route_count":len(routes), "route_count_without_connector_context":len(routes) - len(routes_with_context),
            "route_count_with_all_sampled_connectors_measured_inside":len(routes_with_context - unmeasured_routes - outside_routes),
            "route_count_with_outside_poses":len(outside_routes), "route_count_with_unmeasured_contexts":len(unmeasured_routes),
            "connector_contexts":len(results), "measured_contexts":len(measured), "contexts_with_outside_poses":len(outside),
            "pose_count":sum(row["tests"] for row in measured), "outside_poses":sum(row["outside_poses"] for row in measured),
            "max_outside_area_m2":max((row["max_outside_area_m2"] for row in measured), default=None),
            "context_m_each_side":CONTEXT_M, "body_lateral_width_m":2 * BODY_HALF_EXTENTS[1],
            "sample_spacing_m":POSE_STEP_M, "footprint_margin_beyond_connector_m":POSE_MARGIN_M,
            "ribbon_sample_spacing_m":INTERVAL_M, "ribbon_buffer_m":LANE_BUFFER_M, "outside_threshold_m2":OUTSIDE_AREA_M2,
            "contexts":sorted(results, key=lambda row: (row["connector"], row["approach"], row["departure"]))}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("opendrive", "catalog", "output"):
        parser.add_argument(f"--{flag}", type=Path, required=True)
    parser.add_argument("--recover-invalid-ribbon-strips", action="store_true",
                        help="Try valid subdivided source cross sections where a ribbon self-intersects.")
    args = parser.parse_args()
    if args.output.exists():
        raise FileExistsError("Use a new connector footprint output path.")
    data = args.opendrive.read_bytes()
    if args.opendrive.suffix == ".gz":
        data = gzip.decompress(data)
    catalog = json.loads(args.catalog.read_text())
    report = audit(data, catalog["lane_connected_routes"], args.recover_invalid_ribbon_strips)
    if args.output.suffix == ".gz":
        payload = (json.dumps(report, ensure_ascii=False, separators=(",", ":")) + "\n").encode()
        args.output.write_bytes(gzip.compress(payload, mtime=0))
    else:
        write_json(args.output, report)


if __name__ == "__main__":
    main()
