"""Compare rendered Mapo-gu lane paint with Seoul's survey shapefile."""

import argparse
from collections import defaultdict
from hashlib import sha256
import json
import math
from pathlib import Path
from zipfile import ZipFile

import numpy as np
from pyproj import CRS, Transformer
import shapefile
from shapely import STRtree, line_interpolate_point, points, polygons
from shapely.geometry import shape
from shapely.ops import transform

from _district_geo import local_boundary
from _output import write_json
from _tile_mesh import read_glb


SOURCE = "https://data.seoul.go.kr/dataList/OA-15537/S/1/datasetView.do"


def line_parts(geometry):
    if geometry.geom_type == "LineString" and geometry.length > 0:
        yield geometry
    elif geometry.geom_type in ("MultiLineString", "GeometryCollection"):
        for member in geometry.geoms:
            yield from line_parts(member)


def reference_samples(path, county, projection, spacing, tile_m):
    inside = defaultdict(list)
    features = 0
    measured_length = 0.0
    with ZipFile(path) as source:
        stem, = [name[:-4] for name in source.namelist() if name.lower().endswith(".shp")]
        coordinates = CRS.from_wkt(source.read(stem + ".prj").decode("ascii"))
        forward = Transformer.from_crs(coordinates, projection, always_xy=True)
        reverse = Transformer.from_crs(projection, coordinates, always_xy=True)
        search_bounds = transform(reverse.transform, county.buffer(1)).bounds
        with source.open(stem + ".shp") as stream, shapefile.Reader(shp=stream) as reader:
            for row in reader.iterShapes(bbox=search_bounds):
                geometry = transform(forward.transform, shape(row.__geo_interface__))
                clipped = list(line_parts(geometry.intersection(county)))
                if not clipped:
                    continue
                features += 1
                for line in clipped:
                    measured_length += line.length
                    steps = max(1, math.ceil(line.length / spacing))
                    distances = np.linspace(0, line.length, steps, endpoint=False) + line.length/(2*steps)
                    for point in line_interpolate_point(line, distances):
                        x, y = point.x, point.y
                        inside[int(x//tile_m), int(y//tile_m)].append((x, -y))
    return inside, features, measured_length, coordinates.to_string()


def sample_alignment(district, tile_index, samples, tile_m, distance_limit):
    columns = range(int((samples[:, 0].min()-distance_limit)//tile_m),
                    int((samples[:, 0].max()+distance_limit)//tile_m)+1)
    rows = range(int((-samples[:, 1].max()-distance_limit)//tile_m),
                 int((-samples[:, 1].min()+distance_limit)//tile_m)+1)
    paint_triangles = []
    road_triangles = []

    def add_triangles(layer, out):
        if layer is not None:
            vertices, faces = layer
            out.extend(polygons(vertices[faces][:, :, [0, 2]]))

    for column in columns:
        for row in rows:
            relative = tile_index.get((column, row))
            if relative:
                layers = read_glb(district / relative)
                add_triangles(layers.get("RoadLine"), paint_triangles)
                add_triangles(layers.get("CenterLineYellow"), paint_triangles)
                add_triangles(layers.get("Road"), road_triangles)
    observations = points(samples)
    distances = np.full(len(samples), np.inf)
    if paint_triangles:
        indices, distances_found = STRtree(paint_triangles).query_nearest(
            observations, max_distance=distance_limit, return_distance=True, all_matches=False)
        distances[indices[0]] = distances_found
    samples_on_road = 0
    if road_triangles:
        on_road, _ = STRtree(road_triangles).query(observations, predicate="intersects")
        samples_on_road = np.unique(on_road).size
    return distances, samples_on_road


def audit(district, source, county, spacing, distance_limit):
    manifest = json.loads((district / "manifest.json").read_text())
    tile_m = manifest["tile_size_m"]
    paths = {tuple(map(int, Path(tile["path"]).stem.split("_")[1:])): tile["path"]
             for tile in manifest["tiles"]}
    samples, features, length, crs = reference_samples(source, county, manifest["projection"], spacing, tile_m)
    if not samples:
        raise ValueError("No municipal reference markings overlap the district boundary.")
    distances_by_tile = []
    total_on_road = 0
    for locations in samples.values():
        distances, on_road = sample_alignment(district, paths, np.asarray(locations), tile_m, distance_limit)
        distances_by_tile.append(distances)
        total_on_road += on_road
    distances = np.concatenate(distances_by_tile)
    counts = {str(threshold): int((distances <= threshold).sum()) for threshold in (.5, 1., 2., 5., distance_limit)}
    finite = distances[np.isfinite(distances)]
    return {"reference_url": SOURCE, "reference_crs": crs, "reference_features_in_district": features,
            "reference_length_m": length, "sampling_spacing_m": spacing, "samples": len(distances),
            "samples_within_distance_m": counts, "samples_beyond_limit": len(distances)-len(finite),
            "samples_on_road_mesh_xy": total_on_road,
            "search_limit_m": distance_limit,
            "distance_p50_within_limit_m": float(np.median(finite)) if len(finite) else None,
            "distance_p90_within_limit_m": float(np.percentile(finite, 90)) if len(finite) else None}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--district", type=Path, required=True)
    parser.add_argument("--boundary", type=Path, required=True)
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--spacing-m", type=float, default=5.)
    parser.add_argument("--distance-limit-m", type=float, default=25.)
    args = parser.parse_args()
    if not 1 <= args.spacing_m <= 20 or not 5 <= args.distance_limit_m <= 100:
        parser.error("Choose 1–20 m spacing and a 5–100 m search radius.")
    result = audit(args.district, args.reference, local_boundary(args.boundary), args.spacing_m,
                   args.distance_limit_m)
    digest = sha256()
    with args.reference.open("rb") as stream:
        while chunk := stream.read(1024*1024):
            digest.update(chunk)
    result["reference_sha256"] = digest.hexdigest()
    write_json(args.report, result)
    print(result)


if __name__ == "__main__":
    main()
