"""Build one connected OpenDRIVE map and district-clipped GLB tiles for Mapo-gu."""

import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass, field
import gzip
import json
import math
from pathlib import Path
import re
import runpy
import subprocess
from tempfile import TemporaryDirectory
import xml.etree.ElementTree as ET

import carla
import numpy as np
from pyproj import Transformer
from shapely import STRtree, union_all
from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import polygonize

from _district_geo import OSM_ATTRIBUTION, OSM_LICENSE, ORIGIN_LAT, ORIGIN_LON, PROJECTION, local_boundary
from _output import reuse_file, write_json
from _tile_mesh import empty_layers, parts, plane, write_glb


@dataclass
class Tile:
    name: str
    polygon: object
    surfaces: dict = field(default_factory=lambda: defaultdict(list))
    structures: list = field(default_factory=list)


def district_tiles(district, width):
    left, bottom, right, top = district.bounds
    return [Tile(f"{col}_{row}", piece)
            for row in range(math.floor(bottom / width), math.ceil(top / width))
            for col in range(math.floor(left / width), math.ceil(right / width))
            if (piece := district.intersection(box(col * width, row * width, (col+1) * width,
                                                   (row+1) * width))).area > 0]


class District:
    def __init__(self, polygon, size):
        self.polygon = polygon
        self.tiles = district_tiles(polygon, size)
        self.geometries = np.array([tile.polygon for tile in self.tiles], dtype=object)
        self.index = STRtree(self.geometries)
        self.counts = Counter()

    def surface(self, name, shape, z):
        if shape.is_empty or shape.area < .000005:
            return False
        touched = False
        for index in self.index.query(shape, predicate="intersects"):
            tile = self.tiles[index]
            for polygon in parts(shape.intersection(tile.polygon)):
                if polygon.area >= .000005:
                    tile.surfaces[name, z].append(polygon)
                    touched = True
        return touched

    def structure(self, name, shape, top, bottom, *, min_area=.01):
        if shape.is_empty or not shape.intersects(self.polygon):
            return False
        placed = False
        for polygon in parts(shape.intersection(self.polygon)):
            if polygon.area < min_area:
                continue
            # Keep every shell in one tile so walls remain continuous across tile edges.
            center = polygon.representative_point()
            owners = self.index.query(center, predicate="covered_by")
            if len(owners):
                self.tiles[min(owners)].structures.append((name, polygon, top, bottom))
                placed = True
        return placed


def read_source(path):
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rb") as stream:
        return ET.parse(stream).getroot()


def prepare_osm(root, tags):
    project = Transformer.from_crs(4326, PROJECTION, always_xy=True)
    coordinates, points, ways = {}, [], {}
    node_ids = set()
    for node in root.findall("node"):
        node_id = node.get("id")
        node_ids.add(node_id)
        position = project.transform(float(node.get("lon")), float(node.get("lat")))
        coordinates[node_id] = position
        if node.findall("tag"):
            attrs = tags(node)
            if attrs.get("highway") in ("traffic_signals", "street_lamp") or attrs.get("natural") == "tree":
                points.append((Point(position), attrs))
    missing = 0
    for way in root.findall("way"):
        refs = [vertex.get("ref") for vertex in way.findall("nd")]
        if any(ref not in node_ids for ref in refs):
            missing += 1
            continue
        ways[way.get("id")] = ([coordinates[ref] for ref in refs], tags(way))
    if missing:
        raise ValueError(f"The extract is missing node references for {missing} ways.")
    return ways, points


def osm_roads(root, driving, ways, extent, tags):
    road_ids = {key for key, (coords, attrs) in ways.items() if len(coords) > 1
                and attrs.get("highway") in driving and extent.intersects(LineString(coords))}
    subset = ET.Element("osm", version="0.6", generator="Mapo-gu district road extract")
    roads = [way for way in root.findall("way") if way.get("id") in road_ids]
    nodes = {item.get("ref") for way in roads for item in way.findall("nd")}
    subset.extend(item for item in root.findall("node") if item.get("id") in nodes)
    subset.extend(roads)
    for item in root.findall("relation"):
        if tags(item).get("type") != "restriction":
            continue
        members = item.findall("member")
        if members and all((m.get("type") == "way" and m.get("ref") in road_ids)
                           or (m.get("type") == "node" and m.get("ref") in nodes) for m in members):
            subset.append(item)
    return subset, len(roads)


