"""Build and verify shared-coordinate 3D tiles for all 25 Seoul districts."""

import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import re
import runpy
from zipfile import ZIP_DEFLATED, ZipFile

import numpy as np
import osmium
from pyproj import Transformer
from shapely import STRtree, make_valid, union_all
from shapely.geometry import LineString, Point, box, mapping, shape
from shapely.ops import transform

from _district_geo import ORIGIN_LAT, ORIGIN_LON, OSM_ATTRIBUTION, OSM_LICENSE, PROJECTION
from _output import write_json
from _tile_mesh import parts, read_glb


SCRIPT_DIR = Path(__file__).resolve().parent
MAPO = runpy.run_path(str(SCRIPT_DIR / "build-mapo.py"))
PILOT = runpy.run_path(str(SCRIPT_DIR / "build-pilot.py"))
EXTRACT = runpy.run_path(str(SCRIPT_DIR / "extract-mapo.py"))
DISTRICTS = (
    "종로구", "중구", "용산구", "성동구", "광진구", "동대문구", "중랑구", "성북구", "강북구",
    "도봉구", "노원구", "은평구", "서대문구", "마포구", "양천구", "강서구", "구로구", "금천구",
    "영등포구", "동작구", "관악구", "서초구", "강남구", "송파구", "강동구",
)
SEOUL = "서울특별시"
SOURCE_BOX = (126.74, 37.39, 127.21, 37.72)
TILE_SIZE_M = 1000
PROJECT = Transformer.from_crs(4326, PROJECTION, always_xy=True)


def names(tags):
    return {tags.get("name", "").split(";", 1)[0], tags.get("name:ko", "")}


def extract_osm(source, local):
    local_nodes, local_ways = set(), set()
    selected = Counter()
    west, south, east, north = SOURCE_BOX
    threads = osmium.io.ThreadPool(2)
    processor = osmium.FileProcessor(source, thread_pool=threads)
    with osmium.BackReferenceWriter(local, source, remove_tags=False, relation_depth=2,
                                    thread_pool=threads) as writer:
        for obj in processor:
            kind = obj.type_str()
            if kind == "n":
                if obj.location.valid() and west <= obj.lon <= east and south <= obj.lat <= north:
                    local_nodes.add(obj.id)
                    if obj.tags.get("highway") in EXTRACT["ROAD_NODES"]:
                        writer.add_node(obj)
                        selected["road_nodes"] += 1
            elif kind == "w" and any(node.ref in local_nodes for node in obj.nodes):
                local_ways.add(obj.id)
                if EXTRACT["relevant"](obj.tags):
                    writer.add_way(obj)
                    selected["selected_ways"] += 1
            elif kind == "r":
                name_set = names(obj.tags)
                level = obj.tags.get("admin_level")
                admin = (obj.tags.get("boundary") == "administrative"
                         and ((level == "4" and SEOUL in name_set)
                              or (level == "6" and name_set.intersection(DISTRICTS))))
                eligible = EXTRACT["relevant"](obj.tags) or obj.tags.get("type") == "restriction" or admin
                if eligible and any(m.type == "w" and m.ref in local_ways for m in obj.members):
                    writer.add_relation(obj)
                    if admin:
                        print(f"Boundary relation {obj.id}: {obj.tags.get('name')}", flush=True)
                    selected["selected_relations"] += 1
    with osmium.io.Reader(source, osmium.osm.NOTHING) as reader:
        timestamp = reader.header().get("osmosis_replication_timestamp")
    return dict(selected), timestamp


def geometry(area, factory):
    return shape(json.loads(factory.create_multipolygon(area)))


def polygonal(geom):
    return union_all(list(parts(make_valid(geom))))


def district_geometries(local):
    factory = osmium.geom.GeoJSONFactory()
    candidates = defaultdict(list)
    for obj in osmium.FileProcessor(local).with_locations().with_areas():
        if (obj.type_str() == "a" and not obj.from_way()
                and obj.tags.get("boundary") == "administrative"):
            level = obj.tags.get("admin_level")
            expected = (SEOUL,) if level == "4" else DISTRICTS if level == "6" else ()
            matching_names = names(obj.tags).intersection(expected)
            for name in matching_names:
                item = geometry(obj, factory)
                candidates[name].append((obj.orig_id(), item, polygonal(transform(PROJECT.transform, item))))
    cities = [item for item in candidates[SEOUL] if 550e6 < item[2].area < 660e6]
    if len(cities) != 1:
        raise ValueError(f"Expected one Seoul boundary near 605 km², got {[(i, g.area) for i, _, g in cities]}.")
    city_id, city_geo, city = cities[0]
    districts = {}
    for name in DISTRICTS:
        matches = [item for item in candidates[name]
                   if 5e6 < item[2].area < 60e6 and city.covers(item[2].representative_point())]
        if len(matches) != 1:
            raise ValueError(f"Expected one Seoul district for {name}; matched {[m[0] for m in matches]}.")
        districts[name] = matches[0]
    return city_id, city_geo, city, districts


