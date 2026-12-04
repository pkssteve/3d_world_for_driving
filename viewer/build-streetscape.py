"""Prepare surveyed trees and traffic scenarios for the Seoul explorer."""

import argparse
from collections import Counter, defaultdict
from contextlib import closing
from functools import lru_cache
import json
from math import hypot, isfinite
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

import numpy as np
from openpyxl import load_workbook
from pyproj import Transformer
from shapely import STRtree, points
from shapely.geometry import LineString, Point
from shapely.ops import substring


SCRIPTS = Path(__file__).resolve().parents[1] / "scripts" / "seoul"
SURVEY = runpy.run_path(str(SCRIPTS / "build-seoul-surveyed-crosswalks.py"))
TREE_SOURCE = "https://data.seoul.go.kr/dataList/OA-22904/S/1/datasetView.do"
SANGAM = (126.8938, 37.5773)


def tree_rows(path):
    workbook = load_workbook(path, read_only=True, data_only=True)
    with closing(workbook):
        for sheet in workbook:
            rows = sheet.values
            for raw in rows:
                header = [str(cell).strip() for cell in raw]
                lon = next((idx for idx, value in enumerate(header) if "경도" in value), None)
                lat = next((idx for idx, value in enumerate(header) if "위도" in value), None)
                kind = next((idx for idx, value in enumerate(header) if "수종" in value or value == "가로수명"), None)
                if lon is not None and lat is not None:
                    break
            else:
                continue
            for row in rows:
                try:
                    east, north = float(row[lon]), float(row[lat])
                except (TypeError, ValueError):
                    continue
                if not (126.7 < east < 127.3 and 37.4 < north < 37.8):
                    continue
                name = str(row[kind]) if kind is not None else ""
                yield east, north, 1 if "은행" in name else 2 if "소나무" in name or "잣나무" in name else 0


