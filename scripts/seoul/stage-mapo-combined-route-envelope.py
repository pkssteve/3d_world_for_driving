"""Combine the verified World Cup Park and Mangwon corrections in one route envelope."""

import argparse
import gzip
from hashlib import sha256
import json
from pathlib import Path
from runpy import run_path
from tempfile import TemporaryDirectory
import xml.etree.ElementTree as ET

from _output import reuse_file, write_json


HERE = Path(__file__).resolve().parent
GEOMETRY_ROADS = {108618, 87529, 80177, 83344, 66308}


def read_helper(name, key):
    return run_path(str(HERE / f"{name}.py"))[key]


def merged_catalog(first, last):
    retained = first["lane_connected_routes"]
    added = last["lane_connected_routes"]
    both = retained + added
    pairs = [(row["origin_junction_id"], row["destination_junction_id"]) for row in both]
    if (len(retained), len(added)) != (408, 3) or len(set(pairs)) != len(pairs):
        raise ValueError("Use the verified 408-pair and independent three-pair Mangwon catalogs.")
    if first["overlay_fixture_sha256"] != last["overlay_fixture_sha256"]:
        raise ValueError("Both route catalogs must originate from the same Mapo overlay.")
    return {**first, "scope":"One derived topology envelope for all 411 documented Mapo candidate route pairs.",
            "lane_connected_routes": both, "connected_directed_candidate_pairs": len(both),
            "connected_routes_through_at_least_three_candidate_controls": sum(
                len(row["candidate_cits_ids"]) >= 3 for row in both), "excluded_route_pairs_count": 0,
            "originally_separate_mangwon_routes": [list(pair) for pair in pairs[len(retained):]]}


def geometry_and_links(data):
    root = ET.fromstring(data)
    road_links, lane_links, geometry = {}, {}, {}
    for road in root.findall("road"):
        identity = int(road.get("id"))
        road_links[identity] = [(link.tag, link.attrib) for link in road.findall("link/*")]
        lane_links[identity] = [[(lane.get("id"), [(link.tag, link.attrib) for link in lane.findall("link/*")])
                                 for lane in section.findall("*/lane")] for section in road.findall("lanes/laneSection")]
        geometry[identity] = ET.tostring(road)
    junction_links = {j.get("id"): [(connection.attrib, [link.attrib for link in connection.findall("laneLink")])
                                     for connection in j.findall("connection")] for j in root.findall("junction")}
    return geometry, (road_links, lane_links, junction_links)


def summary(audit):
    return {key: audit[key] for key in ("fixture_sha256", "fixture_roads", "route_candidates", "native_routes_passed",
            "native_route_count_by_public_signals", "native_lane_pieces", "unique_lane_transitions", "passed_lane_transitions",
            "max_observed_join_gap_m", "rejected_transitions", "rejected_routes")}


def stage(source, first, last):
    catalog = merged_catalog(first, last)
    extract = read_helper("extract-mapo-route-envelope", "route_envelope")
    audit = read_helper("audit-mapo-native-lane-routes", "audit")
    trim_overlap = read_helper("trim-mapo-overlapping-connector", "stage")
    align_mangwon = read_helper("stage-mapo-mangwon-survey-alignment", "stage")
    original, envelope = extract(source, catalog)
    baseline = audit(original, catalog, .20)
    trimmed, worldcup = trim_overlap(original, 108618, 73494, -2, 1.6, 5.)
    worldcup_only = audit(trimmed, catalog, .20)
    corrected, mangwon = align_mangwon(trimmed)
    old_geometry, links_before = geometry_and_links(original)
    new_geometry, links_after = geometry_and_links(corrected)
    changed = {road for road in old_geometry if new_geometry[road] != old_geometry[road]}
    if links_before != links_after or changed != GEOMETRY_ROADS:
        raise ValueError(f"Source topology changed or the correction touched unexpected roads: {sorted(changed)}.")
    final = audit(corrected, catalog, .20)
    retained = audit(corrected, first, .20)
    added = audit(corrected, last, .20)
    reports = {"baseline":baseline, "worldcup_only":worldcup_only, "both_local_corrections":final,
               "retained_408_after_merge":retained, "new_3_after_merge":added}
    expected = (397, 408, 411, 408, 3)
    counts = tuple(row["native_routes_passed"] for row in reports.values())
    if counts != expected:
        raise ValueError(f"Expected the known Mapo corridor regression {expected}. Measured {counts}.")
    proof = {"input_envelope":envelope, **{name:summary(value) for name,value in reports.items()},
             "road_and_lane_link_attributes_match":True, "junction_connections_match":True,
             "changed_roads":sorted(changed), "worldcup_edit":worldcup, "mangwon_edit":mangwon}
    return corrected, catalog, proof


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("source", "existing-catalog", "mangwon-catalog", "output", "combined-catalog", "report"):
        parser.add_argument(f"--{flag}", type=Path, required=True)
    args = parser.parse_args()
    outputs = {args.output, args.combined_catalog, args.report}
    if len(outputs) != 3 or any(path.exists() for path in outputs):
        raise FileExistsError("Use three distinct new output paths.")
    earlier = json.loads(args.existing_catalog.read_text())
    extra = json.loads(args.mangwon_catalog.read_text())
    data, catalog, report = stage(args.source, earlier, extra)
    report["source_archive_sha256"] = sha256(args.source.read_bytes()).hexdigest()
    report["scope"] = "Native read-only geometry check with original source links and no signal actors."
    payload = gzip.compress(data, mtime=0) if args.output.suffix == ".gz" else data
    with TemporaryDirectory(dir=args.output.parent) as scratch:
        staged = Path(scratch) / args.output.name
        staged.write_bytes(payload)
        reuse_file(staged, args.output)
    write_json(args.combined_catalog, catalog)
    write_json(args.report, report)


if __name__ == "__main__":
    main()
