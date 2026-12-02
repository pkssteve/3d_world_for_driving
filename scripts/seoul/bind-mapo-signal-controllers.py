"""Link a SUMO controller to its uniquely named OpenDRIVE junction for CARLA."""

import argparse
from collections import defaultdict
from pathlib import Path
import xml.etree.ElementTree as ET

from _opendrive_io import opendrive_elements, rewrite_opendrive
from _output import write_json


def match_controllers(source):
    names = defaultdict(list)
    controllers = []
    linked = set()
    for element in opendrive_elements(source):
        if element.tag == "junction":
            names[element.get("name")].append(element.get("id"))
            linked.update(row.get("id") for row in element.findall("controller"))
        elif element.tag == "controller":
            controllers.append(element.get("id"))
    if any(value is None for value in controllers) or len(set(controllers)) != len(controllers):
        raise ValueError("Expected unique OpenDRIVE controller IDs.")
    planned = defaultdict(list)
    unresolved = []
    for ctrl_id in controllers:
        if ctrl_id in linked:
            continue
        junctions = names.get(ctrl_id, [])
        if len(junctions) == 1 and junctions[0] is not None:
            planned[junctions[0]].append(ctrl_id)
        else:
            unresolved.append(ctrl_id)
    return planned, unresolved, len(set(controllers) & linked), len(controllers)


def bind(source, destination):
    planned, unresolved, linked, controller_total = match_controllers(source)

    def attach(element):
        if element.tag == "junction":
            existing = len(element.findall("controller"))
            for index, ctrl_id in enumerate(planned.get(element.get("id"), []), start=existing):
                ET.SubElement(element, "controller", id=ctrl_id, type="0", sequence=str(index))

    digest = rewrite_opendrive(source, destination, attach, "Junction controller references added.")
    return {"source_sha256": digest, "controllers": controller_total, "previously_linked": linked,
            "newly_linked": sum(map(len, planned.values())), "unresolved": unresolved,
            "junctions": dict(planned)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--opendrive", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Choose a new output path.")
    result = bind(args.opendrive, args.output)
    write_json(args.report, result)
    print(f"Linked {result['newly_linked']} controllers. Remaining unresolved: {len(result['unresolved'])}.")


if __name__ == "__main__":
    main()
