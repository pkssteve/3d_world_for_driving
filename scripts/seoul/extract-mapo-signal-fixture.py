"""Isolate one linked signal controller and its original OpenDRIVE junction approaches."""

import argparse
from hashlib import sha256
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
import xml.etree.ElementTree as ET

from _opendrive_io import opendrive_elements
from _output import write_json


def fixture(source, controller_id):
    controller = junction = header = None
    for element in opendrive_elements(source):
        if element.tag == "controller" and element.get("id") == controller_id:
            if controller is not None:
                raise ValueError("The source contains more than one matching controller.")
            controller = element
        elif element.tag == "junction" and any(row.get("id") == controller_id for row in element.findall("controller")):
            if junction is not None:
                raise ValueError("The controller must belong to exactly one junction in the source.")
            junction = element
        elif element.tag == "header":
            header = element
    if controller is None or junction is None or header is None:
        raise ValueError("The fixture needs a controller, its linked junction, and a georeferenced header.")

    junction_id = junction.get("id")
    signals = {node.get("signalId") for node in controller.findall("control")}
    connections = junction.findall("connection")
    incoming = {row.get("incomingRoad") for row in connections}
    connecting = {row.get("connectingRoad") for row in connections}
    if not signals or None in signals or not incoming or not connecting:
        raise ValueError("The controller and junction must reference existing signals and roads.")

    road_ids = incoming | connecting
    for element in opendrive_elements(source):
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
    for road in opendrive_elements(source):
        if road.tag != "road" or road.get("id") not in road_ids:
            continue
        if road.get("junction") not in ("-1", junction_id):
            raise ValueError(f"Road {road.get('id')} belongs to a second junction.")
        links = road.find("link")
        for link in list(links) if links is not None else []:
            targets = road_ids if link.get("elementType") == "road" else {junction_id}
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
    for reference in junction.findall("controller"):
        if reference.get("id") != controller_id:
            junction.remove(reference)

    root = ET.Element("OpenDRIVE")
    root.extend([header, *roads, controller, junction])
    payload = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    report = {"controller_id": controller_id, "junction_id": junction_id, "road_ids": sorted(map(int, road_ids)),
              "connections": len(connections), "removed_external_links": removed_links,
              "source_signals": retained_signals, "fixture_bytes": len(payload),
              "fixture_sha256": sha256(payload).hexdigest()}
    return payload, report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--opendrive", type=Path, required=True)
    parser.add_argument("--controller", default="13238587322")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    if not args.controller:
        parser.error("Enter the controller's OpenDRIVE ID.")
    if args.output.exists() or args.report.exists():
        raise FileExistsError("The fixture and report require new output paths.")
    payload, report = fixture(args.opendrive, args.controller)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile("wb", dir=args.output.parent) as stream:
        stream.write(payload)
        stream.flush()
        os.link(stream.name, args.output)
    write_json(args.report, report)


if __name__ == "__main__":
    main()