def road_network(root, driving, output, netconvert, existing):
    target = output / "MapoGu.xodr"
    if existing:
        reuse_file(existing, target)
    elif netconvert:
        with TemporaryDirectory(dir=output) as work:
            source, converted = Path(work) / "roads.osm", Path(work) / "roads.xodr"
            ET.ElementTree(root).write(source,encoding="utf-8",xml_declaration=True)
            subprocess.run([str(netconvert.resolve()),"--osm-files",str(source),"--opendrive-output",str(converted),
                            "--proj",PROJECTION,"--offset.disable-normalization","true",
                            "--osm.layer-elevation","4.5","--junctions.join","true","--ramps.guess","true",
                            "--geometry.remove","true","--no-turnarounds","true","--tls.discard-simple","false"],
                           check=True)
            converted.replace(target)
    else:
        settings = carla.Osm2OdrSettings()
        settings.set_osm_way_types(list(driving))
        settings.proj_string = PROJECTION
        settings.center_map = settings.use_offsets = settings.all_junctions_with_traffic_lights = False
        settings.generate_traffic_lights = True
        settings.elevation_layer_height = 4.5
        xodr = carla.Osm2Odr.convert(ET.tostring(root, encoding="unicode"), settings)
        target.write_text(xodr, encoding="utf-8")
    with target.open(encoding="utf-8") as stream:
        sumo = re.search(r"by Eclipse SUMO netconvert ([0-9.]+)", stream.read(4096))
    converter = f"Eclipse SUMO netconvert {sumo.group(1)}" if sumo else (
        "external OpenDRIVE" if existing else "SUMO netconvert" if netconvert else "CARLA Osm2Odr")
    return target, converter


def opendrive_roads(path, counts):
    events = ET.iterparse(path, events=("start", "end"))
    _, root = next(events)
    depth = 1
    for event, element in events:
        if event == "start":
            depth += 1
            continue
        if depth == 2:
            if element.tag == "road":
                counts["road_segments_including_collar_and_junction_connections"] += 1
                counts["opendrive_signals_including_collar"] += len(element.findall("signals/signal"))
                yield element
            elif element.tag == "junction":
                counts["junctions_including_collar"] += 1
            root.remove(element)
        depth -= 1


def make_roads(scene, roads, network, step, graded_step):
    for road in roads:
        profiles = road.findall("elevationProfile/elevation")
        graded = (any(float(row.get(coefficient, "0")) != 0 for row in profiles for coefficient in "bcd")
                  or len({float(row.get("a", "0")) for row in profiles}) > 1)
        sample_step = graded_step if graded else step
        sections = road.findall("lanes/laneSection")
        ends = [float(section.get("s")) for section in sections[1:]] + [float(road.get("length"))]
        road_id = int(road.get("id"))
        for section, end in zip(sections, ends, strict=False):
            start = float(section.get("s"))
            if end-start < .01:
                continue
            samples = np.linspace(start, end-.001, max(2, math.ceil((end-start)/sample_step)+1))
            for lane in section.findall("left/lane") + section.findall("right/lane"):
                if lane.get("type") != "driving":
                    continue
                left, right, marks = [], [], []
                lane_id = int(lane.get("id"))
                for value in samples:
                    waypoint = network.get_waypoint_xodr(road_id, lane_id, float(value))
                    if waypoint is None:
                        continue
                    transform = waypoint.transform
                    loc, normal = transform.location, transform.get_right_vector()
                    half = waypoint.lane_width / 2
                    left.append((loc.x-half*normal.x, -loc.y+half*normal.y, loc.z))
                    right.append((loc.x+half*normal.x, -loc.y-half*normal.y, loc.z))
                    marks.append((loc.x+(half-.08)*normal.x, -loc.y-(half-.08)*normal.y, loc.z))
                if len(left) < 2:
                    continue
                elevations = [v[2] for v in left]
                level = round(elevations[0], 3)
                if max(elevations)-min(elevations) < .002:
                    outline = Polygon([v[:2] for v in left + list(reversed(right))])
                    if not outline.is_valid:
                        # At tight junctions the long outline can cross itself and lose the lane entrance.
                        outline = union_all([Polygon([p[:2] for p in (a, b, c, d)]).buffer(0)
                                             for a,b,c,d in zip(left[:-1], right[:-1], right[1:], left[1:], strict=True)])
                    # The millimeter overlap closes sample insets between lane sections.
                    present = scene.surface("Road", outline.buffer(.004, join_style="mitre"), level)
                    if present and road.get("junction") == "-1":
                        mark = LineString([v[:2] for v in marks]).buffer(.045, cap_style="flat")
                        scene.surface("RoadLine", mark, level+.028)
                else:
                    present = False
                    for a,b,c,d in zip(left[:-1],right[:-1],right[1:],left[1:],strict=True):
                        for points in ((a,b,c),(a,c,d)):
                            estimate = plane(points)
                            if estimate is not None:
                                polygon, z = estimate
                                # Overlap the lane entrance enough to survive vertex rounding.
                                present |= scene.surface("Road", polygon.buffer(.002, join_style="mitre"), z)
                    if present and road.get("junction") == "-1":
                        for a,b in zip(marks[:-1], marks[1:], strict=True):
                            mark = LineString([a[:2],b[:2]]).buffer(.045, cap_style="flat")
                            scene.surface("RoadLine", mark, round((a[2]+b[2])/2+.028, 3))
                if present:
                    scene.counts["driving_lane_sections"] += 1


