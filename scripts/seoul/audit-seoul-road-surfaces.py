"""Sample the published Seoul marking survey against exported 3D road surfaces in all districts."""

import argparse
from collections import Counter, defaultdict
from contextlib import ExitStack
from functools import lru_cache
import json
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import numpy as np
from pyproj import CRS, Transformer
import shapefile
from shapely import STRtree, points, polygons
from shapely.geometry import shape
from shapely.ops import transform

from _output import write_json
from _tile_mesh import read_glb


HERE = Path(__file__).resolve().parent
MARKINGS = runpy.run_path(str(HERE / "audit-mapo-municipal-markings.py"))
ADMIN = runpy.run_path(str(HERE / "audit-seoul-municipal.py"))


def survey_samples(source, names, districts, stride, resolution, projection):
    district_index = STRtree(districts)
    grouped = defaultdict(list)
    with ZipFile(source) as archive:
        member, = [key for key in archive.namelist() if key.lower().endswith(".shp")]
        source_crs = CRS.from_wkt(archive.read(member[:-4] + ".prj").decode("ascii"))
        forward = Transformer.from_crs(source_crs, projection, always_xy=True)
        with archive.open(member) as stream, shapefile.Reader(shp=stream) as reader:
            for i, row in enumerate(reader.iterShapes()):
                if i % stride:
                    continue
                parts = list(MARKINGS["line_parts"](shape(row.__geo_interface__)))
                if not parts:
                    continue
                line = max(parts, key=lambda part: part.length)
                sample = transform(forward.transform, line.interpolate(.5, normalized=True))
                owners = district_index.query(sample, predicate="covered_by")
                if not len(owners):
                    continue
                grid = int(sample.x // resolution), int(sample.y // resolution)
                grouped[grid].append((sample.x, -sample.y, names[min(owners)]))
    return grouped


def surface_distances(tiles, groups, world, scratch, distance_limit, layer="Road", overlay=None):
    with ExitStack() as stack:
        bundles = {name: stack.enter_context(ZipFile(world / name))
                   for name in {item["bundle"] for item in tiles.values()}}

        supplemental = stack.enter_context(ZipFile(overlay)) if overlay else None
        supplemental_paths = set(supplemental.namelist()) if supplemental else set()

        def triangles(archive, path):
            scratch.write_bytes(archive.read(path))
            surface = read_glb(scratch).get(layer)
            if surface is None:
                return np.empty(0, dtype=object)
            vertices, faces = surface
            return polygons(vertices[faces][:, :, [0, 2]])

        @lru_cache(maxsize=24)
        def layer_triangles(key):
            row = tiles[key]
            path = row["path"]
            base = triangles(bundles[row["bundle"]], path)
            if path in supplemental_paths:
                return np.concatenate((base, triangles(supplemental, path)))
            return base

        for key, observations in groups.items():
            sample_xy = np.array([(x, y) for x, y, _ in observations])
            distances = np.full(len(observations), np.inf)
            if key in tiles:
                x, y = key
                neighbors = [(x + dx, y + dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1)]
                candidates = np.concatenate([layer_triangles(k) for k in neighbors if k in tiles])
                if len(candidates):
                    indices, measurements = STRtree(candidates).query_nearest(
                        points(sample_xy), max_distance=distance_limit, return_distance=True, all_matches=False
                    )
                    distances[indices[0]] = measurements
            yield observations, distances, key not in tiles


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--world", type=Path, required=True)
    parser.add_argument("--markings", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--scratch", type=Path)
    parser.add_argument("--stride", type=int, default=8)
    args = parser.parse_args()
    if args.stride < 1:
        parser.error("Choose a positive stride.")
    manifest = json.loads((args.world / "manifest.json").read_text())
    district_map = ADMIN["districts"](args.world / "seoul-boundaries.geojson")
    names, districts = list(district_map), list(district_map.values())
    groups = survey_samples(args.markings, names, districts, args.stride,
                            manifest["tile_size_m"], manifest["projection"])
    tiles = {tuple(map(int, Path(item["path"]).stem.split("_")[1:])): item for item in manifest["tiles"]}
    limits = (1, 2, 3, 5, 10, 20)
    counts = {name: Counter(samples=0, on_road_surface=0, missing_tile=0,
                           **{f"within_{limit}_m": 0 for limit in limits}) for name in names}
    with TemporaryDirectory(dir=args.scratch) as tmp:
        scratch = Path(tmp) / "tile.glb"
        for index, (observations, distances, missing_tile) in enumerate(
                surface_distances(tiles, groups, args.world, scratch, max(limits)), start=1):
            for (_, _, district), distance in zip(observations, distances, strict=True):
                row = counts[district]
                row["samples"] += 1
                row["missing_tile"] += int(missing_tile)
                row["on_road_surface"] += int(distance == 0)
                for limit in limits:
                    row[f"within_{limit}_m"] += int(distance <= limit)
            if index % 100 == 0:
                print(f"Checked {index}/{len(groups)} survey tiles", flush=True)
    for name, values in counts.items():
        if not values["samples"]:
            raise ValueError(f"No sampled municipal marking in {name}.")
        values["off_road_surface"] = values["samples"] - values["on_road_surface"]
    totals = sum(counts.values(), Counter())
    report = {
        "reference": MARKINGS["SOURCE"], "reference_sha256": ADMIN["sha256"](args.markings),
        "district_count": len(counts), "districts": counts, "totals": totals,
        "method": f"Midpoint on longest component of every {args.stride}th survey record, "
                  "measured against nearby projected GLB road triangles within 20 m, across tile edges.",
        "scope": "Horizontal surface agreement only. No lane assignment, height fitting, or signal check.",
    }
    write_json(args.output, report)
    print(f"Checked {totals['samples']:,} samples, including {totals['on_road_surface']:,} on road surfaces", flush=True)


if __name__ == "__main__":
    main()