def tile_key(x, y, size):
    return int(x // size), int(y // size)


def pack_trees(path, output, project, districts, valid_tiles, size):
    rows = list(tree_rows(path))
    if not rows:
        raise ValueError("The survey workbook has no usable longitude and latitude rows.")
    xy = np.column_stack(project.transform([r[0] for r in rows], [r[1] for r in rows]))
    names, regions = list(districts), list(districts.values())
    sample, owners = STRtree(regions).query(points(xy), predicate="covered_by")
    assigned = np.full(len(rows), len(names), dtype=np.int32)
    np.minimum.at(assigned, sample, owners)
    tiles, counts, seen = defaultdict(list), Counter(), set()
    for idx, ((x, y), owner) in enumerate(zip(xy, assigned, strict=True)):
        tile = tile_key(x, y, size)
        key = (round(x, 1), round(y, 1))
        if owner == len(names) or tile not in valid_tiles or key in seen:
            continue
        seen.add(key)
        tiles[tile].append([key[0], -key[1], rows[idx][2]])
        counts[names[owner]] += 1
    if len(counts) != len(districts):
        raise ValueError("Surveyed street trees were not found in all districts.")
    with ZipFile(output, "w", compression=ZIP_DEFLATED, compresslevel=4) as archive:
        for (x, y), values in sorted(tiles.items()):
            archive.writestr(f"tile_{x}_{y}.json", json.dumps(values, separators=(",", ":")))
    return {"valid_rows": len(rows), "by_district": counts, "trees": len(seen), "tiles": len(tiles)}


def load_ground_roads(path):
    roads, origins = [], []
    allowed = {"primary", "secondary", "tertiary", "residential", "unclassified"}
    with ZipFile(path) as archive, archive.open("seoul-motor-ways.ndjson") as items:
        for data in items:
            road = json.loads(data)
            tags = road["tags"]
            if (tags.get("highway") not in allowed or tags.get("tunnel") not in (None, "no")
                    or tags.get("bridge") not in (None, "no") or tags.get("layer") not in (None, "0")
                    or tags.get("oneway") not in (None, "no", "0", "false")):
                continue
            line = LineString(road["xy_m"])
            if line.length >= 50.:
                roads.append(line)
                origins.append(road)
    return roads, origins


def crossing_axis(geometry):
    rectangle = geometry.minimum_rotated_rectangle
    if rectangle.geom_type != "Polygon":
        return None
    xy = np.asarray(rectangle.exterior.coords)[:4]
    edges = np.roll(xy, -1, axis=0) - xy
    lengths = np.linalg.norm(edges, axis=1)
    which = np.argmax(lengths)
    long, short = lengths[which], lengths.min()
    if not 6 <= long <= 25 or not 1.5 <= short <= 8. or long / short < 1.25:
        return None
    center = xy.mean(axis=0)
    axis = edges[which] / long
    ends = [center - axis * (long / 2 + .65), center + axis * (long / 2 + .65)]
    return Point(center), axis, short, ends


def distance_to_signal(mount_index, lane, point):
    mounts = mount_index.query(point, predicate="dwithin", distance=16.)
    if not len(mounts):
        return None
    choices = [mount_index.geometries[int(index)] for index in mounts]
    return min(choices, key=lambda pos: pos.distance(point) + max(0., 2.6 - pos.distance(lane)) * 2.)


def movement_scenarios(world, paint, facilities, polygons, locations, districts, projection, size):
    current, _, _ = SURVEY["current_locations"](locations, projection)
    identities, geometry, _, _ = SURVEY["matched_crossings"](polygons, current, districts, projection)
    roads, sources = load_ground_roads(world / "seoul-motor-ways.zip")
    road_index = STRtree(roads)
    with ZipFile(facilities) as source:
        observed = json.loads(source.read("facility-locations.json"))
    if observed["projection"] != projection:
        raise ValueError("Facility coordinates differ from the world projection.")
    mounts = observed["municipal_facilities"]["signal_mounts"]
    mount_index = STRtree(points([(p["x"], p["y"]) for p in mounts]))
    candidates = defaultdict(list)
    with TemporaryDirectory() as scratch, ZipFile(paint) as archive:
        target = Path(scratch) / "stripe.glb"
        members = set(archive.namelist())

        @lru_cache(maxsize=64)
        def stripe_index(tx, ty):
            name = f"tiles/tile_{tx}_{ty}.glb"
            if name not in members:
                return None
            target.write_bytes(archive.read(name))
            return SURVEY["mesh_index"](SURVEY["read_glb"](target).get("Crosswalk"))

        for (identity, district), polygon in zip(identities, geometry, strict=True):
            crossing = crossing_axis(polygon)
            if crossing is None:
                continue
            center, axis, short, ends = crossing
            stripes = stripe_index(*tile_key(center.x, center.y, size))
            if stripes is None or not len(stripes.query(center, predicate="dwithin", distance=2.)):
                continue
            choices = []
            for index in road_index.query(center, predicate="dwithin", distance=3.):
                road = roads[index]
                at = road.project(center)
                if min(at, road.length - at) < 22:
                    continue
                a, b = road.interpolate(at - 2.), road.interpolate(at + 2.)
                dx, dy = b.x - a.x, b.y - a.y
                length = hypot(dx, dy)
                if length < 1. or abs((dx * axis[0] + dy * axis[1]) / length) > .52:
                    continue
                support = distance_to_signal(mount_index, road, center)
                if support is not None:
                    choices.append((road.distance(center), index, at, support))
            if not choices:
                continue
            _, index, at, mount = min(choices, key=lambda item: (item[0], item[1]))
            road = roads[index]
            start, finish = max(0., at - 58.), min(road.length, at + 58.)
            path = substring(road, start, finish)
            street = sources[index]
            lanes = street["tags"].get("lanes", "2")
            offset = 1.55 if lanes == "2" else 1.8
            pack = lambda xy: [round(float(xy[0]), 2), round(-float(xy[1]), 2)]
            candidates[district].append({
                "id": identity, "district": district, "road": street["id"],
                "center": pack((center.x, center.y)), "mount": pack((mount.x, mount.y)),
                "path": [pack(xy) for xy in path.coords],
                "crossStation": round(at - start, 2), "laneOffset": offset,
                "stopOffset": round(max(6.5, short / 2 + 4.), 2), "walk": [pack(xy) for xy in ends],
            })
    return candidates


def distribute(candidates, districts, project):
    selected = []
    for name, polygon in districts.items():
        target = Point(project.transform(*SANGAM)) if name == "마포구" else polygon.representative_point()
        others = sorted(candidates[name], key=lambda row: hypot(row["center"][0] - target.x, row["center"][1] + target.y))
        chosen = []
        for row in others:
            x, z = row["center"]
            if any(hypot(x - old["center"][0], z - old["center"][1]) < 220. for old in selected + chosen):
                continue
            chosen.append(row)
            if len(chosen) == 4:
                break
        selected.extend(chosen)
    return selected


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--world", type=Path, required=True)
    parser.add_argument("--trees", type=Path, required=True)
    parser.add_argument("--paint", type=Path, required=True)
    parser.add_argument("--facilities", type=Path, required=True)
    parser.add_argument("--crosswalk-polygons", type=Path, required=True)
    parser.add_argument("--crosswalk-locations", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    manifest = json.loads((args.world / "manifest.json").read_text())
    districts = SURVEY["ADMIN"]["districts"](args.world / "seoul-boundaries.geojson")
    projection, size = manifest["projection"], manifest["tile_size_m"]
    project = Transformer.from_crs(4326, projection, always_xy=True)
    valid_tiles = {tuple(map(int, Path(row["path"]).stem.split("_")[1:])) for row in manifest["tiles"]}
    args.output.mkdir(parents=True, exist_ok=True)
    trees = pack_trees(args.trees, args.output / "seoul-street-trees.zip", project, districts, valid_tiles, size)
    print(f"{trees['trees']:,} distinct trees in {trees['tiles']} tiles.", flush=True)
    candidates = movement_scenarios(args.world, args.paint, args.facilities, args.crosswalk_polygons,
                                    args.crosswalk_locations, districts, projection, size)
    chosen = distribute(candidates, districts, project)
    counts = Counter(row["district"] for row in chosen)
    if len(counts) != len(districts):
        raise ValueError(f"Traffic scenarios still missing in {', '.join(set(districts) - counts.keys())}.")
    (args.output / "traffic-scenes.json").write_text(json.dumps(chosen, ensure_ascii=False, separators=(",", ":")) + "\n")
    (args.output / "streetscape-report.json").write_text(json.dumps({
        "trees": trees, "tree_source": TREE_SOURCE, "traffic_sites": len(chosen), "sites_by_district": counts,
        "candidates_by_district": {name: len(choices) for name, choices in candidates.items()},
        "scope": "Surveyed tree and crosswalk locations, nearby surveyed signal furniture, ground OSM two-way routes. "
                 "Traffic timings, dwell and participants are simulated.",
    }, ensure_ascii=False, indent=2) + "\n")
    print(f"{len(chosen)} simulated crossing sites in {len(counts)} districts.", flush=True)


if __name__ == "__main__":
    main()
