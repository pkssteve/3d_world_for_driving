"""Isolate linked signal controllers and their original OpenDRIVE junction approaches."""

import argparse
import gzip
from hashlib import sha256
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
import xml.etree.ElementTree as ET

from _opendrive_io import opendrive_elements
from _output import write_json


def source_elements(path):
    if isinstance(path, Path) and path.suffix == ".gz":
        with gzip.open(path, "rb") as stream:
            yield from opendrive_elements(stream)
    else:
        yield from opendrive_elements(path)


def fixture(source, controller_id):
    payload, report = linked_fixture(source, [controller_id])
    # Preserve the singular report keys used by existing fixture consumers.
    report.pop("junctions")
    report.update(controller_id=controller_id, junction_id=report.pop("junction_ids")[0])
    return payload, report


def linked_fixture(source, controller_ids, extra_junction_ids=()):
    requested = set(controller_ids)
    extra_junctions = set(extra_junction_ids)
    if (not requested and not extra_junctions) or len(requested) != len(controller_ids):
        raise ValueError("Choose distinct controllers or explicit intermediate junctions.")
    controllers = {}
    junctions = {}
    additional = {}
    header = None
    for element in source_elements(source):
        if element.tag == "controller" and element.get("id") in requested:
            controller_id = element.get("id")
            if controller_id in controllers:
                raise ValueError("The source contains more than one matching controller.")
            controllers[controller_id] = element
        elif element.tag == "junction":
            junction_id = element.get("id")
            if junction_id in extra_junctions:
                if junction_id in additional:
                    raise ValueError("The source contains a duplicate additional junction ID.")
                additional[junction_id] = element
            for row in element.findall("controller"):
                controller_id = row.get("id")
                if controller_id in requested:
                    if controller_id in junctions:
                        raise ValueError("Each controller must belong to exactly one source junction.")
                    junctions[controller_id] = element
        elif element.tag == "header":
            header = element
    if set(controllers) != requested or set(junctions) != requested or header is None:
        raise ValueError("The fixture needs each specified controller, its linked junction, and a header.")
    if set(additional) != extra_junctions:
        raise ValueError("The source is missing one or more explicitly retained junctions.")
    if any(row.get("id") not in requested for junction in additional.values() for row in junction.findall("controller")):
        raise ValueError("Include the controller of any additional junction that has a signal group.")

    junctions_by_id = {**{element.get("id"): element for element in junctions.values()}, **additional}
    signal_ids = {identity: {row.get("signalId") for row in controller.findall("control")}
                  for identity, controller in controllers.items()}
    signals = set().union(*signal_ids.values())
    connections = [row for element in junctions_by_id.values() for row in element.findall("connection")]
    incoming = {row.get("incomingRoad") for row in connections}
    connecting = {row.get("connectingRoad") for row in connections}
    if any(not ids or None in ids for ids in signal_ids.values()) or not incoming or not connecting:
        raise ValueError("The controller and junction must reference existing signals and roads.")

    road_ids = incoming | connecting
    for element in source_elements(source):
        if element.tag != "road":
            continue
        if element.get("id") in connecting:
            road_ids.update(link.get("elementId") for link in element.findall("link/*")
                            if link.get("elementType") == "road")
        if any(signal.get("id") in signals for signal in element.findall("signals/signal")):
            road_ids.add(element.get("id"))

    roads = []
    retained_signals = []
    removed_links = []
    for road in source_elements(source):
        if road.tag != "road" or road.get("id") not in road_ids:
            continue
        if road.get("junction") != "-1" and road.get("junction") not in junctions_by_id:
            raise ValueError(f"Road {road.get('id')} belongs to an unselected junction.")
        links = road.find("link")
        for link in list(links) if links is not None else []:
            targets = road_ids if link.get("elementType") == "road" else junctions_by_id
            if link.get("elementId") in targets:
                continue
            removed_links.append({"road_id": road.get("id"), "direction": link.tag,
                                  "external_id": link.get("elementId"), "external_type": link.get("elementType")})
            links.remove(link)
            sections = road.findall("lanes/laneSection")
            if sections and link.tag in ("predecessor", "successor"):
                edge = sections[0] if link.tag == "predecessor" else sections[-1]
                for lane in edge.findall("*/lane/link"):
                    if (reference := lane.find(link.tag)) is not None:
                        lane.remove(reference)

        inventory = road.find("signals")
        if inventory is not None:
            for signal in list(inventory):
                if signal.get("id") not in signals:
                    inventory.remove(signal)
                elif signal.tag == "signal":
                    retained_signals.append({"id": signal.get("id"), "road_id": int(road.get("id")),
                        "s_m": float(signal.get("s")), "lane_validity": [
                            [int(row.get("fromLane")), int(row.get("toLane"))] for row in signal.findall("validity")]})
        roads.append(road)

    if {road.get("id") for road in roads} != road_ids or {signal["id"] for signal in retained_signals} != signals:
        raise ValueError("The source road and signal references must resolve inside the fixture.")
    junction_inventory = []
    for junction_id, junction in junctions_by_id.items():
        retained = []
        for reference in junction.findall("controller"):
            identity = reference.get("id")
            if identity in requested:
                retained.append(identity)
            else:
                junction.remove(reference)
        if retained:
            junction_inventory.append({"junction_id": junction_id, "controller_ids": retained,
                                       "signal_ids": sorted(set().union(*(signal_ids[c] for c in retained)))})

    root = ET.Element("OpenDRIVE")
    root.extend([header, *roads, *controllers.values(), *junctions_by_id.values()])
    payload = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    report = {"junction_ids": list(junctions_by_id), "junctions": junction_inventory,
              "road_ids": sorted(map(int, road_ids)),
              "connections": len(connections), "removed_external_links": removed_links,
              "source_signals": retained_signals, "fixture_bytes": len(payload),
              "fixture_sha256": sha256(payload).hexdigest()}
    return payload, report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--opendrive", type=Path, required=True, help="Source OpenDRIVE XML or gzip-compressed XML.")
    controller_options = parser.add_mutually_exclusive_group()
    controller_options.add_argument("--controller", action="append", help="Controller ID, repeat to retain multiple junctions.")
    controller_options.add_argument("--without-controllers", action="store_true", help="Keep geometry from explicit uncontrolled junctions.")
    parser.add_argument("--junction", action="append", default=[], help="Also retain an intermediate junction ID.")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    controllers = [] if args.without_controllers else args.controller or ["13238587322"]
    if args.output.exists() or args.report.exists():
        raise FileExistsError("The fixture and report require new output paths.")
    payload, report = (fixture(args.opendrive, controllers[0]) if len(controllers) == 1 and not args.junction
                       else linked_fixture(args.opendrive, controllers, args.junction))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile("wb", dir=args.output.parent) as stream:
        stream.write(payload)
        stream.flush()
        os.link(stream.name, args.output)
    write_json(args.report, report)


if __name__ == "__main__":
    main()