def road_width(tags):
    width = PILOT["measure_number"](tags.get("width", ""))
    if width and 1.0 <= width <= 50.0:
        return width
    lanes = PILOT["measure_number"](tags.get("lanes", ""))
    if lanes and 1.0 <= lanes <= 14.0:
        return max(3.1, 3.15 * lanes)
    return {
        "motorway": 11.0, "trunk": 9.5, "primary": 8.0, "secondary": 7.0, "tertiary": 6.0,
        "residential": 4.8, "service": 3.4, "living_street": 4.0,
    }.get(tags["highway"], 4.5)


def road_height(tags):
    raw = tags.get("layer", "1" if tags.get("bridge") not in (None, "no") else "0")
    return 0.007 if not re.fullmatch(r"[+-]?[0-5]", raw) else 0.007 + max(0, int(raw)) * 4.5


def road_geometry(way):
    points = [(node.lon, node.lat) for node in way.nodes if node.location.valid()]
    if len(points) != len(way.nodes) or len(points) < 2:
        return None
    east, north = PROJECT.transform(*zip(*points))
    return LineString(zip(east, north))


class Coverage:
    def __init__(self, districts):
        self.names = list(districts)
        self.polygons = [entry[2] for entry in districts.values()]
        self.index = STRtree(self.polygons)
        self.statistics = {name: Counter() for name in self.names}
        self.shared_ways = Counter()

    def count(self, geometry, name):
        owners = self.index.query(geometry, predicate="intersects")
        for owner in owners:
            self.statistics[self.names[owner]][name] += 1

    def road(self, line, *, surface):
        reached = []
        for owner in self.index.query(line, predicate="intersects"):
            length = self.polygons[owner].intersection(line).length
            if length > 0.05:
                name = self.names[owner]
                reached.append(name)
                self.statistics[name]["motor_road_way_count"] += 1
                self.statistics[name]["motor_road_length_m"] += length
                if surface:
                    self.statistics[name]["surface_motor_road_length_m"] += length
        for index, a in enumerate(sorted(reached)):
            for b in sorted(reached)[index + 1:]:
                self.shared_ways[a, b] += 1
        return reached


