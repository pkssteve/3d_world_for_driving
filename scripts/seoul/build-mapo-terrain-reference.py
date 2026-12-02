"""Interpolate a Mapo-gu bare-ground reference from Seoul's surveyed height layers."""

import argparse
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import numpy as np
from pyproj import CRS, Transformer
from scipy.interpolate import LinearNDInterpolator
from scipy.spatial import cKDTree, Delaunay
import shapefile
from shapely import intersects_xy, line_interpolate_point, transform
from shapely.geometry import shape

from _district_geo import local_boundary, OSM_ATTRIBUTION, PROJECTION
from _output import write_json


SOURCE = "https://data.seoul.go.kr/dataList/OA-22241/F/1/datasetView.do"
MAX_ARCHIVE_BYTES = 110 * 1024 * 1024


def archive_bytes(path):
    if path == "-":
        source = sys.stdin.buffer.read(MAX_ARCHIVE_BYTES + 1)
    else:
        with Path(path).open("rb") as stream:
            source = stream.read(MAX_ARCHIVE_BYTES + 1)
    if len(source) > MAX_ARCHIVE_BYTES:
        raise ValueError("The expected Seoul contour and spot-height archive is at most 110 MiB.")
    return source


def lines(geometry):
    if geometry.geom_type == "LineString" and geometry.length > 0:
        yield geometry
    elif geometry.geom_type in {"MultiLineString", "GeometryCollection"}:
        for member in geometry.geoms:
            yield from lines(member)


def read_heights(archive, layer, region):
    stem, = [name[:-4] for name in archive.namelist() if name.endswith(layer + ".shp")]
    crs = CRS.from_wkt(archive.read(stem + ".prj").decode("ascii"))
    forward = Transformer.from_crs(crs, PROJECTION, always_xy=True)
    inverse = Transformer.from_crs(PROJECTION, crs, always_xy=True)
    bounds = transform(region, inverse.transform, interleaved=False).bounds
    rows = []
    features = 0
    # PyShp rewinds the table for bbox-filtered records. Only expand the small dBase table.
    with (archive.open(stem + ".shp") as geometry, BytesIO(archive.read(stem + ".dbf")) as table,
          shapefile.Reader(shp=geometry, dbf=table, encoding="cp949") as reader):
        for feature in reader.iterShapeRecords(fields=["HEIGHT"], bbox=bounds):
            height = feature.record["HEIGHT"]
            if height is None or not np.isfinite(height):
                continue
            position = transform(shape(feature.shape.__geo_interface__), forward.transform, interleaved=False)
            position = position.intersection(region)
            if position.is_empty:
                continue
            features += 1
            if position.geom_type == "Point":
                rows.append((position.x, position.y, height))
            else:
                for line in lines(position):
                    stations = np.linspace(0, line.length, int(np.ceil(line.length / 10)) + 1)
                    for point in line_interpolate_point(line, stations):
                        rows.append((point.x, point.y, height))
    if not rows:
        raise ValueError(f"No {layer} source records overlap the target district.")
    return np.array(rows), {"features_within_buffer": features, "samples": len(rows), "crs": crs.to_string()}


def interpolator(contours, spots):
    # Keep surveyed spot heights when a contour sample lands at the same decimeter coordinate.
    combined = np.concatenate((spots, contours))
    _, first = np.unique(np.round(combined[:, :2], 1), axis=0, return_index=True)
    samples = combined[first]
    triangulation = Delaunay(samples[:, :2])
    return LinearNDInterpolator(triangulation, samples[:, 2]), cKDTree(samples[:, :2])


def estimates(surface, nearest, coordinates):
    values = surface(coordinates)
    triangle = surface.tri.find_simplex(coordinates)
    vertices = surface.tri.points[surface.tri.simplices]
    maximum_edge = np.linalg.norm(vertices - np.roll(vertices, 1, axis=1), axis=2).max(axis=1)
    proximity, _ = nearest.query(coordinates)
    supported = ((triangle >= 0) & (proximity <= 50) & (maximum_edge[triangle] <= 150)
                 & np.isfinite(values))
    return values, proximity, supported


