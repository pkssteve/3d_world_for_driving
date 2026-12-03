"""Apply a verified C-ITS signal supplement to the original district network as a compressed derivative."""

import argparse
from collections import Counter, defaultdict
import gzip
from hashlib import sha256
from itertools import zip_longest
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
import xml.etree.ElementTree as ET

from _opendrive_io import opendrive_elements
from _output import write_json


def file_hash(path):
    checksum = sha256()
    with path.open("rb") as stream:
        while data := stream.read(1024 * 1024):
            checksum.update(data)
    return checksum.hexdigest()


def element_content(element):
    if element is None:
        return None
    if element.tag == "OpenDRIVE":
        return ET.tostring(ET.Element(element.tag, element.attrib))
    tail = element.tail
    try:
        element.tail = None
        return ET.tostring(element)
    finally:
        element.tail = tail


def read_layer(path, inventory):
    if file_hash(path) != inventory["fixture_sha256"]:
        raise ValueError("The signal fixture and inventory must describe the same precise overlay.")
    root = ET.parse(path).getroot()
    signal_ids = {row["id"] for row in inventory["source_signals"]}
    roads, lamps = {}, defaultdict(list)
    for road in root.findall("road"):
        for lamp in road.findall("signals/signal"):
            if lamp.get("id") in signal_ids:
                road_id = road.get("id")
                roads[road_id] = road
                lamps[road_id].append(lamp)
    controllers = {row.get("id"): row for row in root.findall("controller")}
    junctions = {row.get("id"): row for row in root.findall("junction") if row.findall("controller")}
    wired = {control.get("signalId") for row in controllers.values() for control in row.findall("control")}
    if (wired != signal_ids or {row.get("id") for group in lamps.values() for row in group} != signal_ids
            or len(junctions) != len(inventory["junctions"])):
        raise ValueError("The overlay must resolve every new lamp, controller and junction reference.")
    return roads, lamps, controllers, junctions


def write_derivative(source, output, layer):
    roads, lamps, controllers, junctions = layer
    created_signal_blocks = set()
    seen_roads, seen_junctions = set(), set()
    original = opendrive_elements(source)
    root = next(original)
    opening = ET.tostring(ET.Element(root.tag, root.attrib), encoding="utf-8")
    output.write(b'<?xml version="1.0" encoding="UTF-8"?>\n')
    output.write(opening[:-3] + b">\n")
    inserted_controllers = False
    for element in original:
        identity = element.get("id")
        if element.tag == "road" and identity in roads:
            reference = roads[identity]
            if (reference.get("length") != element.get("length")
                    or any(element_content(reference.find(tag)) != element_content(element.find(tag))
                           for tag in ("planView", "elevationProfile", "lateralProfile"))):
                raise ValueError(f"Fixture road {identity} differs from its source geometry.")
            parent = element.find("signals")
            if parent is None:
                parent = ET.SubElement(element, "signals")
                created_signal_blocks.add(identity)
            parent.extend(lamps[identity])
            seen_roads.add(identity)
        elif element.tag == "junction":
            if not inserted_controllers:
                for controller in controllers.values():
                    output.write(ET.tostring(controller, encoding="utf-8") + b"\n")
                inserted_controllers = True
            if identity in junctions:
                model = junctions[identity]
                if element.findall("controller") or [ET.tostring(row) for row in element.findall("connection")] != [
                        ET.tostring(row) for row in model.findall("connection")]:
                    raise ValueError(f"Fixture junction {identity} differs from its original unbound connections.")
                element.extend(model.findall("controller"))
                seen_junctions.add(identity)
        output.write(ET.tostring(element, encoding="utf-8") + b"\n")
    if seen_roads != roads.keys() or seen_junctions != junctions.keys():
        raise ValueError("All borrowed signal roads and junctions must exist in the original district.")
    output.write(b"</OpenDRIVE>\n")
    return created_signal_blocks


