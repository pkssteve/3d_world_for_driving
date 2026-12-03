"""Retain source geometry for every lane piece named in a Mapo route catalog."""

import argparse
import gzip
from hashlib import sha256
import json
from pathlib import Path
from tempfile import NamedTemporaryFile
import os
import xml.etree.ElementTree as ET

from _opendrive_io import opendrive_elements
from _output import write_json


def source_elements(path):
    open_source = gzip.open if path.suffix == ".gz" else open
    with open_source(path,"rb") as stream:
        yield from opendrive_elements(stream)


def trim_road(road, road_ids, junction_ids):
    links = road.find("link")
    for edge in list(links) if links is not None else []:
        allowed = junction_ids if edge.get("elementType") == "junction" else road_ids
        if edge.get("elementId") in allowed:
            continue
        links.remove(edge)
        sections = road.findall("lanes/laneSection")
        if not sections or edge.tag not in ("predecessor","successor"):
            continue
        section = sections[0] if edge.tag == "predecessor" else sections[-1]
        for lane_link in section.findall("*/lane/link"):
            if (cut := lane_link.find(edge.tag)) is not None:
                lane_link.remove(cut)
    if (signals := road.find("signals")) is not None:
        road.remove(signals)


def route_envelope(source, catalog):
    requested = {str(road) for row in catalog["lane_connected_routes"] for road,_ in row["road_lane_path"]}
    if not requested:
        raise ValueError("The route catalog is empty.")
    elements = source_elements(source)
    source_root = next(elements)
    retained = {}
    candidate_junctions = []
    header = None
    for piece in elements:
        identity = piece.get("id")
        if piece.tag == "road" and identity in requested:
            if identity in retained:
                raise ValueError(f"Duplicate source road {identity}.")
            retained[identity] = piece
        elif piece.tag == "junction":
            internal = [link for link in piece.findall("connection")
                        if {link.get("incomingRoad"), link.get("connectingRoad")} <= requested]
            if internal:
                record = ET.Element("junction",piece.attrib)
                record.extend(internal)
                candidate_junctions.append(record)
        elif piece.tag == "header":
            header = piece
    missing = requested - retained.keys()
    if missing or header is None:
        raise ValueError(f"The source lacks a header or requested roads {sorted(missing)}.")
    junction_ids = {piece.get("id") for piece in candidate_junctions}
    missing_junctions = {piece.get("junction") for piece in retained.values()} - junction_ids - {"-1",None}
    if missing_junctions:
        raise ValueError(f"Requested roads need missing source junctions {sorted(missing_junctions)}.")
    driving_geometry = sha256()
    for road in retained.values():
        for tag in ("planView","elevationProfile","lateralProfile"):
            element = road.find(tag)
            if element is not None:
                driving_geometry.update(ET.tostring(element,encoding="utf-8"))
        trim_road(road, requested, junction_ids)
    output = ET.Element("OpenDRIVE", source_root.attrib)
    output.extend([header,*retained.values(),*candidate_junctions])
    data = ET.tostring(output,encoding="utf-8",xml_declaration=True)
    return data, {"scope":"Original road and lane geometry from the district source used to test the catalog network.",
                  "roads":len(retained), "junctions":len(candidate_junctions),
                  "retained_source_connections":sum(len(row.findall("connection")) for row in candidate_junctions),
                  "road_geometry_elements_sha256":driving_geometry.hexdigest(),
                  "fixture_sha256":sha256(data).hexdigest(), "uncompressed_bytes":len(data)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("opendrive","catalog","output","report"):
        parser.add_argument(f"--{name}",type=Path,required=True)
    args = parser.parse_args()
    if args.output.exists() or args.report.exists():
        raise FileExistsError("Choose unused output and report paths.")
    catalog = args.catalog.read_bytes()
    data, report = route_envelope(args.opendrive,json.loads(catalog))
    output = gzip.compress(data,compresslevel=6,mtime=0) if args.output.suffix == ".gz" else data
    args.output.parent.mkdir(parents=True,exist_ok=True)
    with NamedTemporaryFile("wb",dir=args.output.parent) as stream:
        stream.write(output)
        stream.flush()
        os.link(stream.name,args.output)
    report.update({"output_bytes":len(output), "output_sha256":sha256(output).hexdigest(),
                   "source_archive_sha256":sha256(args.opendrive.read_bytes()).hexdigest(),
                   "catalog_sha256":sha256(catalog).hexdigest()})
    write_json(args.report,report)
    print(f"{report['roads']} source roads, {report['junctions']} junctions, {len(output):,} output bytes.")


if __name__ == "__main__":
    main()
