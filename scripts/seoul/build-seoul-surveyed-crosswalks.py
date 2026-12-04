"""Add road-supported crosswalk paint from Seoul polygons paired with current facilities."""

import argparse
from collections import Counter, defaultdict
from contextlib import closing
import json
from math import isfinite
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory
from zipfile import ZipFile, ZIP_DEFLATED

import numpy as np
from openpyxl import load_workbook
from pyproj import CRS, Transformer
import shapefile
from shapely import STRtree, make_valid, polygons, union_all
from shapely.geometry import Point, box, shape
from shapely.ops import transform

from _output import write_json
from _tile_mesh import empty_layers, parts, read_glb, write_glb


HERE = Path(__file__).resolve().parent
ADMIN = runpy.run_path(str(HERE / "audit-seoul-municipal.py"))
MAPO = runpy.run_path(str(HERE / "stage-mapo-official-crosswalk-supplement.py"))


def current_locations(path, projection):
    forward = Transformer.from_crs("EPSG:5186", projection, always_xy=True)
    workbook = load_workbook(path, read_only=True, data_only=True)
    locations = {}
    conflicting = set()
    invalid_coordinates = 0
    with closing(workbook):
        for worksheet in workbook:
            rows = iter(worksheet.iter_rows(values_only=True))
            for header in rows:
                fields = tuple(str(value).strip() for value in header)
                if {"횡단보도관리번호", "X좌표", "Y좌표"} <= set(fields):
                    break
            else:
                continue
            identity, x, y = (fields.index(key) for key in ("횡단보도관리번호", "X좌표", "Y좌표"))
            for row in rows:
                if not row[identity]:
                    continue
                try:
                    xy = forward.transform(float(row[x]), float(row[y]))
                    if not all(map(isfinite, xy)):
                        raise ValueError("Non-finite projected coordinate.")
                except (TypeError, ValueError):
                    invalid_coordinates += 1
                    continue
                key = str(row[identity]).strip()
                if key in conflicting:
                    continue
                point = Point(xy)
                if key in locations and locations[key].distance(point) > 2.:
                    locations.pop(key)
                    conflicting.add(key)
                else:
                    locations[key] = point
    if not locations:
        raise ValueError("Current Seoul crosswalk ID and coordinate columns were not found.")
    return locations, len(conflicting), invalid_coordinates


def matched_crossings(source, locations, districts, projection):
    identities, geometry, counts_by_district = [], [], Counter()
    totals = Counter()
    names = list(districts)
    district_index = STRtree(list(districts.values()))
    with ZipFile(source) as archive:
        declared = CRS.from_wkt(archive.read("A004_A.prj").decode("ascii"))
        forward = Transformer.from_crs(declared, projection, always_xy=True).transform
        with archive.open("A004_A.shp") as shp, archive.open("A004_A.dbf") as dbf:
            with shapefile.Reader(shp=shp, dbf=dbf, encoding="cp949") as reader:
                for item in reader.iterShapeRecords():
                    totals["surveyed_polygons"] += 1
                    key = str(item.record["MGRNU"]).strip()
                    center = locations.get(key)
                    if center is None:
                        continue
                    owners = district_index.query(center, predicate="covered_by")
                    if not len(owners):
                        continue
                    totals["id_matches_in_seoul"] += 1
                    geom = make_valid(transform(forward, shape(item.shape.__geo_interface__)))
                    if geom.geom_type not in ("Polygon", "MultiPolygon") or not 3. <= geom.area <= 350.:
                        totals["unsupported_polygon_shapes"] += 1
                        continue
                    if geom.distance(center) > 2.:
                        totals["center_more_than_2m_away"] += 1
                        continue
                    owner = names[min(owners)]
                    identities.append((key, owner))
                    geometry.append(geom)
                    counts_by_district[owner] += 1
    return identities, geometry, counts_by_district, totals


def mesh_index(entry, filter_faces=None):
    if entry is None:
        return STRtree([])
    vertices, indices = entry
    faces = vertices[indices]
    if filter_faces is not None:
        faces = faces[filter_faces(faces)]
    return STRtree(polygons(faces[:, :, [0, 2]] * [1, -1]))


def polygon_area(geometry):
    return union_all(list(parts(geometry)), grid_size=.001)


def footprint(tree, within):
    return polygon_area(union_all(tree.geometries[tree.query(within, predicate="intersects")], grid_size=.001))