def polygon_layer(attrs):
    if attrs.get("natural") in ("water", "wetland", "bay") or attrs.get("waterway") == "riverbank":
        return "Water"
    if (attrs.get("natural") in ("wood", "scrub", "grassland")
            or attrs.get("landuse") in ("forest", "grass", "meadow", "recreation_ground", "village_green")
            or attrs.get("leisure") in ("park", "pitch", "playground", "garden", "sports_centre")):
        return "Vegetation"
    return None


def make_land(scene, root, ways, nodes, helpers, *, show_osm_signal_models=True):
    tags, heights, paths = (helpers[name] for name in ("tags","heights","PATHS"))
    used = defaultdict(set)

    def add_polygon(shape, attrs):
        if attrs.get("building","no") != "no" or attrs.get("building:part","no") != "no":
            top, source, bottom = heights(attrs)
            if scene.structure("Buildings", shape, top, bottom, min_area=2):
                scene.counts[f"buildings_{source}"] += 1
            return "Buildings"
        layer = polygon_layer(attrs)
        if layer and scene.surface(layer, shape, -.035 if layer == "Water" else -.058):
            scene.counts[layer.lower()+"_features"] += 1
        return layer

    for el in root.findall("relation"):
        attrs = tags(el)
        if attrs.get("type") != "multipolygon":
            continue
        if polygon_layer(attrs) is None and attrs.get("building","no") == "no" and attrs.get("building:part","no") == "no":
            continue
        grouped = defaultdict(list)
        for member in el.findall("member"):
            if member.get("type") == "way" and member.get("ref") in ways:
                ref = member.get("ref")
                if len(ways[ref][0]) > 1:
                    grouped[member.get("role") or "outer"].append(ref)
        outer, inner = (union_all(list(polygonize([LineString(ways[ref][0]) for ref in grouped[role]])))
                        for role in ("outer","inner"))
        if not outer.is_empty:
            layer = add_polygon(outer.difference(inner), attrs)
            used[layer].update(grouped["outer"])
            used[layer].update(grouped["inner"])

    for key,(coords,attrs) in ways.items():
        if len(coords)<2:
            continue
        closed = len(coords)>=4 and coords[0]==coords[-1]
        if closed and (polygon_layer(attrs) or attrs.get("building","no") != "no" or attrs.get("building:part","no") != "no"):
            layer = polygon_layer(attrs) or "Buildings"
            if key not in used[layer]:
                add_polygon(Polygon(coords).buffer(0), attrs)
        if attrs.get("tunnel") not in (None,"no"):
            continue
        road_type = attrs.get("highway")
        if road_type in paths:
            name = "Crosswalk" if attrs.get("footway") == "crossing" or attrs.get("cycleway") == "crossing" else "Sidewalk"
            path = LineString(coords).buffer(paths[road_type], cap_style="flat")
            if scene.surface(name, path, .038 if name == "Crosswalk" else .024):
                scene.counts[name.lower()+"_ways"] += 1
        if attrs.get("railway") in ("rail","light_rail","tram") and attrs.get("bridge") in (None,"no"):
            if scene.surface("Rail", LineString(coords).buffer(.85,cap_style="flat"), .018):
                scene.counts["rail_ways"] += 1

    for point, attrs in nodes:
        road_type = attrs.get("highway")
        if attrs.get("natural") == "tree":
            if scene.structure("Trees", point.buffer(1.8,quad_segs=2), 5.2, 1.6):
                scene.counts["tree_nodes"] += 1
        elif road_type == "traffic_signals":
            signal = box(point.x-.23,point.y-.16,point.x+.23,point.y+.16)
            if scene.polygon.covers(point):
                scene.counts["osm_traffic_signal_nodes"] += 1
                if show_osm_signal_models:
                    scene.structure("TrafficLight", signal, 5.5, 4.7)
        elif road_type == "street_lamp":
            if scene.structure("Poles", point.buffer(.12,quad_segs=1), 5.5, 0.):
                scene.counts["osm_street_lamps"] += 1


