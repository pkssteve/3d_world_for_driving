"""Resolve Seoul SPaT straight through fields from verified municipal signal groups."""

import argparse
from collections import Counter
import json
from pathlib import Path

from _mapo_spat import sample_digest
from _output import write_json


DIRECTION_CODES = {"10": "NT", "20": "ET", "30": "ST", "40": "WT", "50": "NE", "60": "SE", "70": "SW", "80": "NW"}
DIRECTION_REFERENCE = "https://t-data.seoul.go.kr/dataprovide/download.do?id=10000"


def audit(fixture, source):
    inventory = json.loads(source.read_text())
    checksum = sample_digest(fixture)
    if checksum != inventory["fixture_sha256"]:
        raise ValueError("The signal inventory must belong to the exact OpenDRIVE fixture.")
    locations = {row["nearest_eligible_junction_id"]: row["intersection_id"] for row in inventory["public_intersections"]}
    junctions = {light: group["junction_id"] for group in inventory["junctions"] for light in group["signal_ids"]}
    signals = []
    counts = Counter()
    used = set()
    for lamp in inventory["source_signals"]:
        group_id = lamp["published_signal_group"]
        source_groups = {row["catalog_signal_group_code"] for row in lamp["city_candidates"]}
        if group_id not in DIRECTION_CODES or source_groups != {group_id}:
            raise ValueError(f"A unique official direction code is required for {lamp['id']}.")
        official = f"{DIRECTION_CODES[group_id]}_STSG_STAT_NM"
        from_geometry = lamp["approach_field"]
        site = locations[junctions[lamp["id"]]]
        key = site, official
        if key in used:
            raise ValueError(f"More than one model lamp represents the same public straight field at {site}.")
        used.add(key)
        status = "matched" if official == from_geometry else "unassigned" if from_geometry is None else "different"
        counts[status] += 1
        signals.append({"public_id": site, "model_road_id": lamp["road_id"], "model_signal_id": lamp["id"],
                        "municipal_signal_group": group_id, "straight_status_field": official,
                        "geometry_initial_field": from_geometry, "comparison": status})
    return {"scope": "Official directional field resolution for previously matched straight movements. Observation coverage is checked separately.",
            "direction_code_reference": DIRECTION_REFERENCE, "fixture_sha256": checksum,
            "source_inventory_sha256": sample_digest(source), "public_intersection_count": len(locations),
            "compare_geometry_and_code": dict(counts), "signals": signals}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture", type=Path, required=True)
    parser.add_argument("--source-inventory", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    result = audit(args.fixture, args.source_inventory)
    write_json(args.report, result)
    print(f"Resolved {len(result['signals'])} official straight through fields; {result['compare_geometry_and_code']}.")


if __name__ == "__main__":
    main()
