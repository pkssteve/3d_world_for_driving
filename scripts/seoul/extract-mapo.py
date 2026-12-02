"""Extract Mapo-gu OSM roads, buildings, and natural features with complete references."""

import argparse
from collections import Counter
import math
from pathlib import Path

import osmium
from pyproj import Transformer
from shapely.ops import transform

from _district_geo import OSM_ATTRIBUTION, OSM_LICENSE, PROJECTION, local_boundary
from _output import write_json


WATER_NATURAL = {"water", "wetland", "bay"}
LAND_NATURAL = {"wood", "scrub", "grassland"}
NATURAL = WATER_NATURAL | LAND_NATURAL | {"tree", "tree_row"}
LANDUSE = {"forest", "grass", "meadow", "recreation_ground", "village_green"}
LEISURE = {"park", "pitch", "playground", "garden", "sports_centre"}
ROAD_NODES = {"traffic_signals", "crossing", "street_lamp", "stop", "give_way"}


def relevant(tags):
    return ("highway" in tags or tags.get("building") not in (None, "no")
            or tags.get("building:part") not in (None, "no") or "railway" in tags
            or "waterway" in tags or tags.get("natural") in NATURAL or tags.get("landuse") in LANDUSE
            or tags.get("leisure") in LEISURE or tags.get("man_made") == "bridge")


def bbox_intersects(nodes, bounds):
    west, south, east, north = bounds
    # A complete way stays in the source even if only one segment crosses the collar.
    minimum_lon = minimum_lat = math.inf
    maximum_lon = maximum_lat = -math.inf
    for node in nodes:
        if not node.location.valid():
            continue
        lon, lat = node.lon, node.lat
        if west <= lon <= east and south <= lat <= north:
            return True
        minimum_lon = min(minimum_lon, lon)
        minimum_lat = min(minimum_lat, lat)
        maximum_lon = max(maximum_lon, lon)
        maximum_lat = max(maximum_lat, lat)
    return minimum_lon <= east and maximum_lon >= west and minimum_lat <= north and maximum_lat >= south


def extract(input_path, output_path, bounds):
    local_ways = set()
    counts = Counter(nodes=0, ways=0, relations=0)
    west, south, east, north = bounds
    threads = osmium.io.ThreadPool(2)
    processor = osmium.FileProcessor(input_path, thread_pool=threads).with_locations("sparse_mem_array")
    with osmium.BackReferenceWriter(output_path, input_path, remove_tags=False, relation_depth=2,
                                    thread_pool=threads) as writer:
        for obj in processor:
            kind = obj.type_str()
            if kind == "n":
                if (obj.tags.get("highway") in ROAD_NODES or obj.tags.get("natural") == "tree"):
                    if obj.location.valid() and west <= obj.lon <= east and south <= obj.lat <= north:
                        writer.add_node(obj)
                        counts["nodes"] += 1
            elif kind == "w" and bbox_intersects(obj.nodes, bounds):
                local_ways.add(obj.id)
                if relevant(obj.tags):
                    writer.add_way(obj)
                    counts["ways"] += 1
            elif kind == "r" and (relevant(obj.tags) or obj.tags.get("type") in ("restriction", "connectivity")):
                if any(member.type == "w" and member.ref in local_ways for member in obj.members):
                    writer.add_relation(obj)
                    counts["relations"] += 1
    if not counts["ways"]:
        raise ValueError("The source has no roads or physical features near Mapo-gu.")
    with osmium.io.Reader(input_path, osmium.osm.NOTHING) as reader:
        timestamp = reader.header().get("osmosis_replication_timestamp")
    return dict(counts), timestamp


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True, help="OSM XML, optionally with .gz compression.")
    parser.add_argument("--boundary", type=Path, required=True)
    parser.add_argument("--window", type=Path, help="Optional GeoJSON test window wholly inside Mapo-gu.")
    parser.add_argument("--collar-m", type=float, default=150)
    args = parser.parse_args()
    if not 20 <= args.collar_m <= 1000:
        parser.error("Choose a collar between 20 and 1000 meters.")
    if args.output.exists() or args.output.with_suffix(args.output.suffix + ".json").exists():
        parser.error("The output and its metadata must have new names.")
    coords = local_boundary(args.boundary,args.window).buffer(args.collar_m).envelope
    geo = Transformer.from_crs(PROJECTION, 4326, always_xy=True)
    bounds = transform(geo.transform, coords).bounds
    args.output.parent.mkdir(parents=True, exist_ok=True)
    counts, timestamp = extract(args.input, args.output, bounds)
    write_json(args.output.with_suffix(args.output.suffix + ".json"), {
        "attribution": OSM_ATTRIBUTION,
        "license": OSM_LICENSE,
        "source_timestamp": timestamp,
        "collar_m": args.collar_m,
        "extract_bbox_wgs84": bounds,
        "selected_before_reference_completion": counts,
    })
    print(counts, f"snapshot {timestamp}", flush=True)


if __name__ == "__main__":
    main()
