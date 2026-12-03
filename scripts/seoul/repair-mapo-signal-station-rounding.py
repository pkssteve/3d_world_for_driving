"""Move only traffic lamps whose CARLA float station rounds outside the source lane."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import struct
from tempfile import NamedTemporaryFile
import xml.etree.ElementTree as ET

import carla

from _output import write_json


def as_float32(value):
    return struct.unpack("<f", struct.pack("<f", value))[0]


def affected_from_native(network, rows):
    signals = {mark.id: mark for mark in network.get_all_landmarks()}
    result = {}
    for row in rows:
        identity = row["id"]
        landmark = signals.get(identity)
        if landmark is None or landmark.road_id != row["road_id"]:
            raise ValueError(f"Native landmark {identity} must retain its original approach road.")
        lane_ids = {lane for first, last in row["lane_validity"]
                    for lane in range(min(first, last), max(first, last) + 1) if lane}
        lookup = as_float32(landmark.s)
        absent = sorted(lane for lane in lane_ids if network.get_waypoint_xodr(landmark.road_id, lane, lookup) is None)
        result[identity] = {"landmark_s_m": landmark.s, "native_float_lookup_s_m": lookup,
                            "missing_lane_ids": absent, "expected_lane_count": len(lane_ids)}
    return result


def repair(payload, source):
    digest = sha256(payload).hexdigest()
    if digest != source["fixture_sha256"]:
        raise ValueError("Use the source inventory of the exact OpenDRIVE fixture.")
    rows = source["source_signals"]
    native = carla.Map("OriginalSignalStations", payload.decode())
    checks = affected_from_native(native, rows)
    changes = []
    root = ET.fromstring(payload)
    for row in rows:
        identity = row["id"]
        attempt = checks[identity]
        if not attempt["missing_lane_ids"]:
            continue
        road = root.find(f"road[@id='{row['road_id']}']")
        lamp = road.find(f"signals/signal[@id='{identity}']")
        end = float(road.get("length"))
        intended = float(lamp.get("s"))
        if abs(intended - end) > 1.e-6 or not attempt["landmark_s_m"] <= end < attempt["native_float_lookup_s_m"]:
            raise ValueError(f"The unmatched lane for {identity} is not explained by endpoint float rounding.")
        new_station = intended - .001
        lamp.set("s", f"{new_station:.9f}")
        row["s_m"] = new_station
        changes.append({"id": identity, "prior_station_m": intended, "new_station_m": new_station, **attempt})
    updated = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    corrected = carla.Map("CorrectedSignalStations", updated.decode())
    after = affected_from_native(corrected, rows)
    if any(item["missing_lane_ids"] for item in after.values()):
        raise ValueError("The corrected float-native lookup must resolve all declared affected lanes.")
    source.update(original_signal_station_fixture_sha256=digest, fixture_sha256=sha256(updated).hexdigest(),
                  native_station_rounding_audit={"corrections": changes,
                     "missing_lane_count_before": sum(len(item["missing_lane_ids"]) for item in checks.values()),
                     "missing_lane_count_after": sum(len(item["missing_lane_ids"]) for item in after.values()),
                     "verified_lane_count_after": sum(item["expected_lane_count"] for item in after.values())})
    return updated, source


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture", type=Path, required=True)
    parser.add_argument("--inventory", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists() or args.report.exists():
        raise FileExistsError("Choose new corrected fixture and report paths.")
    payload, report = repair(args.fixture.read_bytes(), json.loads(args.inventory.read_text()))
    with NamedTemporaryFile("wb", dir=args.output.parent) as stream:
        stream.write(payload)
        stream.flush()
        os.link(stream.name, args.output)
    write_json(args.report, report)
    print(report["native_station_rounding_audit"])


if __name__ == "__main__":
    main()
