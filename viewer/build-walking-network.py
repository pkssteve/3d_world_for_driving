"""Extract Seoul pedestrian routes, excluding ground-level carriageways and buildings."""
import argparse
from collections import Counter, defaultdict
import json
from math import floor, hypot, sqrt
from pathlib import Path
from zipfile import ZipFile

import osmium
from pyproj import Transformer
from shapely import STRtree, make_valid, union_all
from shapely.geometry import LineString, Point, Polygon, shape
from shapely.ops import transform

from road_width import road_width


PATHS = {"footway", "path", "pedestrian", "steps"}
RESIDENTIAL = {"apartments", "residential", "house", "detached", "terrace", "semidetached_house", "dormitory"}
COMMERCIAL = {"commercial", "retail", "office", "supermarket", "mall", "hotel", "kiosk"}
AREA_WEIGHTS = {"apartments": 2.5, "business": 2.5, "homes": 1.6, "other": 1.0}
CELL = 100


def components(shape, kind):
    if shape.geom_type == kind and not shape.is_empty:
        yield shape
    elif shape.geom_type in ("MultiLineString", "MultiPolygon", "GeometryCollection"):
        for piece in shape.geoms:
            yield from components(piece, kind)


def allowed(tags):
    kind = tags.get("highway")
    if (tags.get("foot") == "no" or tags.get("access") == "no" or tags.get("layer", "0") != "0" or
            tags.get("tunnel") not in (None, "no") or tags.get("bridge") not in (None, "no") or
            tags.get("footway") in ("crossing", "traffic_island") or tags.get("area") == "yes"):
        return False
    return kind in PATHS or kind == "cycleway" and tags.get("foot") in ("designated", "yes")


def building_class(tags):
    kind = tags.get("building", "")
    use = (tags.get("building:use") or "").split(";")[0]
    if kind == "apartments" or use == "apartments":
        return "apartments"
    if kind in RESIDENTIAL or use in RESIDENTIAL:
        return "homes"
    if kind in COMMERCIAL or use in COMMERCIAL:
        return "business"
    return "other"


def candidates(pbf, project, lonlat_bounds):
    west, south, east, north = lonlat_bounds
    local = {}
    walk, buildings, use_areas, lane_tags = [], [], [], {}
    for item in osmium.FileProcessor(str(pbf)):
        if item.is_node() and item.location.valid():
            lon, lat = item.lon, item.lat
            if west <= lon <= east and south <= lat <= north:
                local[item.id] = lon, lat
            continue
        if not item.is_way():
            continue
        tags = item.tags
        is_walk = allowed(tags)
        is_building = tags.get("building", "no") not in ("no", "roof") and item.is_closed()
        landuse = tags.get("landuse") if item.is_closed() else None
        if not (is_walk or is_building or landuse in ("residential", "retail", "commercial") or
                tags.get("lanes:forward") or tags.get("lanes:backward")):
            continue
        coords = [local.get(n.ref) for n in item.nodes]
        if len(coords) < 2 or any(c is None for c in coords):
            continue
        directions = [tags.get("lanes:forward", ""), tags.get("lanes:backward", ""), tags.get("lanes:both_ways", "")]
        if any(directions):
            lane_tags[item.id] = directions
        if not (is_walk or is_building or landuse in ("residential", "retail", "commercial")):
            continue
        x, y = project.transform(*zip(*coords))
        xy = list(zip(x, y))
        if is_walk:
            walk.append((item.id, tags["highway"], xy))
        if (is_building or landuse in ("residential", "retail", "commercial")) and len(xy) >= 4:
            floor_ = tags.get("building:levels", "")
            levels = min(24., max(1., float(floor_))) if floor_.replace(".", "", 1).isdigit() else 1.
            polygon = make_valid(Polygon(xy))
            for polygon in components(polygon, "Polygon"):
                if polygon.area < 5.:
                    continue
                if is_building:
                    buildings.append((polygon, building_class(tags), levels))
                if landuse in ("residential", "retail", "commercial"):
                    use_areas.append((polygon, "homes" if landuse == "residential" else "business"))
    return walk, buildings, use_areas, lane_tags


def swept_road_surfaces(path):
    surfaces = []
    with ZipFile(path) as archive, archive.open("seoul-motor-ways.ndjson") as rows:
        for line in rows:
            road = json.loads(line)
            tags = road["tags"]
            if (tags.get("tunnel") not in (None, "no") or tags.get("bridge") not in (None, "no")
                    or tags.get("layer", "0") not in ("0", "+0")):
                continue
            width = road_width(tags)
            if not tags.get("width") and not tags.get("lanes"):
                width = {"motorway": 11., "trunk": 9.5, "service": 3.4}.get(tags["highway"], width)
            geom = LineString(road["xy_m"]).simplify(.35)
            surfaces.append(geom.buffer(width / 2 + .47, cap_style="flat", quad_segs=2))
    return surfaces


