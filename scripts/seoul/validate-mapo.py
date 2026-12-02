"""Check GLB meshes, terrain coverage and OpenDRIVE links without a CARLA server."""

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import xml.etree.ElementTree as ET

import numpy as np
from shapely import points
from shapely.prepared import prep

from _district_geo import local_boundary
from _output import write_json
from _tile_mesh import read_glb, unique_triangles


GROUND_LAYERS = {"Ground", "Water"}
SURFACES = GROUND_LAYERS | {"Road", "RoadLine", "CenterLineYellow", "Crosswalk", "Sidewalk", "Vegetation", "Rail"}


def validate_tile(path, expected):
    if path.stat().st_size != expected["bytes"]:
        raise ValueError(f"GLB size differs from the manifest in {path}.")
    area = 0.
    counts = Counter()
    for name, (vertices, indices) in read_glb(path).items():
        if len(unique_triangles(indices)) != len(indices):
            raise ValueError(f"Duplicate triangle in {path} ({name}).")
        faces = vertices[indices].astype(float)
        normals = np.cross(faces[:, 1] - faces[:, 0], faces[:, 2] - faces[:, 0])
        if np.any(np.linalg.norm(normals, axis=1) <= 1e-12):
            raise ValueError(f"Degenerate triangle in {path} ({name}).")
        if name in SURFACES and np.any(normals[:, 1] <= 0):
            raise ValueError(f"Surface normal points away from the sky in {path} ({name}).")
        if name in GROUND_LAYERS:
            area += normals[:, 1].sum() / 2
        counts[name] = len(faces)
        if counts[name] != expected["layers"][name]["triangles"]:
            raise ValueError(f"Triangle count differs from the manifest in {path} ({name}).")
    if counts.keys() != expected["layers"].keys():
        raise ValueError(f"GLB layers differ from the manifest in {path}.")
    w, s, e, n = expected["bounds_m"]
    # Coordinates are snapped to millimeters before export and stored as float32.
    if abs(area - expected["area_m2"]) > .003 * (e-w+n-s) + .1:
        raise ValueError(f"Terrain area {area:.3f} m² differs from the tile footprint in {path}.")
    return counts, area


def network_statistics(path, region, tile_size):
    import carla

    world = carla.Map("MapoGu", path.read_text())
    topology = world.get_topology()
    coverage = prep(region)
    inside = 0
    crossed_tile = 0
    for a,b in topology:
        p, q = a.transform.location, b.transform.location
        if coverage.covers(points(p.x, -p.y)) and coverage.covers(points(q.x, -q.y)):
            inside += 1
            if (p.x//tile_size, -p.y//tile_size) != (q.x//tile_size, -q.y//tile_size):
                crossed_tile += 1
    total_edges = len(topology)
    del topology, world
    road_ids = set()
    links = defaultdict(set)

    def neighbor(a, b):
        links[a].add(b)
        links[b].add(a)

    events = ET.iterparse(path, events=("start", "end"))
    _, root = next(events)
    for event, element in events:
        if event != "end":
            continue
        if element.tag == "road":
            road_id = element.get("id")
            road_ids.add(road_id)
            for link in element.findall("link/*"):
                if link.get("elementType") == "road":
                    neighbor(road_id, link.get("elementId"))
        elif element.tag == "junction":
            for connection in element.findall("connection"):
                neighbor(connection.get("incomingRoad"), connection.get("connectingRoad"))
        elif element.tag != "header":
            continue
        root.remove(element)
    missing = links.keys() - road_ids
    if missing:
        raise ValueError(f"OpenDRIVE references nonexistent roads: {sorted(map(str, missing))[:10]}.")
    remaining = set(road_ids)
    component_sizes = []
    while remaining:
        frontier = [remaining.pop()]
        count = 1
        while frontier:
            shared = remaining.intersection(links[frontier.pop()])
            remaining.difference_update(shared)
            frontier.extend(shared)
            count += len(shared)
        component_sizes.append(count)
    return {"topology_edges":total_edges, "edges_with_both_endpoints_in_district":inside,
            "district_edges_crossing_tile_indices":crossed_tile, "undirected_road_components":len(component_sizes),
            "largest_undirected_road_component":max(component_sizes, default=0)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--district", type=Path, required=True)
    parser.add_argument("--boundary", type=Path, required=True)
    parser.add_argument("--window", type=Path, help="Optional GeoJSON test window used for this build.")
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--meshes-only", action="store_true", help="Check the GLB tiles without loading CARLA OpenDRIVE.")
    args = parser.parse_args()
    manifest = json.loads((args.district/"manifest.json").read_text())
    county = local_boundary(args.boundary,args.window)
    area = sum(tile["area_m2"] for tile in manifest["tiles"])
    if abs(area-county.area) > .01 or manifest["uncovered_or_excess_area_m2"] > .01 or manifest["overlap_area_m2"] > .01:
        raise ValueError("The declared tile partition does not cover Mapo-gu.")
    triangles = Counter()
    area_err = []
    for tile in manifest["tiles"]:
        counters, horizontal = validate_tile(args.district/tile["path"],tile)
        triangles.update(counters)
        area_err.append(abs(horizontal-tile["area_m2"]))
    report = {"valid_tiles":len(area_err), "district_area_km2":county.area/1e6, "triangle_totals":dict(triangles),
              "worst_tile_terrain_area_error_m2":max(area_err), "successful":True}
    if not args.meshes_only:
        topology = network_statistics(args.district/manifest["opendrive"],county,manifest["tile_size_m"])
        if topology["topology_edges"] != manifest["network"]["waypoint_edges_including_collar"]:
            raise ValueError("The OpenDRIVE topology count differs from the manifest.")
        report["network"] = topology
    write_json(args.report, report)
    print(report)


if __name__ == "__main__":
    main()
