"""Check XML-planned routes against native CARLA waypoint connectivity without a renderer."""

import argparse
from collections import Counter
import gzip
from hashlib import sha256
import json
from math import hypot, isfinite
from pathlib import Path
import xml.etree.ElementTree as ET

import carla

from _output import write_json


def waypoint(network, lengths, key, entering):
    road, lane = key
    if road not in lengths or lane == 0:
        return None
    begin = entering == (lane < 0)
    distance = .001 if begin else lengths[road] - .001
    return network.get_waypoint_xodr(road, lane, distance)


def audit(opendrive, catalog, max_gap, pitch_report_threshold=5.):
    network = carla.Map("MapoNativeRouteAudit", opendrive.decode("utf-8"))
    lengths = {int(row.get("id")): float(row.get("length"))
               for row in ET.fromstring(opendrive).findall("road")}
    rows = catalog["lane_connected_routes"]
    paths = [[tuple(piece) for piece in row["road_lane_path"]] for row in rows]
    if not paths or any(len(path) < 2 for path in paths):
        raise ValueError("The route catalog must contain at least two lane pieces per route.")
    transitions = {}
    for path in paths:
        for source, target in zip(path, path[1:]):
            key = source, target
            if key in transitions:
                continue
            start = waypoint(network, lengths, source, entering=False)
            end = waypoint(network, lengths, target, entering=True)
            gap = None
            height_gap = None
            pitch_gap = None
            choices = []
            if start is not None and end is not None:
                first, second = start.transform.location, end.transform.location
                gap = hypot(first.x-second.x, first.y-second.y)
                height_gap = abs(first.z-second.z)
                pitch_gap = abs(start.transform.rotation.pitch-end.transform.rotation.pitch)
                choices = [(row.road_id, row.lane_id) for row in start.next(.15)]
            if source[0] not in lengths or target[0] not in lengths:
                result = "missing_road"
            elif gap is None:
                result = "missing_native_lane"
            elif gap > max_gap:
                result = "join_distance"
            elif target not in choices:
                result = "unlinked"
            else:
                result = "passed"
            transitions[key] = {"source":list(source), "target":list(target), "forward_choices":choices,
                                "join_gap_m":gap, "height_gap_m":height_gap, "pitch_delta_deg":pitch_gap,
                                "result":result}
    failed_routes = []
    passed_by_controls = {}
    for row, path in zip(rows, paths, strict=True):
        unresolved = [pair for pair in zip(path,path[1:]) if transitions[pair]["result"] != "passed"]
        if unresolved:
            failed_routes.append({"origin":row["origin_junction_id"], "destination":row["destination_junction_id"],
                                  "public_ids":row["candidate_cits_ids"], "failed_transitions":unresolved})
        else:
            controls = len(row["candidate_cits_ids"])
            passed_by_controls[controls] = passed_by_controls.get(controls,0) + 1
    measured = [row for row in transitions.values() if row["join_gap_m"] is not None]
    failed_transitions = [row for row in transitions.values() if row["result"] != "passed"]
    continuous = [row for row in transitions.values() if row["result"] == "passed"]
    pitch_deltas = [row for row in continuous if row["pitch_delta_deg"] > pitch_report_threshold]
    return {"scope":"Native in-memory waypoint links. The audit checks route topology and horizontal geometry joins.",
            "fixture_sha256":sha256(opendrive).hexdigest(), "xml_route_source_fixture_sha256":catalog["overlay_fixture_sha256"],
            "fixture_roads":len(lengths), "route_catalog_limit_m":catalog["route_limit_m"], "route_candidates":len(rows),
            "native_routes_passed":len(rows)-len(failed_routes), "native_route_count_by_public_signals":passed_by_controls,
            "native_lane_pieces":len({piece for route in paths for piece in route}),
            "unique_lane_transitions":len(transitions), "passed_lane_transitions":len(transitions)-len(failed_transitions),
            "transition_results":dict(Counter(row["result"] for row in transitions.values())),
            "elevation_continuity": {"checked_joins":len(continuous),
                "max_height_gap_m":max((row["height_gap_m"] for row in continuous),default=None),
                "max_pitch_delta_deg":max((row["pitch_delta_deg"] for row in continuous),default=None),
                "pitch_report_threshold_deg":pitch_report_threshold,
                "joins_above_pitch_threshold":sorted(pitch_deltas,key=lambda row:row["pitch_delta_deg"],reverse=True)},
            "max_allowed_join_gap_m":max_gap, "max_observed_join_gap_m":max((row["join_gap_m"] for row in measured),default=None),
            "worst_measured_join":max(measured,key=lambda row:row["join_gap_m"]) if measured else None,
            "rejected_transitions":failed_transitions, "rejected_routes":failed_routes}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("opendrive", "catalog", "output"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--maximum-gap-m", type=float, default=.20)
    parser.add_argument("--pitch-report-threshold-deg", type=float, default=5.)
    args = parser.parse_args()
    if (not isfinite(args.maximum_gap_m) or args.maximum_gap_m <= 0.
            or not isfinite(args.pitch_report_threshold_deg) or not 0. < args.pitch_report_threshold_deg <= 180.):
        parser.error("Choose a positive horizontal join distance and a pitch threshold between 0 and 180 degrees.")
    payload = args.opendrive.read_bytes()
    if args.opendrive.suffix == '.gz':
        payload = gzip.decompress(payload)
    result = audit(payload, json.loads(args.catalog.read_text()), args.maximum_gap_m, args.pitch_report_threshold_deg)
    result["route_catalog_sha256"] = sha256(args.catalog.read_bytes()).hexdigest()
    write_json(args.output,result)
    print(f"{result['native_routes_passed']}/{result['route_candidates']} routes and "
          f"{result['passed_lane_transitions']}/{result['unique_lane_transitions']} unique joins passed.")


if __name__ == "__main__":
    main()
