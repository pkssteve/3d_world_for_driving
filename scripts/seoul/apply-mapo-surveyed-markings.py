"""Replace aligned simulated markings with surveyed Seoul yellow centerlines."""

import argparse
from array import array
from collections import Counter
from hashlib import sha256
import json
import math
from pathlib import Path
import struct
from zipfile import ZipFile

import numpy as np
from pyproj import CRS, Transformer
import shapefile
from shapely import STRtree, line_interpolate_point, polygons, union_all
from shapely.geometry import box, shape
from shapely.ops import substring, transform

from _district_geo import local_boundary
from _output import reuse_file, write_json
from _tile_mesh import Layer, read_glb, write_glb


SOURCE_URL = "https://data.seoul.go.kr/dataList/OA-15537/S/1/datasetView.do"
STYLE = {"001": "solid", "002": "dashed", "003": "double_solid"}
PAINT_SEARCH_M = .90


def table_columns(stream):
    header = stream.read(32)
    header_size, row_size = struct.unpack_from("<HH", header, 8)
    columns = {}
    offset = 1  # dBase's leading soft-delete flag.
    for _ in range((header_size - 33) // 32):
        field = stream.read(32)
        name = field[:11].split(b"\x00", 1)[0].decode("ascii")
        width = field[16]
        columns[name] = slice(offset, offset + width)
        offset += width
    if offset != row_size or not {"A058_KND_C", "A058_KND2_"} <= columns.keys():
        raise ValueError("The dBase file does not use the Seoul A058_L marking code fields.")
    return header_size, row_size, columns["A058_KND_C"], columns["A058_KND2_"]


def line_parts(geometry):
    if geometry.geom_type == "LineString" and geometry.length >= 1.:
        yield geometry
    elif geometry.geom_type in ("MultiLineString", "GeometryCollection"):
        for member in geometry.geoms:
            yield from line_parts(member)


def read_centerlines(source, area, projection, *, category_code=b"001", marking_styles=STYLE):
    curves, styles = [], []
    with ZipFile(source) as archive:
        stem, = [name[:-4] for name in archive.namelist() if name.lower().endswith(".shp")]
        crs = CRS.from_wkt(archive.read(stem + ".prj").decode("ascii"))
        to_map = Transformer.from_crs(crs, projection, always_xy=True)
        to_survey = Transformer.from_crs(projection, crs, always_xy=True)
        extent = transform(to_survey.transform, area.buffer(1)).bounds
        with (archive.open(stem + ".shp") as geometry,
              archive.open(stem + ".dbf") as table,
              shapefile.Reader(shp=geometry) as reader):
            header, size, category, style = table_columns(table)
            for feature in reader.iterShapes(bbox=extent):
                # Shape rows are sequential. Keep the compressed DBF stream forward-only.
                table.seek(header + feature.oid * size)
                record = table.read(size)
                if len(record) != size:
                    raise ValueError("The municipal shape and dBase files have different record counts.")
                code = record[style].strip().decode("ascii")
                if record[0] == ord("*") or record[category].strip() != category_code or code not in marking_styles:
                    continue
                line = transform(to_map.transform, shape(feature.__geo_interface__)).intersection(area)
                for part in line_parts(line):
                    curves.append(part)
                    styles.append(marking_styles[code])
    if not curves:
        raise ValueError("No supported surveyed markings overlap the selected area.")
    return curves, styles


def triangles(entry):
    vertices, faces = entry
    xyz = np.asarray(vertices[faces], dtype=float)
    xy = xyz[:, :, [0, 2]]
    xy[:, :, 1] *= -1
    return polygons(xy), xyz[:, :, 1]


def fitted_sections(line, road, raised, paint):
    count = math.ceil(line.length)
    if count < 8:
        return
    step = line.length / count
    positions = line_interpolate_point(line, (np.arange(count) + .5) * step)
    on_road = np.zeros(count, dtype=bool)
    on_road[road.query(positions, predicate="intersects")[0]] = True
    on_raised = np.zeros(count, dtype=bool)
    on_raised[raised.query(positions, predicate="intersects")[0]] = True
    compatible = np.zeros(count, dtype=bool)
    compatible[paint.query_nearest(positions, max_distance=PAINT_SEARCH_M, all_matches=False)[0]] = True
    # Match the current physical road and a nearby existing stripe. Exclude layered crossings.
    if on_road.mean() < .99 or compatible.mean() < .8:
        return
    changes = np.flatnonzero(np.diff(np.r_[False, on_road & compatible & ~on_raised, False]))
    for start, end in zip(changes[::2], changes[1::2], strict=True):
        if (end - start) * step >= 6:
            yield substring(line, start*step, end*step)


def stripe_geometry(trace, style):
    if style == "double_solid":
        return union_all([trace.offset_curve(offset).buffer(.065, cap_style="flat") for offset in (-.12, .12)])
    if style == "dashed":
        return union_all([substring(trace, start, min(trace.length, start+3)).buffer(.075, cap_style="flat")
                          for start in np.arange(0, trace.length, 6.)])
    return trace.buffer(.075, cap_style="flat")


def update_tile(meshes, bounds, centerlines, styles, source_index, stats):
    if not {"Road", "RoadLine"} <= meshes.keys():
        return None
    road_xy, road_z = triangles(meshes["Road"])
    level = np.max(np.abs(road_z), axis=1) <= .005
    flat_road = STRtree(road_xy[level])
    raised = STRtree(road_xy[~level])
    paint_xy, paint_z = triangles(meshes["RoadLine"])
    level_paint = np.max(np.abs(paint_z-.028), axis=1) <= .003
    paint = STRtree(paint_xy[level_paint])
    envelope = box(*bounds)
    strikes, masking = [], []
    for index in source_index.query(envelope, predicate="intersects"):
        style = styles[index]
        for trace in line_parts(centerlines[index].intersection(envelope)):
            for fitted in fitted_sections(trace, flat_road, raised, paint):
                display = stripe_geometry(fitted, style).intersection(envelope)
                triangles_below = flat_road.query(display, predicate="intersects")
                supported_paint = display.intersection(union_all(flat_road.geometries[triangles_below]))
                if supported_paint.area < .05:
                    continue
                strikes.append(supported_paint)
                masking.append(fitted.buffer(PAINT_SEARCH_M + .05, cap_style="flat"))
                stats[f"{style}_sections"] += 1
                stats["surveyed_length_m"] += fitted.length
    if not strikes:
        return None
    painted = Layer()
    painted.surface(union_all(strikes), .035)
    if not painted.indices:
        return None
    shadow = union_all(masking)
    layers = {}
    for name, (vertices, faces) in meshes.items():
        layer = layers[name] = Layer()
        layer.positions = array("f", vertices.reshape(-1))
        if name != "RoadLine":
            layer.indices = array("I", faces.reshape(-1))
            continue
        selected = np.flatnonzero(level_paint)[paint.query(shadow, predicate="intersects")]
        retain = np.ones(len(faces), dtype=bool)
        retain[selected] = False
        layer.indices = array("I", faces[retain].reshape(-1))
        layer._points.update({tuple(point): i for i, point in enumerate(vertices)})
        for index in selected:
            layer.surface(paint_xy[index].difference(shadow), .028)
    layers["CenterLineYellow"] = painted
    stats["updated_tiles"] += 1
    return layers


def run(district, boundary, source, output):
    manifest = json.loads((district / "manifest.json").read_text())
    lines, styles = read_centerlines(source, boundary, manifest["projection"])
    source_index = STRtree(lines)
    stats = Counter()
    output.mkdir(parents=True)
    (output / "tiles").mkdir()
    reuse_file(district / manifest["opendrive"], output / manifest["opendrive"])
    for tile in manifest["tiles"]:
        relative = tile["path"]
        current, revised = district / relative, output / relative
        meshes = read_glb(current)
        updated = update_tile(meshes, tile["bounds_m"], lines, styles, source_index, stats)
        if updated is None:
            reuse_file(current, revised)
        else:
            tile["layers"] = write_glb(revised, updated, manifest["sources"]["osm"]["attribution"])
            tile["bytes"] = revised.stat().st_size
    digest = sha256()
    with source.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    manifest["surveyed_centerlines"] = {"source": SOURCE_URL, "source_sha256": digest.hexdigest(),
                                      "reference_line_parts": len(lines), **stats}
    write_json(output / "manifest.json", manifest)
    print(dict(stats))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--district", type=Path, required=True)
    parser.add_argument("--boundary", type=Path, required=True)
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Choose a new output directory.")
    run(args.district, local_boundary(args.boundary), args.reference, args.output)


if __name__ == "__main__":
    main()