def scene_features(local, scene, coverage, scratch):
    factory = osmium.geom.GeoJSONFactory()
    paths = PILOT["PATHS"]
    counters = scene.counts
    unique_road_nodes = set()
    tags_for_graph = ("highway", "oneway", "lanes", "width", "layer", "bridge", "tunnel", "maxspeed")
    overrides = defaultdict(set)
    # Avoid rendering tagged outer ways a second time when their parent area supplies the same layer.
    for relation in osmium.FileProcessor(local, osmium.osm.RELATION):
        attrs = dict(relation.tags)
        if attrs.get("type") != "multipolygon":
            continue
        layer = "Buildings" if attrs.get("building") not in (None, "no") else MAPO["polygon_layer"](attrs)
        if layer:
            overrides[layer].update(m.ref for m in relation.members if m.type == "w")
    graph = scratch / "seoul-motor-ways.ndjson"
    processor = osmium.FileProcessor(local).with_locations().with_areas()
    with graph.open("w", encoding="utf-8") as stream:
        for obj in processor:
            attrs = dict(obj.tags)
            kind = obj.type_str()
            if kind == "a":
                building = (attrs.get("building") not in (None, "no")
                            or attrs.get("building:part") not in (None, "no"))
                layer = "Buildings" if building else MAPO["polygon_layer"](attrs)
                if layer is None or (obj.from_way() and obj.orig_id() in overrides[layer]):
                    continue
                try:
                    native = transform(PROJECT.transform, geometry(obj, factory))
                except (ValueError, RuntimeError):
                    counters["unreadable_osm_areas"] += 1
                    continue
                if not native.intersects(scene.polygon):
                    continue
                native = polygonal(native).simplify(.4, preserve_topology=True)
                if building:
                    top, source, bottom = PILOT["heights"](attrs)
                    if scene.structure(layer, native, top, bottom, min_area=2.0):
                        counters[f"buildings_{source}"] += 1
                        coverage.count(native, "building_features")
                elif scene.surface(layer, native, -.035 if layer == "Water" else -.058):
                    counters[f"{layer.lower()}_areas"] += 1
            elif kind == "w" and attrs.get("highway") in (*PILOT["DRIVING"], *paths):
                line = road_geometry(obj)
                if line is None or not line.intersects(scene.polygon) or line.length < .02:
                    continue
                highway = attrs["highway"]
                surface = attrs.get("tunnel") in (None, "no")
                if highway in PILOT["DRIVING"]:
                    districts = coverage.road(line, surface=surface)
                    if not districts:
                        continue
                    nodes = [node.ref for node in obj.nodes]
                    unique_road_nodes.update(nodes)
                    stream.write(json.dumps({"id": obj.id, "nodes": nodes, "districts": districts,
                                             "xy_m": [[round(x, 2), round(y, 2)] for x, y in line.coords],
                                             "tags": {key: attrs[key] for key in tags_for_graph if key in attrs}},
                                            ensure_ascii=False, separators=(",", ":")) + "\n")
                    counters["motor_ways"] += 1
                    if surface:
                        strip = line.simplify(.35).buffer(road_width(attrs) / 2, cap_style="flat", quad_segs=2)
                        scene.surface("Road", strip, road_height(attrs))
                    else:
                        counters["underground_motor_ways"] += 1
                elif surface:
                    crossing = attrs.get("footway") == "crossing" or attrs.get("cycleway") == "crossing"
                    strip = line.simplify(.35).buffer(paths[highway], cap_style="flat", quad_segs=2)
                    if scene.surface("Crosswalk" if crossing else "Sidewalk", strip, .04 if crossing else .023):
                        counters["crosswalk_ways" if crossing else "pedestrian_ways"] += 1
            elif kind == "n" and attrs.get("highway") == "traffic_signals" and obj.location.valid():
                point = Point(PROJECT.transform(obj.lon, obj.lat))
                if scene.polygon.covers(point):
                    footprint = box(point.x - .22, point.y - .15, point.x + .22, point.y + .15)
                    if scene.structure("TrafficLight", footprint, 5.5, 4.7):
                        scene.structure("Poles", point.buffer(.1, quad_segs=1), 5.1, 0.)
                        coverage.count(point, "osm_signal_nodes")
                        counters["osm_signal_nodes"] += 1
    counters["unique_motor_way_node_ids"] = len(unique_road_nodes)
    return graph