def add_facilities(scene, network, inventory):
    if inventory["projection"] != PROJECTION:
        raise ValueError("The municipal inventory does not use the district's projection.")
    stats = {}
    boundary_margin = scene.polygon.buffer(.001)
    dimensions = {"signal_mounts": ("MunicipalMounts", .20, 4.8),
                  "pedestrian_signals": ("MunicipalPedestrianSignals", .13, 2.8)}
    for name, points in inventory["features"].items():
        verified = []
        for row in points:
            x,y = row["x"],row["y"]
            point = Point(x,y)
            if not boundary_margin.covers(point):
                raise ValueError(f"A facility is outside the district: {name}.")
            if name in dimensions:
                layer, radius, height = dimensions[name]
                scene.structure(layer, point.buffer(radius,quad_segs=1), height, 0.)
            position = carla.Location(x=x,y=-y,z=0)
            waypoint = network.get_waypoint(position,project_to_road=True,lane_type=carla.LaneType.Driving)
            if waypoint is not None:
                location = waypoint.transform.location
                verified.append(math.hypot(location.x-x,-location.y-y))
        stats[name] = {"source_points":len(points),"with_nearest_driving_lane":len(verified),
                       "nearest_lane_center_distance_median_m":float(np.median(verified)) if verified else None,
                       "nearest_lane_center_distance_90th_m":float(np.percentile(verified,90)) if verified else None}
    return {"sources":inventory["sources"],"counts":inventory["counts"],"alignment":stats}


