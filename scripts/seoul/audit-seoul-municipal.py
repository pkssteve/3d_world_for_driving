"""Inventory Seoul municipal markings and traffic facilities in the shared 3D coordinate frame."""

import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

from pyproj import CRS, Transformer
import shapefile
from shapely import STRtree, union_all
from shapely.geometry import Point, box, shape
from shapely.ops import transform

from _district_geo import PROJECTION
from _output import write_json
from _tile_mesh import empty_layers, read_glb, write_glb


HERE = Path(__file__).resolve().parent
MUNICIPAL_POINTS = runpy.run_path(str(HERE / "extract-mapo-facilities.py"))
CITY_MARKINGS = "https://data.seoul.go.kr/dataList/OA-15537/S/1/datasetView.do"
LAYERS = {"signal_mounts": ("MunicipalMounts", .24, 5.3),
          "pedestrian_signals": ("MunicipalPedestrianSignals", .12, 3.0)}
TILE_SIZE = 1000


def sha256(path):
    value = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(chunk)
    return value.hexdigest()


def districts(boundaries):
    project = Transformer.from_crs(4326, PROJECTION, always_xy=True)
    data = json.loads(boundaries.read_text(encoding="utf-8"))
    return {row["properties"]["name"]: transform(project.transform, shape(row["geometry"]))
            for row in data["features"]}


def marking_inventory(source, names, geometries, index, out):
    counts = {name: Counter() for name in names}
    with ZipFile(source) as archive:
        shp, = [name for name in archive.namelist() if name.lower().endswith(".shp")]
        source_crs = CRS.from_wkt(archive.read(shp[:-4] + ".prj").decode("ascii"))
        project = Transformer.from_crs(source_crs, PROJECTION, always_xy=True)
        with archive.open(shp) as stream, shapefile.Reader(shp=stream) as records:
            for row in records.iterShapes():
                raw = shape(row.__geo_interface__)
                line = transform(project.transform, raw)
                for district in index.query(line, predicate="intersects"):
                    intersection = line.intersection(geometries[district])
                    length = intersection.length
                    if length > .01:
                        item = counts[names[district]]
                        item["municipal_marking_features"] += 1
                        item["municipal_marking_length_m"] += length
        print(f"Read municipal markings for {len(names)} districts", flush=True)
    out["markings"] = {"url": CITY_MARKINGS, "sha256": sha256(source), "crs": source_crs.to_string()}
    return counts


def facility_mesh(facilities, archive_path, scratch):
    tiles = defaultdict(empty_layers)
    for key, (layer, radius, height) in LAYERS.items():
        for row in facilities[key]:
            x, y = row["x"], row["y"]
            tile = tiles[int(x // TILE_SIZE), int(y // TILE_SIZE)]
            tile[layer].building(box(x-radius, y-radius, x+radius, y+radius), height, height-.45)
    with ZipFile(archive_path, "w", compression=ZIP_DEFLATED, compresslevel=4) as archive:
        for (x, y), tile in sorted(tiles.items()):
            path = scratch / f"tile_{x}_{y}.glb"
            totals = write_glb(path, tile, "Seoul Metropolitan Government open data")
            if totals.keys() != read_glb(path).keys():
                raise ValueError(f"Missing mesh layer in {path}.")
            archive.write(path, path.name)
            path.unlink()
        inventory = json.dumps({"projection": PROJECTION, "municipal_facilities": facilities},
                               ensure_ascii=False, separators=(",", ":"))
        archive.writestr("facility-locations.json", inventory.encode())
    with ZipFile(archive_path) as archive:
        if archive.testzip() is not None:
            raise ValueError("Failed reading municipal facility tiles.")
    return len(tiles)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--boundaries", type=Path, required=True)
    parser.add_argument("--markings", type=Path, required=True)
    parser.add_argument("--mounts", type=Path, required=True)
    parser.add_argument("--crossings", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--scratch", type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    selected = districts(args.boundaries)
    names, polygons = list(selected), list(selected.values())
    spatial_index = STRtree(polygons)
    city = union_all(polygons)
    provenance = {}
    counts = marking_inventory(args.markings, names, polygons, spatial_index, provenance)
    features, source_counts = MUNICIPAL_POINTS["district_points"](city, args.mounts, args.crossings, "EPSG:5186")
    provenance["signal_mounts"] = {"url": MUNICIPAL_POINTS["MOUNTS_URL"], "sha256": sha256(args.mounts)}
    provenance["pedestrian"] = {"url": MUNICIPAL_POINTS["PEDESTRIAN_URL"], "sha256": sha256(args.crossings)}
    for layer, rows in features.items():
        for row in rows:
            matches = spatial_index.query(Point(row["x"], row["y"]), predicate="covered_by")
            if len(matches):
                counts[names[min(matches)]][layer] += 1
    for name, count in counts.items():
        if not count["municipal_marking_features"] or not count["signal_mounts"]:
            raise ValueError(f"Missing reference markings or signal mounts in {name}.")
    with TemporaryDirectory(dir=args.scratch) as temporary:
        archive = args.output / "seoul-municipal-facilities.zip"
        tiles = facility_mesh(features, archive, Path(temporary))
    report = {"district_count": len(counts), "districts": counts, "source_counts": source_counts,
              "sources": provenance, "projection": PROJECTION, "tile_size_m": TILE_SIZE,
              "facility_overlay_tiles": tiles, "facility_overlay": archive.name, "sha256": sha256(archive),
              "scope": "Separate geometry layer for municipal mounts and pedestrian signals, coordinate inventory "
                       "for crosswalks, survey marking counts and lengths. Traffic phases and lane alignment "
                       "are outside this build."}
    write_json(args.output / "municipal-coverage.json", report)
    print(f"Verified {tiles} facility tiles and marking coverage across {len(counts)} districts", flush=True)


if __name__ == "__main__":
    main()