def errors(values, reference):
    absolute = np.abs(values - reference)
    return {"samples": len(absolute), "median_absolute_error_m": float(np.median(absolute)),
            "p95_absolute_error_m": float(np.percentile(absolute, 95)),
            "mean_absolute_error_m": float(np.mean(absolute))}


def check_holdout(contours, spots, boundary):
    candidates = np.flatnonzero(intersects_xy(boundary, spots[:, 0], spots[:, 1]))
    if len(candidates) < 25:
        raise ValueError("A district-level reference needs enough surveyed points to test interpolation.")
    keep = np.ones(len(spots), dtype=bool)
    held = np.random.default_rng(20261203).permutation(candidates)[:len(candidates) // 5]
    keep[held] = False
    surface, nearest = interpolator(contours, spots[keep])
    test = spots[held]
    elevations, _, supported = estimates(surface, nearest, test[:, :2])
    if not supported.any():
        raise ValueError("The reference did not support any held-out survey points.")
    reference = test[supported, 2]
    return {"withheld_survey_points": len(held),
            "interpolated": errors(elevations[supported], reference),
            "flat_height_baseline": errors(np.full(len(reference), np.median(spots[keep, 2])), reference)}


def make_grid(surface, nearest, boundary, spacing):
    west, south, east, north = boundary.bounds
    west, south = np.floor([west / spacing, south / spacing]) * spacing
    xs = np.arange(west + spacing / 2, east + spacing / 2, spacing)
    ys = np.arange(south + spacing / 2, north + spacing / 2, spacing)[::-1]
    horizontal, vertical = np.meshgrid(xs, ys)
    in_district = intersects_xy(boundary, horizontal, vertical)
    query = np.column_stack((horizontal[in_district], vertical[in_district]))
    values, distances, supported = estimates(surface, nearest, query)
    raster = np.full(in_district.shape, np.nan, dtype=np.float32)
    raster[in_district] = np.where(supported, values, np.nan)
    return raster, xs, ys, {"grid_spacing_m": spacing, "in_district_cells": len(values),
                           "finite_interpolated_cells": int(np.isfinite(values).sum()),
                           "supported_in_district_cells": int(supported.sum()),
                           "supported_fraction": float(supported.mean()),
                           "nearest_input_distance_p95_m": float(np.percentile(distances, 95))}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, help="Seoul OA-22241 contour ZIP or - for standard input.")
    parser.add_argument("--boundary", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        raise FileExistsError(args.output)
    raw = archive_bytes(args.input)
    digest = sha256(raw).hexdigest()
    boundary = local_boundary(args.boundary)
    source_region = boundary.buffer(300)
    with ZipFile(BytesIO(raw)) as archive:
        contours, contour_report = read_heights(archive, "N3L_F001", source_region)
        spots, spot_report = read_heights(archive, "N3P_F002", source_region)
    del raw
    holdout = check_holdout(contours, spots, boundary)
    raster, xs, ys, grid_report = make_grid(*interpolator(contours, spots), boundary, 10.)
    values = raster[np.isfinite(raster)]
    grid_report["supported_elevation_m"] = dict(zip(("minimum", "median", "maximum"),
        map(float, np.percentile(values, [0, 50, 100])), strict=True))
    report = {"scope": "Ground-height reference, not yet applied to the driving assets.",
              "source": SOURCE, "source_sha256": digest, "district_boundary_attribution": OSM_ATTRIBUTION,
              "projection": PROJECTION, "contours": contour_report, "spot_heights": spot_report,
              "held_out_spot_height_validation": holdout, "reference_grid": grid_report,
              "support_limits_m": {"nearest_measurement": 50, "longest_triangle_edge": 150}}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=args.output.parent) as temporary:
        result = Path(temporary) / "terrain"
        result.mkdir()
        np.savez_compressed(result / "MapoGu-ground-reference.npz", x_east_m=xs, y_north_m=ys,
                            elevation_m=raster, projection=np.array(PROJECTION))
        write_json(result / "terrain-reference-audit.json", report)
        result.rename(args.output)
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