def write_tiles(scene, scratch, output):
    temporary_tiles = scratch / "tiles"
    temporary_tiles.mkdir()
    catalog = []
    packages = []
    for offset in range(0, len(scene.tiles), 60):
        subset = scene.tiles[offset:offset + 60]
        filename = f"seoul-tiles-{offset // 60 + 1:02}.zip"
        temporary = scratch / filename
        with ZipFile(temporary, "w", compression=ZIP_DEFLATED, compresslevel=3) as bundle:
            for tile in subset:
                row = MAPO["write_tile"](tile, temporary_tiles)
                source = scratch / row["path"]
                layers = read_glb(source)
                if not layers or not {"Ground", "Water"}.intersection(layers):
                    raise ValueError(f"Tile {tile.name} does not cover its ground extent.")
                if {name: len(faces) for name, (_, faces) in layers.items()} != {
                    name: values["triangles"] for name, values in row["layers"].items()
                }:
                    raise ValueError(f"Triangle readback disagrees for {tile.name}.")
                bundle.write(source, row["path"])
                source.unlink()
                row["bundle"] = filename
                catalog.append(row)
            print(f"GLB {len(catalog)}/{len(scene.tiles)}, {temporary.name}", flush=True)
        target = output / filename
        with temporary.open("rb") as src, target.with_suffix(".zip.part").open("wb") as dst:
            for block in iter(lambda: src.read(1024 * 1024), b""):
                dst.write(block)
        target.with_suffix(".zip.part").replace(target)
        with ZipFile(target) as archive:
            if archive.testzip() is not None:
                raise ValueError(f"ZIP readback failed: {target}")
        digest = hashlib.sha256()
        with target.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
        packages.append({"path": filename, "size_bytes": target.stat().st_size, "sha256": digest.hexdigest()})
        temporary.unlink()
        write_json(output / "tiles-progress.json", {"tiles_complete": len(catalog), "tiles_total": len(scene.tiles),
                                                   "packages": packages, "tiles": catalog})
    return catalog, packages


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("scratch", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--source-url", required=True)
    parser.add_argument("--source-md5", required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    local = args.scratch / "seoul-reference.osm.pbf"
    source_counts, timestamp = extract_osm(args.source, local)
    print(f"Seoul OSM extract: {source_counts}", flush=True)
    city_id, city_geo, city, districts = district_geometries(local)
    footprint = union_all([entry[2] for entry in districts.values()])
    gap = city.difference(footprint).area
    excess = footprint.difference(city).area
    overlaps = sum(item[2].area for item in districts.values()) - footprint.area
    if max(gap, excess, overlaps) > city.area * .001:
        raise ValueError(f"District boundaries fail city coverage: {gap:.2f}, {excess:.2f}, {overlaps:.2f} m².")
    print(f"{len(districts)} validated district boundaries, {footprint.area / 1e6:.3f} km²", flush=True)
    coverage = Coverage(districts)
    write_json(args.output / "seoul-boundaries.geojson", {"type": "FeatureCollection", "features": [
        {"type": "Feature", "geometry": mapping(wgs84), "properties": {"name": name, "osm_relation": key}}
        for name, (key, wgs84, _) in districts.items()
    ]})
    scene = MAPO["District"](footprint, TILE_SIZE_M)
    tile_geometry = union_all(scene.geometries)
    tile_gap = footprint.symmetric_difference(tile_geometry).area
    tile_overlap = max(0., sum(tile.polygon.area for tile in scene.tiles) - tile_geometry.area)
    if max(tile_gap, tile_overlap) > .02:
        raise ValueError(f"Tile coverage gap {tile_gap:.3f} m² or overlap {tile_overlap:.3f} m².")
    graph = scene_features(local, scene, coverage, args.scratch)
    for name, counts in coverage.statistics.items():
        if not counts["motor_road_way_count"] or not counts["building_features"]:
            raise ValueError(f"{name} has no road or building features.")
    with ZipFile(args.output / "seoul-motor-ways.zip", "w", compression=ZIP_DEFLATED, compresslevel=2) as archive:
        archive.write(graph, graph.name)
    print(f"Prepared {len(scene.tiles)} GLB tiles: {dict(scene.counts)}", flush=True)
    summary = {
        "reference": {"url": args.source_url, "md5": args.source_md5, "timestamp": timestamp,
                      "attribution": OSM_ATTRIBUTION, "license": OSM_LICENSE},
        "city_osm_relation": city_id, "district_count": len(districts), "area_km2": footprint.area / 1e6,
        "city_gap_m2": gap, "city_excess_m2": excess, "district_overlap_m2": max(0., overlaps),
        "glb_tile_gap_m2": tile_gap, "glb_tile_overlap_m2": tile_overlap,
        "projection": PROJECTION, "origin_lon_lat": [ORIGIN_LON, ORIGIN_LAT],
        "glb_axes": "X east, Y up, Z south", "road_graph_axes": "X east, Y north",
        "tile_size_m": TILE_SIZE_M, "features": dict(scene.counts), "source_extract": source_counts,
        "districts": {name: {"area_km2": districts[name][2].area / 1e6, **counts}
                      for name, counts in coverage.statistics.items()},
        "same_osm_way_touching_multiple_districts": [{"districts": [a, b], "ways": count}
                                                      for (a, b), count in sorted(coverage.shared_ways.items())],
        "road_graph": "seoul-motor-ways.zip",
        "scope": "OSM ground plane and layer-separated bridges, OSM building heights or defaults; "
                 "motor road mesh widths are tagged or estimated. Signal markers show locations.",
        "verification_scope": "administrative area, tile coverage, GLB indices/vertices and archive round-trip; "
                              "lane links, traffic phases, real DEM and CARLA drivability require further verification.",
    }
    write_json(args.output / "coverage.json", summary)
    catalog, packages = write_tiles(scene, args.scratch, args.output)
    write_json(args.output / "manifest.json", {**summary, "tiles": catalog, "packages": packages})
    print(f"Completed {len(catalog)} tiles, all {len(districts)} districts", flush=True)


if __name__ == "__main__":
    main()