def write_tile(tile, folder):
    layers = empty_layers()
    water = union_all([v for (name,_), polys in tile.surfaces.items() if name == "Water" for v in polys])
    layers["Ground"].surface(tile.polygon.difference(water), -.08)
    for (name, z), polygons in tile.surfaces.items():
        shape = union_all(polygons)
        if name == "Vegetation":
            shape = shape.difference(water)
        layers[name].surface(shape, z)
    for name, polygon, top, bottom in tile.structures:
        layers[name].building(polygon, top, bottom)
    output = folder / f"tile_{tile.name}.glb"
    totals = write_glb(output, layers, OSM_ATTRIBUTION)
    return {"path": str(output.relative_to(folder.parent)), "area_m2": round(tile.polygon.area, 4),
            "bounds_m": list(tile.polygon.bounds), "bytes": output.stat().st_size, "layers": totals}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--osm", type=Path, required=True)
    parser.add_argument("--boundary", type=Path, required=True)
    parser.add_argument("--window", type=Path, help="Optional GeoJSON test window wholly inside Mapo-gu.")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--source-metadata", type=Path)
    parser.add_argument("--facilities", type=Path,
                        help="Optional local Seoul inventory produced by extract-mapo-facilities.py.")
    conversion = parser.add_mutually_exclusive_group()
    conversion.add_argument("--netconvert", type=Path,
                            help="Path to a standalone SUMO netconvert binary for district-scale conversion.")
    conversion.add_argument("--existing-opendrive", type=Path,
                            help="Use the OpenDRIVE from a previous build with the same source and frame.")
    parser.add_argument("--tile-m", type=float, default=600.)
    parser.add_argument("--road-step-m", type=float, default=3.)
    parser.add_argument("--graded-road-step-m", type=float,
                        help="Optional sampling step for OpenDRIVE roads with a changing elevation profile.")
    parser.add_argument("--road-collar-m", type=float, default=150.)
    args = parser.parse_args()
    graded_step = args.road_step_m if args.graded_road_step_m is None else args.graded_road_step_m
    if not (200 <= args.tile_m <= 1500 and 1 <= args.road_step_m <= 5 and 1 <= graded_step <= 5
            and 0 <= args.road_collar_m <= 1000):
        parser.error("Choose 200–1500 m tiles, 1–5 m road samples, and a collar of at most 1000 m.")
    if args.output.exists():
        parser.error("Choose a new output directory.")
    # Use the same feature conventions and origin as the existing Sangam pilot.
    helpers = runpy.run_path(str(Path(__file__).with_name("build-pilot.py")))
    region = local_boundary(args.boundary,args.window)
    root = read_source(args.osm)
    ways, points = prepare_osm(root, helpers["tags"])
    args.output.mkdir(parents=True)
    tiles = args.output / "tiles"
    tiles.mkdir()
    roads, road_total = osm_roads(root,helpers["DRIVING"],ways,region.buffer(args.road_collar_m),helpers["tags"])
    print(f"Projecting {len(ways)} complete ways. Building OpenDRIVE from {road_total} driving ways.", flush=True)
    opendrive, converter = road_network(roads, helpers["DRIVING"], args.output,
                                       args.netconvert, args.existing_opendrive)
    del roads
    district = District(region, args.tile_m)
    covered = union_all(district.geometries)
    gap = region.symmetric_difference(covered).area
    overlap = sum(tile.polygon.area for tile in district.tiles) - covered.area
    if abs(overlap) > .01 or gap > .01:
        raise ValueError(f"Tile partition error: gap {gap:.4f} m², overlap {overlap:.4f} m².")
    print(f"Preparing {len(district.tiles)} tiles across {region.area/1e6:.3f} km².", flush=True)
    make_land(district, root, ways, points, helpers, show_osm_signal_models=args.facilities is None)
    del root, ways, points
    network = carla.Map("MapoGu", opendrive.read_text(encoding="utf-8"))
    origin = network.transform_to_geolocation(carla.Location())
    if not (abs(origin.longitude-ORIGIN_LON) < 1e-6 and abs(origin.latitude-ORIGIN_LAT) < 1e-6):
        raise ValueError(f"Unexpected CARLA map origin {origin}.")
    road_counts = {"input_driving_ways": road_total, "road_segments_including_collar_and_junction_connections": 0,
                   "junctions_including_collar": 0, "waypoint_edges_including_collar": len(network.get_topology()),
                   "opendrive_signals_including_collar": 0}
    make_roads(district, opendrive_roads(opendrive, road_counts), network, args.road_step_m, graded_step)
    if not road_counts["road_segments_including_collar_and_junction_connections"]:
        raise ValueError("OSM conversion produced no OpenDRIVE roads.")
    municipal = None
    if args.facilities:
        inventory = json.loads(args.facilities.read_text())
        municipal = add_facilities(district, network, inventory)
    del network
    tile_rows = []
    for index,tile in enumerate(district.tiles,1):
        tile_rows.append(write_tile(tile,tiles))
        print(f"{index}/{len(district.tiles)} {tile.name} {tile_rows[-1]['bytes']} bytes", flush=True)
    metadata = json.loads(args.source_metadata.read_text()) if args.source_metadata else {}
    report = {"map": "MapoGu", "projection": PROJECTION, "opendrive": "MapoGu.xodr",
              "origin_lon_lat": [ORIGIN_LON,ORIGIN_LAT], "map_coordinates": "meters, X east, Y south, Z up",
              "glb_coordinates": "meters, X east, Y up, Z south", "tile_size_m": args.tile_m,
              "coverage": "test window within Mapo-gu" if args.window else "Mapo-gu boundary",
              "road_sampling_m": args.road_step_m, "area_km2": region.area/1e6,
              "graded_road_sampling_m": graded_step,
              "road_collar_m": args.road_collar_m,
              "network_converter": converter,
              "reused_opendrive": args.existing_opendrive is not None,
              "uncovered_or_excess_area_m2": gap, "overlap_area_m2": max(0,overlap),
              "terrain": "flat plane, OSM road layers supply relative grade separation",
              "features_within_boundary": dict(district.counts), "network": road_counts, "tiles": tile_rows,
              "municipal_facilities": municipal,
              "sources": {"osm": {"attribution": OSM_ATTRIBUTION,"license": OSM_LICENSE,
                                  "url": "https://www.openstreetmap.org/copyright", **metadata}}}
    write_json(args.output / "manifest.json", report)
    print(road_counts, dict(district.counts), flush=True)


if __name__ == "__main__":
    main()
