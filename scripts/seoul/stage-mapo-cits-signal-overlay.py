"""Add a small, reversible Seoul C-ITS straight-signal proposal to an uncontrolled fixture."""

import argparse
from collections import defaultdict
from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
import xml.etree.ElementTree as ET

from _output import write_json


def polynomial(rows, start_key, location):
    earlier = [(float(row.get(start_key)), row) for row in rows if float(row.get(start_key)) <= location]
    if not earlier:
        return 0.
    start, row = max(earlier, key=lambda item: item[0])
    a, b, c, d = (float(row.get(key, "0")) for key in "abcd")
    offset = location - start
    return a + offset * (b + offset * (c + offset * d))


def transverse_offset(road, lane, s):
    lanes = road.find("lanes")
    sections = lanes.findall("laneSection")
    if len(sections) != 1 or lane >= 0:
        raise ValueError("The proposed fixture requires a single section of negative approach lanes.")
    right = {int(row.get("id")): row for row in sections[0].findall("right/lane")}
    section_s = s - float(sections[0].get("s"))
    if lane not in right or right[lane].get("type") != "driving":
        raise ValueError(f"Road {road.get('id')} lane {lane} is not a known driving lane.")
    widths = [polynomial(right[index].findall("width"), "sOffset", section_s) for index in range(-1, lane - 1, -1)]
    if any(width <= 0. for width in widths):
        raise ValueError("Every lane before the lamp position needs a positive source width.")
    return polynomial(lanes.findall("laneOffset"), "s", s) - sum(widths[:-1]) - widths[-1] / 2.


def preserve_original_geometry(overlay, original, controls, added):
    copy = ET.fromstring(ET.tostring(overlay, encoding="utf-8"))
    for junction, controller in controls:
        junction_copy = copy.find(f"junction[@id='{junction}']")
        junction_copy.remove(junction_copy.find(f"controller[@id='{controller}']"))
        copy.remove(copy.find(f"controller[@id='{controller}']"))
    original_road_ids = {row.get("id") for row in original.findall("road") if row.find("signals") is not None}
    for row in copy.findall("road"):
        signals = row.find("signals")
        if signals is None:
            continue
        for signal in signals.findall("signal"):
            if signal.get("id") in added:
                signals.remove(signal)
        if not len(signals) and row.get("id") not in original_road_ids:
            row.remove(signals)
    return ET.tostring(copy, encoding="utf-8") == ET.tostring(original, encoding="utf-8")


def add_junction(root, roads, public, approaches):
    public_id = public["intersection_id"]
    junction_id = public["nearest_eligible_junction_id"]
    junction = root.find(f"junction[@id='{junction_id}']")
    if junction is None or junction.find("controller") is not None:
        raise ValueError("Use the unbound source fixture, before adding traffic light actors.")
    georeferenced = [row for row in approaches["approaches"] if row["public_id"] == public_id
                     and row["junction_id"] == junction_id and row["qualified_group_code"] is not None]
    groups = defaultdict(list)
    for row in georeferenced:
        groups[row["qualified_group_code"]].append(row)
    if len(groups) < 2 or any(len({row["road_id"] for row in moves}) != 1 for moves in groups.values()):
        raise ValueError("Each group needs one unambiguous approach road, with at least two verified groups.")
    controller_id = f"seoul_cits_{public_id}"
    controller = ET.Element("controller", id=controller_id)
    root.insert(list(root).index(junction), controller)
    ET.SubElement(junction, "controller", id=controller_id, type="0", sequence="0")
    source_signals = []
    for group, movements in sorted(groups.items(), key=lambda item: (item[1][0]["road_id"], item[0])):
        road_id = movements[0]["road_id"]
        lanes = sorted({row["lane_id"] for row in movements})
        sectors = {row["spat_straight_status_field"] for row in movements}
        for row in movements:
            connectors = [connection for connection in junction.findall("connection")
                          if connection.get("incomingRoad") == str(road_id)
                          and connection.get("connectingRoad") == str(row["path"][1][0])]
            if (len(connectors) != 1 or row["path"][0] != [road_id, row["lane_id"]]
                    or abs(row["turn_deg_yaw"]) > 30.):
                raise ValueError("Every proposed signal must belong to a verified through lane of the retained junction.")
        road = roads[road_id]
        s = float(road.get("length"))
        t = sum(transverse_offset(road, lane, s) for lane in lanes) / len(lanes)
        signal_id = f"cits_{public_id}_{group}_{road_id}"
        if len(signal_id.encode("ascii")) > 31:
            raise ValueError("The proposed lamp ID exceeds the CARLA runtime ID allowance.")
        target = road.find("signals")
        if target is None:
            target = ET.SubElement(road, "signals")
        lamp = ET.SubElement(target, "signal", id=signal_id, s=f"{s:.8f}", t=f"{t:.8f}", orientation="+",
                            dynamic="yes", zOffset="5", country="OpenDRIVE", type="1000011", subtype="30",
                            height="0.78000000", width="0.26000000")
        for lane in lanes:
            ET.SubElement(lamp, "validity", fromLane=str(lane), toLane=str(lane))
        ET.SubElement(controller, "control", signalId=signal_id)
        source_signals.append({"id": signal_id, "road_id": road_id, "lane_validity": [[lane, lane] for lane in lanes], "s_m": s,
            "approximate_signal_t_m": t, "published_signal_group": group,
            "approach_field": next(iter(sectors)) if len(sectors) == 1 else None,
            "city_candidates": [candidate for row in movements for candidate in row["close_public_movements"]]})
    return junction_id, controller_id, source_signals