def use_index(buildings, use_areas):
    density = defaultdict(Counter)
    tally = Counter()
    landuses = STRtree([area for area, _ in use_areas])
    for polygon, category, levels in buildings:
        center = polygon.representative_point()
        if category == "other":
            choices = landuses.query(center, predicate="covered_by")
            if len(choices):
                category = use_areas[int(choices[0])][1]
        tally[category] += 1
        key = floor(center.x / CELL), floor(center.y / CELL)
        density[key][category] += sqrt(min(2200., polygon.area)) * sqrt(levels) * AREA_WEIGHTS[category] / 12
    return density, tally


def mesh(walk, buildings, uses, district_names, districts, road_polygons, city):
    roads = STRtree(road_polygons)
    building_shapes = [shape.buffer(.25) for shape, _, _ in buildings]
    structures = STRtree(building_shapes)
    centers, edges, ids = [], [], {}
    counts = defaultdict(Counter)
    path_length = 0.
    seen = set()
    excluded_road = excluded_buildings = 0.

    def node(x, y):
        # Coordinates from the same intersection or clipped boundary share one node.
        key = (round(x, 2), round(y, 2))
        if key not in ids:
            ids[key] = len(centers)
            centers.append([key[0], -key[1], []])
        return ids[key]

    def population(x, y):
        i, j = floor(x / CELL), floor(y / CELL)
        total = Counter()
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                total.update({k: val for k, val in uses.get((i+dx,j+dy), {}).items()})
        score = sum(total.values())
        # The route remains available in parks. Housing and commercial footprints add actors nearby.
        return round(.45 + min(3.15, sqrt(score / 14.)), 2), (total.most_common(1)[0][0] if total else "park")

    for way, kind, xy in walk:
        line = LineString(xy)
        if line.length < .5 or not city.intersects(line):
            continue
        src = line if city.covers(line) else line.intersection(city)
        blocked = roads.query(src, predicate="intersects")
        clear = src.difference(union_all([road_polygons[i] for i in blocked])) if len(blocked) else src
        excluded_road += max(0., src.length - clear.length)
        pots = structures.query(clear, predicate="intersects")
        safe = clear.difference(union_all([building_shapes[i] for i in pots])) if len(pots) else clear
        excluded_buildings += max(0., clear.length - safe.length)
        for fragment in components(safe, "LineString"):
            if fragment.length < 1.5:
                continue
            points = list(fragment.coords)
            for a, b in zip(points, points[1:]):
                length = hypot(a[0] - b[0], a[1] - b[1])
                if length < .15:
                    continue
                x, y = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
                district = districts.query(Point(x, y), predicate="covered_by")
                if not len(district):
                    continue
                u, v = node(*a), node(*b)
                key = tuple(sorted((u, v)))
                if u == v or key in seen:
                    continue
                seen.add(key)
                weight, category = population(x, y)
                edge = len(edges)
                centers[u][2].append(edge)
                centers[v][2].append(edge)
                edges.append([u, v, weight, way])
                path_length += length
                counts[district_names[int(district[0])]].update({category: 1, "edges": 1, kind: 1})
    return centers, edges, counts, path_length, excluded_road, excluded_buildings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scene", type=Path)
    parser.add_argument("pbf", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("lane_tags", type=Path)
    parser.add_argument("report", type=Path)
    args = parser.parse_args()
    manifest = json.loads((args.scene / "manifest.json").read_text())
    features = json.loads((args.scene / "seoul-boundaries.geojson").read_text())["features"]
    project = Transformer.from_crs(4326, manifest["projection"], always_xy=True)
    polygons = [shape(item["geometry"]) for item in features]
    bounds = union_all(polygons).bounds
    bounds = [c + (-.017 if i < 2 else .017) for i, c in enumerate(bounds)]
    names = [f["properties"]["name"] for f in features]
    transformed = [transform(project.transform, p) for p in polygons]
    paths, buildings, landuse, directional = candidates(args.pbf, project, bounds)
    args.lane_tags.write_text(json.dumps(directional, separators=(",", ":")))
    print(f"Extracted {len(paths)} paths and {len(buildings)} building polygons", flush=True)
    density, categories = use_index(buildings, landuse)
    result = mesh(paths, buildings, density, names, STRtree(transformed),
                  swept_road_surfaces(args.scene / "seoul-motor-ways.zip"), union_all(transformed))
    nodes, edges, district_counts, total, road_cut, building_cut = result
    if len(district_counts) != 25 or not any(row["apartments"] for row in district_counts.values()):
        raise ValueError("The extracted walking network has incomplete Seoul coverage.")
    args.output.write_text(json.dumps({"nodes": nodes, "edges": edges}, separators=(",", ":")))
    args.report.write_text(json.dumps({"districts": district_counts, "vertices": len(nodes),
        "segments": len(edges), "route_km": round(total/1000, 2), "road_excluded_km": round(road_cut/1000, 2),
        "building_excluded_km": round(building_cut/1000, 2), "building_categories": categories,
        "source": "https://www.openstreetmap.org/copyright"}, ensure_ascii=False, indent=2)+"\n")
    print(f"Built {len(edges)} street-free walking segments across {len(district_counts)} districts, {total/1000:.2f} km.")


if __name__ == "__main__":
    main()
