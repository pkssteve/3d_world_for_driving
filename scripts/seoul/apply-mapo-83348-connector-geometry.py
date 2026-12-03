"""Apply the measured local 83348 supplement to its exact Mapo route fixture."""

import argparse
import gzip
from hashlib import sha256
import json
from pathlib import Path
import xml.etree.ElementTree as ET


def digest(data):
    return sha256(data).hexdigest()


def apply_geometry(data, manifest):
    if digest(data) != manifest["source_sha256"]:
        raise ValueError("Use the exact source 411-route fixture recorded in the supplement.")
    root = ET.fromstring(data)
    for record in manifest["road_plans"]:
        road = root.find(f"road[@id='{record['road_id']}']")
        old_plan = road.find("planView")
        if road.get("length") != record["source_length_m"]:
            raise ValueError(f"Source station range changed on road {record['road_id']}.")
        order = list(road).index(old_plan)
        replacement = ET.fromstring(record["plan_view_xml"])
        replacement.tail = old_plan.tail
        road.remove(old_plan)
        road.insert(order, replacement)
        road.set("length", record["length_m"])
    output = ET.tostring(root, encoding="utf-8")
    if digest(output) != manifest["derivative_sha256"]:
        raise ValueError("Derived fixture hash differs from the audited supplement.")
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--opendrive", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--supplement", type=Path, default=Path(__file__).resolve().parents[2] /
                        "data/mapo-signal-tests/mapo-83348-connector-geometry.json")
    args = parser.parse_args()
    if args.output.exists() or args.output == args.opendrive:
        parser.error("Use a fresh output path for the derivative fixture.")
    source = args.opendrive.read_bytes()
    if args.opendrive.suffix == ".gz":
        source = gzip.decompress(source)
    manifest = json.loads(args.supplement.read_text())
    result = apply_geometry(source, manifest)
    if args.output.suffix == ".gz":
        result = gzip.compress(result, mtime=0)
    with args.output.open("xb") as handle:
        handle.write(result)


if __name__ == "__main__":
    main()