def render_tile(meshes, bounds, source, ids, stats, rendered_ids, rendered_by_district):
    ground = mesh_index(meshes.get("Road"), lambda faces: np.max(np.abs(faces[:, :, 1] - .007), axis=1) < .003)
    raised = mesh_index(meshes.get("Road"), lambda faces: np.max(np.abs(faces[:, :, 1] - .007), axis=1) >= .003)
    crossing = mesh_index(meshes.get("Crosswalk"))
    blockers = [mesh_index(meshes.get(name)) for name in ("Buildings", "Water", "Rail")]
    tiles = box(*bounds)
    paint = []
    for index in source.query(tiles, predicate="intersects"):
        original = source.geometries[index]
        clipped = polygon_area(original.intersection(tiles, grid_size=.001))
        if clipped.area < .4:
            continue
        support = footprint(ground, clipped).buffer(-.004, join_style="mitre")
        supported = polygon_area(clipped.intersection(support, grid_size=.001))
        if supported.area < .75 * clipped.area:
            stats["insufficient_ground_fragments"] += 1
            continue
        excluded = union_all([footprint(tree, supported) for tree in (raised, crossing, *blockers)], grid_size=.001)
        wanted = polygon_area(supported.difference(excluded.buffer(.004), grid_size=.001))
        if wanted.area < .4:
            stats["existing_paint_or_obstructed_fragments"] += 1
            continue
        if original.minimum_rotated_rectangle.geom_type != "Polygon":
            continue
        striped = polygon_area(MAPO["stripe_footprints"](original, wanted))
        if striped.area < .1:
            continue
        paint.append(striped)
        key, district = ids[index]
        if key not in rendered_ids:
            rendered_ids.add(key)
            rendered_by_district[district] += 1
        stats["painted_area_m2"] += striped.area
    return paint


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--world", type=Path, required=True)
    parser.add_argument("--polygons", type=Path, required=True)
    parser.add_argument("--locations", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--scratch", type=Path)
    args = parser.parse_args()
    manifest = json.loads((args.world / "manifest.json").read_text())
    projection = manifest["projection"]
    districts = ADMIN["districts"](args.world / "seoul-boundaries.geojson")
    locations, conflicts, invalid = current_locations(args.locations, projection)
    ids, geometries, matched_by_district, stats = matched_crossings(args.polygons, locations, districts, projection)
    if not geometries:
        raise ValueError("No survey polygons passed the current location and geometry checks.")
    source = STRtree(geometries)
    print(f"Read {len(locations):,} current locations and {len(geometries):,} matched polygon records.", flush=True)
    args.output.mkdir(parents=True, exist_ok=False)
    rendered_ids, rendered_by_district = set(), Counter()
    tiles_by_bundle = defaultdict(list)
    for row in manifest["tiles"]:
        tiles_by_bundle[row["bundle"]].append(row)
    overlay = args.output / "seoul-surveyed-crosswalk-overlay.zip"
    with TemporaryDirectory(dir=args.scratch) as tmp, ZipFile(overlay, "w", compression=ZIP_DEFLATED) as output:
        incoming = Path(tmp) / "base.glb"
        target = Path(tmp) / "crosswalk.glb"
        for name, rows in sorted(tiles_by_bundle.items()):
            with ZipFile(args.world / name) as archive:
                for row in rows:
                    if "Road" not in row["layers"]:
                        continue
                    incoming.write_bytes(archive.read(row["path"]))
                    strips = render_tile(read_glb(incoming), row["bounds_m"], source, ids, stats,
                                         rendered_ids, rendered_by_district)
                    if not strips:
                        continue
                    layers = empty_layers()
                    layers["Crosswalk"].surface(union_all(strips, grid_size=.001), .039)
                    if not layers["Crosswalk"].indices:
                        continue
                    write_glb(target, layers, "Seoul Metropolitan Government Open Data. OSM road support © OpenStreetMap contributors.")
                    if set(read_glb(target)) != {"Crosswalk"}:
                        raise ValueError(f"Crosswalk overlay failed GLB readback for {row['path']}.")
                    output.write(target, row["path"])
                    target.unlink()
                    stats["tiles"] += 1
            print(f"{name}: {len(rendered_ids):,} distinct crossings painted", flush=True)
    with ZipFile(overlay) as archive:
        if archive.testzip() is not None or len(archive.namelist()) != stats["tiles"]:
            raise ValueError("Crosswalk overlay archive failed readback.")
    write_json(args.output / "crosswalk-overlay-report.json", {
        "sources": [
            {"url": "https://data.seoul.go.kr/dataList/OA-15554/F/1/datasetView.do", "sha256": ADMIN["sha256"](args.polygons)},
            {"url": "https://data.seoul.go.kr/dataList/OA-23081/F/1/datasetView.do", "sha256": ADMIN["sha256"](args.locations)},
        ],
        "current_location_ids": len(locations), "excluded_conflicting_ids": conflicts,
        "excluded_rows_with_missing_or_invalid_coordinates": invalid, "matched_polygon_records": len(ids),
        "painted_distinct_ids": len(rendered_ids), "matched_by_district": matched_by_district,
        "painted_by_district": rendered_by_district, "stats": stats, "overlay_sha256": ADMIN["sha256"](overlay),
        "scope": "Surveyed XY boundaries with a simulated stripe pattern over ground-level road support. "
                 "Native pedestrian and signal behaviour require a separate check.",
    })
    print(f"Verified {len(rendered_ids):,} crossings in {len(rendered_by_district)} districts.", flush=True)


if __name__ == "__main__":
    main()