def overlay(source, inventory, approaches, coverage, public_ids):
    digest = sha256(source).hexdigest()
    if digest != inventory["fixture_sha256"] or digest != approaches["fixture_sha256"] or inventory["source_signals"]:
        raise ValueError("The baseline inventory and approach audit must match the uncontrolled source fixture.")
    if not public_ids or len(set(public_ids)) != len(public_ids):
        raise ValueError("Choose distinct public intersections for the signal overlay.")
    eligible = {row["intersection_id"]: row for row in coverage["public_coverage"]
                if row["unique_unbound_geometry_candidate"]}
    if not set(public_ids) <= eligible.keys():
        raise ValueError("Select audited public intersections without modeled controllers.")
    original = ET.fromstring(source)
    root = ET.fromstring(source)
    roads = {int(row.get("id")): row for row in root.findall("road")}
    public = [eligible[identity] for identity in public_ids]
    records = [add_junction(root, roads, row, approaches) for row in public]
    source_signals = [signal for _, _, rows in records for signal in rows]
    controls = [(junction_id, controller_id) for junction_id, controller_id, _ in records]
    if not preserve_original_geometry(root, original, controls, {row["id"] for row in source_signals}):
        raise ValueError("The reversible signal change must preserve baseline road and connection geometry.")
    payload = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    report = {"scope": "Municipal through-group proposal. Lamp dimensions and stop positions follow the procedural convention.",
              "source_sha256": digest, "fixture_sha256": sha256(payload).hexdigest(),
              "unchanged_geometry_after_removing_overlay": True, "source_signals": source_signals,
              "attribution": "Seoul T-DATA MAP, BY; original road data by OpenStreetMap contributors, ODbL."}
    if len(records) == 1:
        report.update(public_intersection=public[0], junction_id=controls[0][0], controller_id=controls[0][1])
    else:
        report.update(public_intersections=public, junctions=[{"junction_id": junction_id, "controller_ids": [controller_id],
            "signal_ids": sorted(signal["id"] for signal in signals)} for junction_id, controller_id, signals in records])
    return payload, report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture", type=Path, required=True)
    parser.add_argument("--baseline-inventory", type=Path, required=True)
    parser.add_argument("--approach-audit", type=Path, required=True)
    parser.add_argument("--coverage-audit", type=Path, required=True)
    parser.add_argument("--public-id", action="append", required=True, help="Public C-ITS intersection ID, repeat for a linked corridor.")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists() or args.report.exists():
        raise FileExistsError("Choose a new proposal fixture and report path.")
    reports = [json.loads(path.read_text()) for path in (args.baseline_inventory, args.approach_audit, args.coverage_audit)]
    payload, report = overlay(args.fixture.read_bytes(), *reports, args.public_id)
    with NamedTemporaryFile("wb", dir=args.output.parent) as output:
        output.write(payload)
        output.flush()
        os.link(output.name, args.output)
    write_json(args.report, report)
    print(f"Added {len(report['source_signals'])} source-matched proposed through signals.")


if __name__ == "__main__":
    main()