def verify(source, compressed, inventory, created_signal_blocks):
    wanted = {row["id"] for row in inventory["source_signals"]}
    new_controllers = {identity for group in inventory["junctions"] for identity in group["controller_ids"]}
    output_counts, input_counts = Counter(), Counter()
    signals, controllers, linked, references = set(), set(), set(), set()

    def inspect(stream):
        for row in opendrive_elements(stream):
            tag, identity = row.tag, row.get("id")
            output_counts[tag] += 1
            if tag == "road":
                block = row.find("signals")
                if block is not None:
                    for item in list(block):
                        if item.tag == "signal":
                            identifier = item.get("id")
                            if identifier in signals:
                                raise ValueError(f"Duplicate full-district lamp ID {identifier}.")
                            signals.add(identifier)
                            output_counts["signal"] += 1
                            if identifier in wanted:
                                block.remove(item)
                        elif item.tag == "signalReference":
                            references.add(item.get("id"))
                    if identity in created_signal_blocks:
                        row.remove(block)
            elif tag == "controller":
                if identity in controllers:
                    raise ValueError(f"Duplicate full-district controller ID {identity}.")
                controllers.add(identity)
                references.update(link.get("signalId") for link in row.findall("control"))
                if identity in new_controllers:
                    continue
            elif tag == "junction":
                for group in row.findall("controller"):
                    name = group.get("id")
                    linked.add(name)
                    output_counts["junction_controller_reference"] += 1
                    if name in new_controllers:
                        row.remove(group)
            yield row

    compressed.seek(0)
    with gzip.GzipFile(fileobj=compressed, mode="rb") as stream:
        for old, new in zip_longest(opendrive_elements(source), inspect(stream)):
            if old is None or new is None or element_content(old) != element_content(new):
                identity = (old.tag, old.get("id")) if old is not None else None
                raise ValueError(f"Removing the supplement changed the original OpenDRIVE element {identity}.")
            input_counts[old.tag] += 1
            if old.tag == "road":
                input_counts["signal"] += len(old.findall("signals/signal"))
            elif old.tag == "junction":
                input_counts["junction_controller_reference"] += len(old.findall("controller"))
    if references - signals or linked != controllers or wanted - signals or new_controllers - controllers:
        raise ValueError("The full derivative has missing signal or controller references.")
    return {"before": dict(input_counts), "after": dict(output_counts),
            "original_elements_restored_after_reversing_supplement": True,
            "unresolved_signal_references": 0, "unresolved_controller_references": 0}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--district", type=Path, required=True)
    parser.add_argument("--coverage-audit", type=Path, required=True)
    parser.add_argument("--overlay", type=Path, required=True)
    parser.add_argument("--overlay-inventory", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True, help="New gzip-compressed OpenDRIVE file.")
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    coverage = json.loads(args.coverage_audit.read_text())
    inventory = json.loads(args.overlay_inventory.read_text())
    source_digest = file_hash(args.district)
    if source_digest != coverage["source_sha256"]["MapoGu.runtime.xodr"]:
        raise ValueError("Use the district network checked by the original coverage audit.")
    if args.output.exists() or args.report.exists():
        raise FileExistsError("Choose a new full-district derivative and report path.")
    layer = read_layer(args.overlay, inventory)
    with NamedTemporaryFile("w+b", dir=args.output.parent) as stream:
        with gzip.GzipFile(filename="", mode="wb", fileobj=stream, mtime=0) as output:
            created = write_derivative(args.district, output, layer)
        stream.flush()
        result = verify(args.district, stream, inventory, created)
        os.link(stream.name, args.output)
    result.update(district_source_sha256=source_digest, overlay_fixture_sha256=inventory["fixture_sha256"],
                  compressed_derivative_sha256=file_hash(args.output), compressed_bytes=args.output.stat().st_size,
                  scope="Full-district XML and geographic alignment checks. Native testing uses an isolated subset.")
    write_json(args.report, result)
    print(result)


if __name__ == "__main__":
    main()
